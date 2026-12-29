"""Offscreen: user sources (sources.py) read from a test folder made here, as a local folder and as a web folder
(served on localhost through /vsicurl/), checked, attached to the catalogue and shown in the panel; Settings' add dialog.
Faults in the test catalogue: a link and files outside the source, a missing attribution, an unknown leaf.

  QT_QPA_PLATFORM=offscreen SEMANTICGIS_CATALOGUE=<folder or URL> python tests/sources_local.py
"""
import functools, http.server, json, os, sys, tempfile, threading
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qgis.core import QgsApplication
QgsApplication.setPrefixPath(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), True)
app = QgsApplication([], True); app.initQgis()
from osgeo import ogr, osr
from qgis.PyQt.QtWidgets import QMainWindow

from semanticgis import sources as S
from semanticgis.access import KEYS
from semanticgis.catalogue import load_catalogue
from semanticgis.dock import ROLE, SemanticGisDock
from semanticgis.layers import build_layer, layer_source
from semanticgis.settings import SourceDialog

failures = 0


def expect(label, got, want):
    global failures
    good = got == want
    failures += not good
    print(f"{'ok  ' if good else 'FAIL'} {label}: {got!r}" + ("" if good else f" (expected {want!r})"))


def find(item, predicate):
    for i in range(item.rowCount()):
        child = item.child(i)
        if predicate(child):
            return child
        hit = find(child, predicate)
        if hit:
            return hit


# -- the test source ---------------------------------------------------------------------------------------------------
top = tempfile.mkdtemp(prefix="sgis-source-")


