"""The workflow behind a layer, read back from QGIS's Processing history.

Every tool run from the Processing Toolbox (and every menu entry that opens a Processing tool) is kept in the profile's
history: the tool, its inputs, its results and the Python command that repeats it. A layer made by a tool is found
among some run's results; that run's inputs were made by earlier runs, or came from somewhere: a file, a service, the
SemanticGIS panel. Followed back, the runs are the workflow; the metadata of the layers it started from (titles,
publishers, licences, links to the SemanticGIS site) is what the result rests on.

What is not done with a Processing tool is not in the history (editing by hand, the field calculator in an edit
session, copy and paste): the trail stops there, and the report says so. Temporary layers can be followed only in the
session that made them. No secrets: keys and tokens are taken out of everything written.
"""
import datetime as dt
import os
import re
from dataclasses import dataclass, field

from .provenance import redact

OWN = ("semanticgis:documentworkflow",)
REGISTRY = None            # a history registry of its own (tests); None: QGIS's
UID = re.compile(r"uid=\{([0-9a-fA-F-]+)\}")


def keys_of(value):
    """The ways a layer can be named in the history: its id, its source, the file it is in, a memory layer's uid."""
    out = set()
    if value is None:
        return out
    if hasattr(value, "id") and hasattr(value, "source"):        # a layer
        out |= {value.id(), value.source()} | keys_of(value.source())
        return out
    if isinstance(value, dict):                                   # a feature source definition, kept as a map
        for k in ("source", "static_value", "value"):
            if k in value:
                out |= keys_of(value[k])
        return out
    if isinstance(value, (list, tuple)):
        for v in value:
            out |= keys_of(v)
        return out
    text = str(value).strip()
    if not text:
        return out
    out.add(text)
    out.add(text.split("|")[0])
    url, name = re.search(r"url='([^']+)'", text), re.search(r"(?:typename|layers)='([^']+)'", text)
    if url and name:                         # a service layer, whatever the order of its settings
        out.add("ogc:" + redact(url.group(1)).split("?")[0].rstrip("/").lower() + "|" + name.group(1).lower())
    m = UID.search(text)
    if m:
        out.add("uid:" + m.group(1).lower())
    if text.startswith(("'", '"')):
        out |= keys_of(text.strip("'\""))
    return {k for k in out if k}


@dataclass
class Origin:
    """A layer the workflow started from (no tool in the history made it)."""
    ref: str
    layer: object = None

    @property
    def name(self):
        if self.layer is not None:
            return self.layer.name()
        name = re.search(r"(?:typename|layers)='([^']+)'", self.ref)
        if name:                                      # a service layer: its layer name, not the whole address
            kind = re.match(r"\s*(\w+)", self.ref)
            return f"{name.group(1)} ({kind.group(1).upper() if kind and kind.group(1).upper() in ('WFS', 'WMS', 'WMTS', 'WCS') else 'service'})"
        return os.path.basename(self.ref.split("|")[0]) or self.ref[:60]


@dataclass
class Step:
    when: dt.datetime
    algorithm: str
    title: str
    inputs: dict                    # parameter -> value (as recorded)
    results: dict
    python: str = ""
    sources: list = field(default_factory=list)     # Step or Origin, per layer input


def entries(registry=None):
    """[(datetime, entry dict)] of the Processing history, oldest first."""
    from qgis.PyQt.QtCore import QDateTime
    registry = registry or REGISTRY
    if registry is None:
        from qgis.gui import QgsGui
        registry = QgsGui.historyProviderRegistry()
    out = []
    for e in registry.queryEntries(QDateTime(), QDateTime(), "processing"):
        when = e.timestamp.toPyDateTime() if hasattr(e.timestamp, "toPyDateTime") else e.timestamp
        out.append((when, dict(e.entry)))
    return sorted(out, key=lambda x: x[0])


def _title(alg_id):
    try:
        from qgis.core import QgsApplication
        a = QgsApplication.processingRegistry().algorithmById(alg_id)
        if a is not None:
            group = a.group()
            return f"{a.provider().name() if a.provider() else ''} › {group + ' › ' if group else ''}{a.displayName()}".strip(" ›")
    except Exception:
        pass
    return alg_id


