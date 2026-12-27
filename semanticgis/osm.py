"""OpenStreetMap by tags: a leaf's filter as an Overpass query for an area, and the same filter applied to the result.

OpenStreetMap is one dataset of the whole world. A forest, a kindergarten or a sidewalk in it is not a layer but the
features that carry certain tags, so a leaf gives a filter, and the data are fetched for one area at a time.

A filter is one or more lines; a feature matches when it matches any line (or). On a line, conditions are separated
by commas and must all hold (and):

    landuse=forest                      the tag has this value
    natural=wood|scrub                  one of these values
    building=*                          the tag is there, whatever its value
    highway=footway, footway=sidewalk   both
    access!=private                     not this value (also true when the tag is missing)

Lines may also be separated by semicolons. A line may start with a name and a colon, `Parks: leisure=park`: a leaf
that is an aggregate of leaves (green areas = parks, playgrounds, cemeteries, sports facilities) names the part each
line stands for, and the result gets a column `part`. No QGIS imports, so it is tested without QGIS.
"""
import math
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass

ENDPOINT = "https://overpass-api.de/api/interpreter"
GEOMETRIES = ("areas", "lines", "points")
MAX_KM2 = 2500          # about a large municipality or a small region: the public Overpass servers are shared

_KEY = r"[A-Za-z0-9_:.\-]+"
_LABEL = re.compile(r"^\s*(?P<label>[^=,:!]+?):\s+(?P<rest>.*)$")       # "Parks: leisure=park" (not "sidewalk:both=yes")
_COND = re.compile(rf"^\s*(?P<key>{_KEY})\s*(?P<op>!=|=)\s*(?P<value>[^,]*?)\s*$")


@dataclass(frozen=True)
class Condition:
    key: str
    op: str              # "=" or "!="
    values: tuple        # () means any value (key=*)

    def holds(self, tags):
        value = tags.get(self.key)
        if self.op == "=":
            return value is not None and (not self.values or value in self.values)
        return value is None or (bool(self.values) and value not in self.values)

    def overpass(self):
        k = _quote(self.key)
        if not self.values:
            return f"[{k}]" if self.op == "=" else f"[!{k}]"
        if len(self.values) == 1:
            return f"[{k}{self.op}{_quote(self.values[0])}]"
        pattern = "^(" + "|".join(re.escape(v) for v in self.values) + ")$"
        return f"[{k}{'~' if self.op == '=' else '!~'}{_quote(pattern)}]"

    def text(self):
        return f"{self.key}{self.op}{'|'.join(self.values) or '*'}"


class Line(tuple):
    """The conditions of one line (all must hold), and the name of the part it stands for (or None)."""
    def __new__(cls, conditions, label=None):
        line = super().__new__(cls, conditions)
        line.label = label
        return line