def write(rel, doc):
    path = os.path.join(top, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(doc, f)


def vector(rel, driver, layers):
    path = os.path.join(top, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ds = ogr.GetDriverByName(driver).CreateDataSource(path)
    srs = osr.SpatialReference(); srs.ImportFromEPSG(25832)
    for name in layers:
        layer = ds.CreateLayer(name, srs, ogr.wkbPoint)
        layer.CreateField(ogr.FieldDefn("n", ogr.OFTInteger))
        feature = ogr.Feature(layer.GetLayerDefn()); feature.SetField("n", 1)
        feature.SetGeometry(ogr.CreateGeometryFromWkt("POINT (700000 6170000)")); layer.CreateFeature(feature)
    ds = None


def item(rel, title, files, **props):
    write(rel, {"type": "Feature", "stac_version": "1.0.0", "id": title, "geometry": None,
                "properties": {"datetime": "2026-12-01T00:00:00Z", "license": "CC-BY-4.0", **props},
                "assets": files, "links": []})


write("catalog.json", {"type": "Catalog", "id": "test-group", "title": "Test group", "description": "x",
                       "links": [{"rel": "child", "href": "datasets/catalog.json"}, {"rel": "child", "href": "../outside/catalog.json"}]})
write("datasets/catalog.json", {"type": "Catalog", "id": "datasets", "links": [
    {"rel": "child", "href": f"{n}/collection.json"} for n in ("known", "new", "lost")]})
coll = lambda n, **extra: write(f"datasets/{n}/collection.json", {"type": "Collection", "id": n, "license": "CC-BY-4.0",
                                                                  "links": [{"rel": "item", "href": "2026-12-01/snapshot.json"}], **extra})
coll("known", title="Jordarter, our copy", description="A copy", **{"semanticgis:attribution": "GEUS", "semanticgis:sgis_id": "sgis-000972",
                                                                    "semanticgis:leaves": ["firms"]})
coll("new", title="Our survey", description="Points we mapped", **{"semanticgis:leaves": ["habitat-extent"]})
coll("lost", title="Unplaced", description="?", **{"semanticgis:attribution": "Us", "semanticgis:leaves": ["no-such-leaf"]})
vector("datasets/known/2026-12-01/points.geojson", "GeoJSON", ["points"])
vector("datasets/new/2026-12-01/survey.gpkg", "GPKG", ["plots", "trees"])
vector("datasets/lost/2026-12-01/x.geojson", "GeoJSON", ["x"])
item("datasets/known/2026-12-01/snapshot.json", "known", {
    "data": {"href": "points.geojson", "type": "application/geo+json", "roles": ["data"]},
    "escape": {"href": "../../../../../etc/passwd", "roles": ["data"]},
    "abs": {"href": "/etc/hosts.gpkg", "roles": ["data"]},
    "vsi": {"href": "/vsicurl/https://elsewhere.example/x.gpkg", "roles": ["data"]}})
item("datasets/new/2026-12-01/snapshot.json", "new", {
    "data": {"href": "survey.gpkg", "type": "application/geopackage+sqlite3", "roles": ["data"],
             "semanticgis:layers": [{"name": "plots", "table:row_count": 1}, {"name": "trees", "table:row_count": 1}]}})
item("datasets/lost/2026-12-01/snapshot.json", "lost", {"data": {"href": "x.geojson", "roles": ["data"]}})

# -- addresses ---------------------------------------------------------------------------------------------------------
expect("inside: relative", S.inside("datasets/a/collection.json", "2026/snapshot.json"), "datasets/a/2026/snapshot.json")
expect("inside: parent within", S.inside("datasets/a/b.json", "../c.json"), "datasets/c.json")
for bad in ("../../../x", "/etc/passwd", "file:///etc/passwd", "/vsicurl/https://x/y", "C:\\x.gpkg", "c:/x.gpkg", "http://x/y", "\\\\server\\x"):
    expect(f"inside refuses {bad}", S.inside("datasets/a/b.json", bad), None)
expect("inside: https file", S.inside("a.json", "https://x.org/f.tif"), "https://x.org/f.tif")
expect("check nextcloud", S.check_address("nextcloud", "https://nc.example.org/s/abc"), None)
expect("check web needs https", S.check_address("web", "http://x/catalog.json") is not None, True)
nc = S.Source("g", "nextcloud", "G", "https://nc.example.org/s/abc123")
expect("nextcloud base", S.base_of(nc), "/vsicurl/https://nc.example.org/public.php/dav/files/abc123/")
expect("nextcloud shown without code", S.display(nc), "https://nc.example.org/s/…")

# -- reading, as a local folder -----------------------------------------------------------------------------------------
local = S.Source("test-group", "local", "Test group", top)
content = S.read_source(local)
expect("summary", S.summary(content), "Test group, 3 datasets, 5 problems")
problems = "\n".join(content.problems)
for words in ("../outside/catalog.json", "etc/passwd", "/etc/hosts.gpkg", "/vsicurl/", "no attribution"):
    expect(f"problem: {words}", words in problems, True)
new = next(d for d in content.datasets if d["id"] == "new")
expect("two layers of one GeoPackage", [(f["name"], f["layer"]) for f in new["snapshots"][0]["files"]], [("plots", "plots"), ("trees", "trees")])

# -- into the catalogue ---------------------------------------------------------------------------------------------------
catalogue, _ = load_catalogue(os.environ["SEMANTICGIS_CATALOGUE"])
known = catalogue.datasets["sgis-000972"]
before = len(known.share)
mine = S.attach(catalogue, local, content)
expect("known dataset gains the source's snapshot", (len(known.share) - before, known.share[-1]["source"]), (1, "test-group"))
expect("known keeps its title", known.title != "Jordarter, our copy", True)
expect("new dataset id", "test-group/new" in catalogue.datasets, True)
expect("new under its leaf", catalogue.datasets["test-group/new"] in catalogue.leaves["habitat-extent"].datasets, True)
expect("unknown leaf: not placed", catalogue.datasets["test-group/lost"].leaves, [])
expect("unknown leaf reported", any("no-such-leaf" in p for p in content.problems), True)
expect("attached", sorted(d.id for d in mine), ["sgis-000972", "test-group/lost", "test-group/new"])

trees = catalogue.datasets["test-group/new"].share[0]["files"][1]
uri, provider = layer_source(trees)
expect("GeoPackage layer source", (uri.endswith("survey.gpkg|layername=trees"), provider), (True, "ogr"))
layer = build_layer(trees, catalogue.datasets["test-group/new"])
expect("GeoPackage layer loads", (layer.isValid(), layer.featureCount()), (True, 1))
points = known.share[-1]["files"][0]
expect("GeoJSON loads", build_layer(points, known).isValid(), True)

# -- the panel ---------------------------------------------------------------------------------------------------------------
class StubBar:
    def __init__(self): self.messages = []
    def pushMessage(self, title, text, level=None, duration=None): self.messages.append(text)


class StubIface:
    def __init__(self): self.window = QMainWindow(); self.bar = StubBar()
    def messageBar(self): return self.bar
    def mainWindow(self): return self.window


KEYS._keys, KEYS.loaded = {}, True
dock = SemanticGisDock(StubIface())
dock.catalogue, _ = load_catalogue(os.environ["SEMANTICGIS_CATALOGUE"])
dock.verified_only.setChecked(False)
offline = S.Source("gone", "web", "Gone", "https://127.0.0.1:9/catalog.json")
dock._attach_sources([local, offline], {"test-group": (S.read_source(local), None), "gone": (None, "no answer")})
expect("unreachable source warns", any("Gone could not be read" in m for m in dock.iface.bar.messages), True)
dock.rebuild()
root = dock.model.invisibleRootItem()
branch = find(root, lambda i: i.text() == "Your sources")
expect("Your sources branch", branch is not None, True)
expect("source line", find(branch, lambda i: (i.data(ROLE) or ("",))[0] == "source" and i.data(ROLE)[1] == "test-group").text(),
       "Test group, 3 datasets, 6 problems")
expect("not placed group", find(branch, lambda i: i.text() == "Not placed (1)") is not None, True)
group = find(root, lambda i: i.text().startswith("📁 Test group, 2026-12-01"))
expect("source files under the catalogue dataset", group is not None, True)
data = find(group, lambda i: (i.data(ROLE) or ("",))[0] == "sharefile").data(ROLE)
expect("file lookup", dock._share_lookup(data)[2].url.endswith("points.geojson"), True)
expect("VPN hint for the RUC share", "RUC's VPN" in dock.vpn_hint("/vsicurl/https://nc.ruc.dk/public.php/dav/files/x/"), True)
expect("no VPN hint elsewhere", dock.vpn_hint("/vsicurl/https://nc.example.org/x"), "")
ruc = S.Source("ruc", "nextcloud", "RUC", "https://nc.ruc.dk/s/abc")
dock._attach_sources([ruc], {"ruc": (None, "not found or not allowed")})
expect("unreadable RUC source says VPN", "RUC's VPN" in dock.iface.bar.messages[-1], True)
dock._attach_sources([local, offline], {"test-group": (S.read_source(local), None), "gone": (None, "no answer")})
dock.rebuild()
expect("no page for a source dataset", dock.page_for(("dataset", "test-group/new", None)), "")

# -- a web folder: the same files through /vsicurl/ ---------------------------------------------------------------------
class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


handler = functools.partial(Quiet, directory=top)
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
web = S.Source("web-test", "web", "Web test", f"http://127.0.0.1:{server.server_address[1]}/catalog.json")
S.configure(web, "")
web_content = S.read_source(web)
expect("web folder read", S.summary(web_content), "Test group, 3 datasets, 5 problems")
web_file = next(d for d in web_content.datasets if d["id"] == "new")["snapshots"][0]["files"][0]["path"]
expect("web file path", web_file.startswith("/vsicurl/http://127.0.0.1:"), True)
try:
    S.read_source(S.Source("x", "web", "x", web.address.replace("catalog.json", "nope.json")))
    expect("missing web catalogue is an error", False, True)
except S.SourceError as error:
    expect("missing web catalogue is an error", "must hold a STAC catalogue" in str(error), True)
server.shutdown()

# -- a local folder without catalog.json ------------------------------------------------------------------------------------
os.rename(os.path.join(top, "catalog.json"), os.path.join(top, "catalog.off"))
scanned = S.read_source(local)
expect("folder without catalog.json: scanned", len(scanned.datasets), 3)
os.rename(os.path.join(top, "catalog.off"), os.path.join(top, "catalog.json"))

# -- Settings: Add source ----------------------------------------------------------------------------------------------------
dialog = SourceDialog("local", {"test-group"}, None, set(catalogue.leaves))
expect("Add disabled before Check", dialog.add.isEnabled(), False)
dialog.address.setText(top)
dialog.check()
expect("after Check", (dialog.add.isEnabled(), dialog.result.text()), (True, "Test group, 3 datasets, 6 problems"))
expect("Check reports the unknown leaf", "no-such-leaf" in dialog.problems.toPlainText(), True)
source, secret, user = dialog.value()
expect("new id avoids taken", source.id, "test-group-2")
dialog.address.setText(top + "/datasets")
expect("changing the address needs a new Check", dialog.add.isEnabled(), False)
nc_dialog = SourceDialog("nextcloud", set())
nc_dialog.address.setText("https://nc.example.org/s/abc")
expect("Nextcloud needs a password", (nc_dialog.check(), nc_dialog.result.text()), (False, "A Nextcloud share needs its password."))
expect("env lines", S.env_lines([nc], {"source:g": "pw"}),
       ["SGIS_SOURCE_G=https://nc.example.org/s/abc123", "SGIS_SOURCE_G_SECRET=pw"])

app.exitQgis()
print("ALL OK" if not failures else f"{failures} FAILED")
sys.exit(1 if failures else 0)