def _layer_inputs(alg_id, inputs):
    """The inputs of a run that are layers: by the tool's parameter types when it is known, else by their look."""
    names = None
    try:
        from qgis.core import QgsApplication
        a = QgsApplication.processingRegistry().algorithmById(alg_id)
        if a is not None:
            names = [p.name() for p in a.parameterDefinitions() if not p.isDestination() and p.type() in
                     ("source", "vector", "raster", "layer", "multilayer", "mesh", "pointcloud", "file")]
    except Exception:
        pass
    if names is None:
        names = [k for k, v in inputs.items() if isinstance(v, (dict, list)) or (isinstance(v, str) and (
            v.startswith(("memory:", "/", "dbname=", "WFS:", "url=", "type=", "crs=", "pagingEnabled")) or "|layername=" in v or re.search(r"_[0-9a-f]{8}_", v)))]
    return {k: inputs[k] for k in names if k in inputs and inputs[k] not in (None, "", [])}


def find_layer(value, project=None):
    """The project's layer a recorded value names, or a file's layer opened for its metadata; None."""
    from qgis.core import QgsProject, QgsRasterLayer, QgsVectorLayer
    project = project or QgsProject.instance()
    keys = keys_of(value)
    for layer in project.mapLayers().values():
        if keys & keys_of(layer):
            return layer
    path = str(value.get("source") if isinstance(value, dict) else value).strip("'\"")
    base = path.split("|")[0]
    if base and os.path.exists(base):
        v = QgsVectorLayer(path, os.path.basename(base), "ogr")
        if v.isValid():
            return v
        r = QgsRasterLayer(base, os.path.basename(base))
        if r.isValid():
            return r
    return None


def trace(layer, history, project=None, before=None, seen=None, depth=0):
    """The Step that made `layer` (with the steps and origins behind it), or an Origin."""
    seen = set() if seen is None else seen
    wanted = keys_of(layer)
    for when, e in reversed(history):
        if before is not None and when > before or e.get("algorithm_id") in OWN:
            continue
        results = e.get("results") or {}
        if not any(keys_of(v) & wanted for v in results.values()):
            continue
        key = (when, e.get("algorithm_id"))
        if key in seen or depth > 40:
            break
        seen.add(key)
        inputs = dict((e.get("parameters") or {}).get("inputs") or {})
        s = Step(when, e.get("algorithm_id", "?"), _title(e.get("algorithm_id", "")), inputs, results, e.get("python_command", ""))
        for name, value in _layer_inputs(s.algorithm, inputs).items():
            for v in (value if isinstance(value, list) else [value]):
                found = find_layer(v, project)
                behind = trace(found if found is not None else v, history, project, when, seen, depth + 1)
                if isinstance(behind, Origin) and behind.layer is None:
                    behind.layer = found
                behind_name = name
                s.sources.append((behind_name, behind))
        return s
    return Origin(str(layer.source()) if hasattr(layer, "source") else str(layer), layer if hasattr(layer, "metadata") else None)


def flatten(node):
    """Steps oldest first, and the origins, each once."""
    steps, origins = [], []

    def walk(n):
        if isinstance(n, Origin):
            if not any(o.ref == n.ref for o in origins):
                origins.append(n)
            return
        for _, s in n.sources:
            walk(s)
        if n not in steps:
            steps.append(n)
    walk(node)
    return sorted(steps, key=lambda s: s.when), origins


# -- the report -----------------------------------------------------------------------------------------

def _short(value, width=90):
    text = redact("" if value is None else str(value))
    return text if len(text) <= width else text[: width - 1] + "…"


