"""Provenance: what a layer is and where it came from, kept in the layer's own metadata (QgsLayerMetadata) so that it
travels with the layer, into a saved GeoPackage and through the tools.

- A layer loaded from the SemanticGIS panel gets the dataset's title, publisher, licence, attribution and links to its
  pages on the SemanticGIS site (the dataset, its leaf, the variables of its columns).
- A SemanticGIS tool's output gets its inputs' metadata and a step in the metadata's history ("2026-11-29 13:23
  Join a table to reference units: …"): the chain a report of the workflow is read from.
No secrets: API keys and tokens are taken out of every address written.
"""
import datetime as dt
import re

from qgis.core import QgsAbstractMetadataBase, QgsLayerMetadata

from .layers import PROPERTY_PREFIX

SECRET = re.compile(r"(?i)((?:api[_-]?key|apikey|token|key|password|passwd|authcfg)=)[^&'\"\s|]+")


def redact(text):
    return SECRET.sub(r"\1…", str(text or ""))


def site_url(path):
    """The address of a vault path on the SemanticGIS site (as the panel opens it)."""
    if not path:
        return None
    if str(path).startswith(("http://", "https://")):
        return path
    from qgis.core import QgsSettings
    from .settings import DEFAULT_SITE_URL, SETTINGS_PREFIX
    site = (QgsSettings().value(SETTINGS_PREFIX + "v2_site_url", DEFAULT_SITE_URL) or DEFAULT_SITE_URL).rstrip("/")
    return site + "/" + str(path).lstrip("/").replace(" ", "-").lower()


def _link(md, name, url, kind="WWW:LINK", description=""):
    if url and not any(l.url == url for l in md.links()):
        link = QgsAbstractMetadataBase.Link(name, kind, url)
        link.description = description
        md.addLink(link)


def _now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def describe_loaded(layer, service, leaf, dataset, variables=None):
    """Metadata for a layer loaded from the panel (main thread). Keeps what the service delivered (a WMS's own abstract)
    and adds the catalogue's description and the site's pages."""
    md = layer.metadata()
    md.setIdentifier(md.identifier() or f"semanticgis:{dataset.id}")
    if not md.title():
        md.setTitle(dataset.title)
    about = [f"{dataset.title}" + (f", published by {dataset.owner}" if dataset.owner else "") + "."]
    if leaf:
        about.append(f"In SemanticGIS it answers the leaf '{leaf.title}'.")
    if getattr(dataset, "derivation", None) and dataset.derivation.get("from_title"):
        about.append(f"Derived from {dataset.derivation['from_title']}.")
    about.append(f"Loaded with the SemanticGIS plugin from {service.type.upper()} {redact(service.url)}" + (f" ({service.layer})" if service.layer else "") + ".")
    text = " ".join(about)
    if text not in md.abstract():
        md.setAbstract("\n\n".join(x for x in (md.abstract(), text) if x))
    att = dataset.attribution
    if att and att.line(service.type) and att.line(service.type) not in md.rights():
        md.setRights(list(md.rights()) + [att.line(service.type)])
    if att and att.licence and att.licence not in md.licenses():
        md.setLicenses(list(md.licenses()) + [att.licence])
    kw = dict(md.keywords())
    kw["SemanticGIS"] = [x for x in (dataset.id, leaf.id if leaf else None) if x]
    used = [v for v in (variables or {}).values()]
    if used:
        kw["SemanticGIS variables"] = sorted(set(used))
    md.setKeywords(kw)
    _link(md, f"{dataset.title} (SemanticGIS)", site_url(dataset.page), description="The dataset's page: what it holds, its versions, its columns")
    if leaf:
        _link(md, f"Leaf: {leaf.title} (SemanticGIS)", site_url(f"/Leaves/{leaf.id}"), description="The question the data answers")
    for v in sorted(set(used)):
        _link(md, f"Variable: {v} (SemanticGIS)", site_url(f"/Inner workings/Variables/{v}"))
    if att and att.terms_url:
        _link(md, "Terms of use", att.terms_url)
    _link(md, "Service", redact(service.url), kind=f"OGC:{service.type.upper()}" if service.type in ("wms", "wfs", "wmts", "wcs") else "WWW:LINK")
    md.setHistory(list(md.history()) + [f"{_now()} loaded from the SemanticGIS catalogue: {dataset.title} ({service.type}{', ' + service.layer if service.layer else ''})"])
    layer.setMetadata(md)
    return md


def merged(inputs):
    """One metadata from the inputs of a tool: the first input's, with the others' rights, licences, links and history."""
    inputs = [l for l in inputs if l is not None]
    if not inputs:
        return QgsLayerMetadata()
    first = inputs[0].metadata()
    md = first.clone() if hasattr(first, "clone") else QgsLayerMetadata(first)
    if not md.title():
        md.setTitle(inputs[0].name())
    for other in inputs[1:]:
        o = other.metadata()
        md.setRights(list(dict.fromkeys(list(md.rights()) + list(o.rights()))))
        md.setLicenses(list(dict.fromkeys(list(md.licenses()) + list(o.licenses()))))
        for l in o.links():
            if not any(x.url == l.url for x in md.links()):
                md.addLink(l)
        md.setHistory(list(md.history()) + [f"(from {other.name()}) {h}" for h in o.history()])
        title = o.title() or other.name()
        if title and title not in md.abstract():
            md.setAbstract(md.abstract() + f"\n\nAlso from: {title}." + (f" {o.abstract()[:300]}" if o.abstract() else ""))
    return md