def _quote(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def parse(text):
    """A filter as a list of lines, each a tuple of Conditions; ValueError says what is wrong."""
    lines = []
    for raw in re.split(r"[;\n]", text or ""):
        if not raw.strip():
            continue
        label, m = None, _LABEL.match(raw)
        if m:
            label, raw = m["label"].strip(), m["rest"]
        conds = []
        for part in raw.split(","):
            m = _COND.match(part)
            if not m:
                raise ValueError(f"'{part.strip()}' is not a tag condition: write key=value, key=a|b, key=* or key!=value")
            values = () if m["value"] in ("", "*") else tuple(v.strip() for v in m["value"].split("|") if v.strip())
            conds.append(Condition(m["key"], m["op"], values))
        if all(c.op == "!=" for c in conds):
            raise ValueError(f"'{raw.strip()}' only excludes: a line needs at least one key=value or key=*")
        lines.append(Line(conds, label))
    if not lines:
        raise ValueError("The filter is empty: give at least one tag, e.g. landuse=forest")
    return lines


def text_of(lines):
    return "; ".join((f"{line.label}: " if getattr(line, "label", None) else "") + ", ".join(c.text() for c in line) for line in lines)


def has_parts(lines):
    return any(getattr(line, "label", None) for line in lines)


def part_of(tags, lines):
    """The name of the first line the tags match: which part of an aggregate leaf the feature is."""
    return next((line.label for line in lines if all(c.holds(tags) for c in line)), None)


def keys_of(lines):
    """The keys the filter tests, in order: the columns a result gets besides name and other_tags."""
    out = []
    for line in lines:
        for c in line:
            if c.key not in out:
                out.append(c.key)
    return out


def matches(tags, lines):
    return any(all(c.holds(tags) for c in line) for line in lines)


def km2(bbox):
    """Area of a (west, south, east, north) box in degrees, in km²."""
    w, s, e, n = bbox
    return abs(e - w) * 111.32 * math.cos(math.radians((s + n) / 2)) * abs(n - s) * 110.57


def query(lines, bbox, geometry="areas", timeout=180):
    """The Overpass QL query for the features matching the filter in the box (west, south, east, north), with
    everything they are made of (the nodes of ways, the ways of relations), in one sorted output that GDAL reads."""
    if geometry not in GEOMETRIES:
        raise ValueError(f"geometry must be one of {', '.join(GEOMETRIES)}")
    w, s, e, n = bbox
    box = f"({s:.7f},{w:.7f},{n:.7f},{e:.7f})"
    parts = []
    for line in lines:
        c = "".join(x.overpass() for x in line)
        if geometry == "areas":
            parts += [f"way{c}{box};", f'relation{c}["type"~"^(multipolygon|boundary)$"]{box};']
        elif geometry == "lines":
            parts += [f"way{c}{box};", f'relation{c}["type"~"^(route|multilinestring)$"]{box};']
        else:                    # points: nodes, and areas (a kindergarten drawn as its grounds) as a point inside them
            parts += [f"node{c}{box};", f"way{c}{box};", f'relation{c}["type"="multipolygon"]{box};']
    return f"[out:xml][timeout:{int(timeout)}];\n(\n  " + "\n  ".join(parts) + "\n);\n(._;>;);\nout body qt;\n"


def fetch(q, endpoint=ENDPOINT, timeout=240, progress=None, stopped=None):
    """The Overpass answer as bytes; RuntimeError with the server's remark when it gave up (timeout, too much data)."""
    body = urllib.parse.urlencode({"data": q}).encode()
    req = urllib.request.Request(endpoint, data=body, headers={"User-Agent": "SemanticGIS QGIS plugin",
                                                              "Content-Type": "application/x-www-form-urlencoded"})
    chunks, got = [], 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            while True:
                if stopped and stopped():
                    raise RuntimeError("Stopped")
                b = r.read(1 << 16)
                if not b:
                    break
                chunks.append(b); got += len(b)
                if progress:
                    progress(got)
    except urllib.error.HTTPError as e:
        hint = {429: "the server is busy with your earlier queries: wait a minute and try again",
                504: "the server is overloaded: try again later or a smaller area"}.get(e.code, "")
        raise RuntimeError(f"Overpass answered {e.code} {e.reason}" + (f" ({hint})" if hint else "")) from e
    data = b"".join(chunks)
    remark = remark_of(data)
    if remark:
        raise RuntimeError(f"Overpass gave up: {remark}")
    return data


def remark_of(data):
    m = re.search(rb"<remark>\s*(.*?)\s*</remark>", data[-4000:] if len(data) > 4000 else data, re.S)
    return m.group(1).decode("utf-8", "replace") if m else None


def timestamp_of(data):
    """When the data were as fetched: Overpass's osm_base (the minutely diff it has applied)."""
    m = re.search(rb'osm_base="([^"]+)"', data[:2000])
    return m.group(1).decode() if m else None


_HSTORE = re.compile(r'"((?:[^"\\]|\\.)*)"=>"((?:[^"\\]|\\.)*)"')


def hstore(text):
    """GDAL's other_tags ("k"=>"v","k2"=>"v2") as a dict."""
    if not text:
        return {}
    return {k.replace('\\"', '"').replace("\\\\", "\\"): v.replace('\\"', '"').replace("\\\\", "\\") for k, v in _HSTORE.findall(text)}


ATTRIBUTION = "© OpenStreetMap contributors"
LICENCE = "Open Database License (ODbL) 1.0: https://www.openstreetmap.org/copyright"