def describe_origin(o):
    lines = [f"**{o.name}**"]
    layer = o.layer
    if layer is None:
        lines.append(f"- not open in QGIS any more: `{_short(o.ref)}`")
        return lines
    md = layer.metadata()
    if md.title() and md.title() != layer.name():
        lines[0] += f" — {md.title()}"
    if layer.providerType() == "memory":
        lines.append("- a temporary layer, in this project only: make it permanent or save it to keep it")
    else:
        lines.append(f"- source: {layer.providerType()} `{_short(layer.source())}`")
    if md.identifier():
        lines.append(f"- identifier: {md.identifier()}")
    if md.abstract():
        lines.append("- about: " + md.abstract().split("\n\n")[0][:400])
    for r in md.rights():
        lines.append(f"- rights: {r}")
    for l in md.licenses():
        lines.append(f"- licence: {l}")
    for l in md.links():
        lines.append(f"- [{l.name}]({redact(l.url)})")
    if not (md.title() or md.abstract() or md.rights() or md.links()):
        lines.append("- no metadata: say yourself where it came from (load data from the SemanticGIS panel or its tools and it is filled in)")
    return lines


class Names:
    """Readable names for the layers of a workflow: what each step made ('Joined' (step 2), its name in the project now),
    and the sources; a recorded value (a layer id, a memory layer's address) is looked up among them."""

    def __init__(self, steps, origins, project=None):
        self.items = []                                  # (keys, label, python reference)
        for i, st in enumerate(steps, 1):
            for k, v in st.results.items():
                found = find_layer(v, project)
                name = found.name() if found is not None else k
                self.items.append((keys_of(v) | (keys_of(found) if found is not None else set()), f"'{name}' (step {i})", f"r{i}[{k!r}]"))
        for o in origins:
            keys = keys_of(o.ref) | (keys_of(o.layer) if o.layer is not None else set())
            self.items.append((keys, f"'{o.name}' (source)", f"layer({o.name!r})" if o.layer is not None else None))

    def find(self, value):
        k = keys_of(value)
        return next((x for x in self.items if x[0] & k), None)

    def label(self, value, width=110):
        hit = self.find(value)
        if hit:
            return hit[1]
        if isinstance(value, list):
            return ", ".join(self.label(v, 60) for v in value)
        return _short(value, width)

    def python(self, value):
        hit = self.find(value)
        if hit and hit[2]:
            return hit[2]
        if isinstance(value, list):
            return "[" + ", ".join(self.python(v) for v in value) + "]"
        if isinstance(value, dict) and "source" in value:
            return self.python(value["source"])
        return repr(redact(value)) if isinstance(value, str) else repr(value)


def script(steps, names):
    """The workflow as one Python script: each step's result goes into the next (r1, r2 …); sources by their names."""
    out = ["from qgis.core import QgsProject", "import processing", "",
           "def layer(name):", "    return QgsProject.instance().mapLayersByName(name)[0]", ""]
    for i, st in enumerate(steps, 1):
        params = ", ".join(f"{k!r}: " + ("'TEMPORARY_OUTPUT'" if k in st.results else names.python(v)) for k, v in st.inputs.items())
        out.append(f"r{i} = processing.run({st.algorithm!r}, {{{params}}})")
    if steps:
        last = steps[-1]
        out += ["", f"QgsProject.instance().addMapLayer(r{len(steps)}[{next(iter(last.results), 'OUTPUT')!r}])   # the result"]
    return out