def step(md, tool, summary, inputs=(), abstract=True):
    """Add a step to the metadata's history and to its abstract (the tool, what it did, from which layers)."""
    names = ", ".join(l.name() for l in inputs if l is not None)
    line = f"{_now()} {tool}: {summary}" + (f" (from {names})" if names else "")
    md.setHistory(list(md.history()) + [line])
    if abstract:
        md.setAbstract("\n\n".join(x for x in (md.abstract(), f"Made with {tool}: {summary}.") if x))
    kw = dict(md.keywords())
    kw.setdefault("SemanticGIS steps", [])
    kw["SemanticGIS steps"] = list(kw["SemanticGIS steps"]) + [tool]
    md.setKeywords(kw)
    return md


def properties(layer):
    """SemanticGIS's custom properties of a layer, to carry over to one made from it."""
    out = {}
    for key in layer.customPropertyKeys():
        if key.startswith(PROPERTY_PREFIX):
            out[key[len(PROPERTY_PREFIX):]] = layer.customProperty(key)
    return out


class MetadataKeeper:
    """'Make permanent' (a temporary layer saved to a file) keeps no metadata in the file: when a memory layer's source
    becomes a GeoPackage, its metadata is written into it (and put back on the layer if the switch emptied it)."""

    def __init__(self, project):
        self.project, self.cache = project, {}           # layer id -> (provider, metadata)
        self.names, self.added = {}, {}                  # layer id -> its name; when it was added (a tool names its output just after)
        project.layersAdded.connect(self._added)
        self._added(list(project.mapLayers().values()))

    def stop(self):
        try:
            self.project.layersAdded.disconnect(self._added)
        except (TypeError, RuntimeError):
            pass
        self.cache.clear()

    def _added(self, layers):
        for layer in layers:
            if layer.id() in self.cache:
                continue
            self._remember(layer)
            self.names[layer.id()], self.added[layer.id()] = layer.name(), dt.datetime.now()
            layer.nameChanged.connect(lambda l=layer: self._renamed(l))
            layer.metadataChanged.connect(lambda l=layer: self._remember(l))
            layer.dataSourceChanged.connect(lambda l=layer: self._moved(l))

    def _renamed(self, layer):
        """A rename, by the Layers panel or a tool, goes into the layer's history: the report follows the layer, not its name."""
        try:
            old, new = self.names.get(layer.id()), layer.name()
            self.names[layer.id()] = new
            if not old or old == new or (dt.datetime.now() - self.added.get(layer.id(), dt.datetime.min)).total_seconds() < 3:
                return                                    # a tool naming its new output is not a rename
            md = layer.metadata()
            md.setHistory(list(md.history()) + [f"{_now()} renamed '{old}' → '{new}'"])
            layer.setMetadata(md)
        except RuntimeError:
            pass

    def _remember(self, layer):
        try:
            md = layer.metadata()
            has = bool(md.title() or md.abstract() or md.history() or md.links())
            old = self.cache.get(layer.id())
            provider = old[0] if old else layer.providerType()     # the provider changes only in _moved (the switch also signals metadata)
            self.cache[layer.id()] = (provider, md.clone() if has and hasattr(md, "clone") else (QgsLayerMetadata(md) if has else (old[1] if old else None)))
        except RuntimeError:                                # the layer is gone
            self.cache.pop(getattr(layer, "id", lambda: None)(), None)

    def _moved(self, layer):
        try:
            before = self.cache.get(layer.id())
            if not before or before[0] != "memory" or layer.providerType() != "ogr" or before[1] is None:
                self.cache.pop(layer.id(), None); self._remember(layer); return
            md = layer.metadata()
            if not (md.title() or md.abstract() or md.history()):
                md = before[1]
                layer.setMetadata(md)
            from .tools.post import persist
            persist(layer, md)
            self.cache.pop(layer.id(), None); self._remember(layer)
        except RuntimeError:
            pass


def unique_name(project, wanted, layer=None):
    """`wanted`, or with (2), (3) … when another layer of the project has that name."""
    taken = {l.name() for l in project.mapLayers().values() if layer is None or l.id() != layer.id()}
    if wanted not in taken:
        return wanted
    n = 2
    while f"{wanted} ({n})" in taken:
        n += 1
    return f"{wanted} ({n})"


def rename_dialog(iface, layer):
    """SemanticGIS › Rename: a name no other layer has (the report and scripts refer to layers by name)."""
    from qgis.core import QgsProject
    from qgis.PyQt.QtWidgets import QInputDialog, QMessageBox
    parent = iface.mainWindow() if iface else None
    name = layer.name()
    while True:
        name, ok = QInputDialog.getText(parent, "Rename (SemanticGIS)", "A name that says what the layer holds, used by no other layer:", text=name)
        if not ok or not name.strip():
            return None
        name = name.strip()
        free = unique_name(QgsProject.instance(), name, layer)
        if free == name:
            layer.setName(name)
            return name
        if QMessageBox.question(parent, "Rename (SemanticGIS)", f"Another layer is called '{name}'. Use '{free}'?") == QMessageBox.StandardButton.Yes:
            layer.setName(free)
            return free