def report(layer, node, history_count, project=None):
    """The workflow as Markdown."""
    steps, origins = flatten(node)
    names = Names(steps, origins, project)
    name = layer.name()
    out = [f"# How '{name}' was made", "",
           f"Read back from QGIS's Processing history on {dt.datetime.now():%Y-%m-%d %H:%M} by SemanticGIS "
           f"({history_count} runs in the history).", ""]
    if not steps:
        out += ["No Processing tool in the history made this layer: it was loaded, made by hand, or the history was cleared.", ""]
    out += ["## Where it started", ""]
    for o in origins:
        out += describe_origin(o) + [""]
    for i, st in enumerate(steps, 1):
        if not st.sources:                    # fetched or made by the tool itself (a StatBank table, a grid, a download)
            what = ", ".join(f"{k} {_short(v, 60)}" for k, v in st.inputs.items() if k not in st.results and v not in (None, "", []) and k in ("TABLE", "URL", "DATASET", "SOURCE", "SELECTION", "EXTENT", "AREA"))
            out += [f"**{st.title}** (step {i})" + (f": {what}" if what else ""), "- fetched or made by the tool itself; its result's metadata says more", ""]
    if steps:
        out += ["## The steps", ""]
        layer_params = {i: set(_layer_inputs(st.algorithm, st.inputs)) for i, st in enumerate(steps, 1)}
        for i, st in enumerate(steps, 1):
            out.append(f"{i}. **{st.title}** ({st.when:%Y-%m-%d %H:%M}, `{st.algorithm}`)")
            for k, v in st.inputs.items():
                if v is not None and v != "" and v != [] and k not in st.results:
                    out.append(f"   - {k}: " + (names.label(v) if k in layer_params[i] else _short(v, 110)))
            out.append("   - made: " + ", ".join(f"{k} → " + names.label(v, 60) for k, v in st.results.items()))
        out += ["", "## To run it again", "",
                "The steps as one Python script (paste it in QGIS's Python console): each step's result goes into the next, and the "
                "sources are taken by their names in the project. A source that is no longer open must be loaded again first.", "", "```python"]
        out += script(steps, names)
        out += ["```", ""]
    out += ["## What this cannot see", "",
            "Only what was done with Processing tools is in the history. Editing by hand, the field calculator in an edit "
            "session, copy and paste, or a tool run in a script are not; temporary layers can only be followed in the session "
            "that made them. If a step is missing, add it here yourself.", ""]
    return "\n".join(out)


def to_html(markdown):
    """A plain HTML page of the report (no dependency on a Markdown library)."""
    import html as H
    body, in_code, in_list = [], False, False
    for line in markdown.splitlines():
        if line.startswith("```"):
            body.append("</pre>" if in_code else "<pre>"); in_code = not in_code; continue
        if in_code:
            body.append(H.escape(line)); continue
        t = H.escape(line)
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        t = re.sub(r"`(.+?)`", r"<code>\1</code>", t)
        t = re.sub(r"\[(.+?)\]\((.+?)\)", r'<a href="\2">\1</a>', t)
        if line.startswith("# "):
            body.append(f"<h1>{t[2:]}</h1>")
        elif line.startswith("## "):
            body.append(f"<h2>{t[3:]}</h2>")
        elif re.match(r"\s*(-|\d+\.) ", line):
            body.append(f"<p style='margin:0 0 0 {2 * (len(line) - len(line.lstrip()))}em'>{t.strip()}</p>")
        elif t:
            body.append(f"<p>{t}</p>")
    return "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Workflow</title></head><body style='font-family:sans-serif;max-width:60em'>" + "\n".join(body) + "</body></html>"


def to_pdf(markdown, path):
    """The report as a PDF (Qt's own text layout: no other program needed). Main thread."""
    from qgis.PyQt.QtGui import QPageSize, QPdfWriter, QTextDocument
    from qgis.PyQt.QtCore import QMarginsF
    doc = QTextDocument()
    doc.setHtml(to_html(markdown))
    writer = QPdfWriter(path)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(15, 15, 15, 15))
    writer.setResolution(150)
    writer.setTitle("Workflow")
    doc.setPageSize(writer.pageLayout().paintRectPixels(writer.resolution()).size().toSizeF())
    doc.print(writer)
    return path


def history_lines(node):
    """The steps as lines for the layer's metadata history."""
    steps, origins = flatten(node)
    lines = [f"Started from: {o.name}" + (f" ({o.layer.metadata().title()})" if o.layer is not None and o.layer.metadata().title() else "") for o in origins]
    lines += [f"Started from: {s.title} ({', '.join(f'{k}={_short(v, 40)}' for k, v in s.inputs.items() if k in ('TABLE', 'URL', 'SELECTION'))})" for s in steps if not s.sources]
    lines += [f"{s.when:%Y-%m-%d %H:%M} {s.title}: " + ", ".join(f"{k}={_short(v, 40)}" for k, v in s.inputs.items() if v not in (None, "", [])
                                                                  and k not in s.results and not isinstance(v, (dict, list)))[:300] for s in steps]
    return lines
