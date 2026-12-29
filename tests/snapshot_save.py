"""Offscreen: Save a snapshot (snapshot.py) into a SemanticGIS folder made here: the whole layer, the map view, a study
area, a raster; a second copy the same day; the folder read back as a source, the copy listed under its original as
'your copy'; Add source › Local folder on an empty folder offers to make it a SemanticGIS folder.
Source records are kept in memory: nothing is written to the QGIS settings.

  QT_QPA_PLATFORM=offscreen SEMANTICGIS_CATALOGUE=<folder or URL> python tests/snapshot_save.py
"""
import datetime, json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qgis.core import QgsApplication
QgsApplication.setPrefixPath(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), True)
app = QgsApplication([], True); app.initQgis()
sys.path.append(os.path.join(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), "../Resources/qgis/python/plugins"))
from processing.core.Processing import Processing
Processing.initialize()
import processing
from osgeo import gdal, osr
from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsRasterLayer, QgsRectangle, QgsVectorLayer
from qgis.PyQt.QtWidgets import QMainWindow

from semanticgis import snapshot as N
from semanticgis import sources as S
from semanticgis.access import KEYS
from semanticgis.catalogue import load_catalogue
from semanticgis.dock import ROLE, SemanticGisDock
from semanticgis.layers import PROPERTY_PREFIX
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


RECORDS = []                                         # Settings › Sources, in memory
S.load_sources = lambda: list(RECORDS)
S.save_sources = lambda sources: RECORDS.__setitem__(slice(None), list(sources))

top = tempfile.mkdtemp(prefix="sgis-snapshots-")
folder = os.path.join(top, "Rødovre project", "data")
os.makedirs(folder)
catalogue, _ = load_catalogue(os.environ["SEMANTICGIS_CATALOGUE"])
original = catalogue.datasets["sgis-000972"]
leaf = original.leaves[0] if original.leaves else "firms"

# -- the folder -----------------------------------------------------------------------------------------------------------
expect("not yet a SemanticGIS folder", S.is_semanticgis_folder(folder), False)
source = N.add_folder(folder, "Rødovre project")
expect("made a SemanticGIS folder", S.is_semanticgis_folder(folder), True)
expect("added to Sources", [(s.id, s.type, s.name) for s in RECORDS], [("roedovre-project", "local", "Rødovre project")])
expect("a save target", [s.id for s in S.save_targets()], ["roedovre-project"])
N.add_folder(folder, "Rødovre project")
expect("added once", len(RECORDS), 1)
expect("empty folder reads", S.summary(S.read_source(source)), "Rødovre project, 0 datasets, no problems")

# -- layers ---------------------------------------------------------------------------------------------------------------
points = QgsVectorLayer("Point?crs=EPSG:25832&field=name:string&field=n:integer", "Kindergartens", "memory")
features = []
for i in range(10):
    f = QgsFeature(points.fields()); f.setAttributes([f"k{i}", i]); f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(710000 + 100 * i, 6175000)))
    features.append(f)
points.dataProvider().addFeatures(features)
points.setCustomProperty(PROPERTY_PREFIX + "dataset", "sgis-000972")      # as if loaded from the panel
points.setCustomProperty(PROPERTY_PREFIX + "leaf", leaf)
md = points.metadata(); md.setLicenses(["CC-BY-4.0"]); md.setRights(["GEUS"]); md.setHistory(["2026-12-29 loaded from the SemanticGIS catalogue"]); points.setMetadata(md)
area = QgsVectorLayer("Polygon?crs=EPSG:25832", "Study area", "memory")
f = QgsFeature(); f.setGeometry(QgsGeometry.fromRect(QgsRectangle(709950, 6174900, 710450, 6175100))); area.dataProvider().addFeatures([f])
QgsProject.instance().addMapLayers([points, area])

tif = os.path.join(top, "dem.tif")
ds = gdal.GetDriverByName("GTiff").Create(tif, 200, 100, 1, gdal.GDT_Float32)
ds.SetGeoTransform([700000, 10, 0, 6180000, 0, -10]); srs = osr.SpatialReference(); srs.ImportFromEPSG(25832); ds.SetProjection(srs.ExportToWkt())
ds.GetRasterBand(1).Fill(42.0); ds = None
dem = QgsRasterLayer(tif, "Terrain")

expect("can save a vector", N.can_save(points), None)
expect("can save a file raster", N.can_save(dem), None)
picture = QgsRasterLayer("type=xyz&url=https://tile.openstreetmap.org/{z}/{x}/{y}.png", "OSM", "wms")
expect("a map picture is refused", "map picture" in (N.can_save(picture) or ""), True)

# -- saving -----------------------------------------------------------------------------------------------------------------
day = datetime.date(2026, 12, 29)
name, snap, data, _ = N.save_snapshot(points, folder, "Kindergartens in Rødovre", "Points", [leaf], "CC-BY-4.0", "GEUS", original, today=day)
expect("dataset folder", (name, os.path.relpath(snap, folder)), ("kindergartens-in-roedovre", "datasets/kindergartens-in-roedovre/2026-12-29"))
expect("GeoParquet written", (os.path.basename(data), QgsVectorLayer(data, "x", "ogr").featureCount()), ("kindergartens-in-roedovre.parquet", 10))
item = json.load(open(os.path.join(snap, "snapshot.json")))
props = item["properties"]
expect("snapshot: derived from", props["semanticgis:derived_from"]["sgis_id"], "sgis-000972")
expect("snapshot: no own sgis_id", "semanticgis:sgis_id" in props, False)
expect("snapshot: crs and rows", (props["proj:code"], item["assets"]["data"]["semanticgis:layers"][0]["table:row_count"]), ("EPSG:25832", 10))
expect("snapshot: columns", [c["name"] for c in item["assets"]["data"]["semanticgis:layers"][0]["table:columns"]], ["name", "n"])
expect("snapshot: history has the step", any("Save a snapshot" in h for h in props["semanticgis:history"]), True)
expect("snapshot: bbox in WGS 84", 11 < item["bbox"][0] < 13 and 55 < item["bbox"][1] < 56, True)

_, snap2, _, _ = N.save_snapshot(points, folder, "Kindergartens in Rødovre", "Points", [leaf], "CC-BY-4.0", "GEUS", original,
                                 "view", QgsRectangle(709950, 6174900, 710250, 6175100), today=day)
expect("second copy the same day", os.path.basename(snap2), "2026-12-29-2")
expect("map view: features touching it", QgsVectorLayer(os.path.join(snap2, "kindergartens-in-roedovre.parquet"), "x", "ogr").featureCount(), 3)
collection = json.load(open(os.path.join(folder, "datasets", "kindergartens-in-roedovre", "collection.json")))
expect("collection lists both", [l["href"] for l in collection["links"] if l["rel"] == "item"], ["2026-12-29/snapshot.json", "2026-12-29-2/snapshot.json"])

_, snap3, data3, _ = N.save_snapshot(points, folder, "Kindergartens near the park", "", [leaf], "CC-BY-4.0", "GEUS", original,
                                     "area", area.extent(), area, today=day)
expect("study area: clipped", QgsVectorLayer(data3, "x", "ogr").featureCount(), 5)

_, snap4, data4, _ = N.save_snapshot(dem, folder, "Terrain of Rødovre", "Heights", [], "not-decided", "Own", None,
                                     "view", QgsRectangle(700500, 6179000, 701500, 6179500), today=day)
cog = gdal.Open(data4)
expect("raster: COG of the view", (cog.RasterXSize, cog.RasterYSize, cog.GetMetadataItem("LAYOUT", "IMAGE_STRUCTURE")), (100, 50, "COG"))
cog = None
expect("raster: no leftovers", sorted(os.listdir(snap4)), ["snapshot.json", "terrain-of-roedovre.tif"])
catalog = json.load(open(os.path.join(folder, "datasets", "catalog.json")))
expect("datasets/catalog.json", sorted(l["href"] for l in catalog["links"]),
       ["kindergartens-in-roedovre/collection.json", "kindergartens-near-the-park/collection.json", "terrain-of-roedovre/collection.json"])
try:
    N.save_snapshot(points, top, "x")
    expect("refuses a plain folder", False, True)
except N.SnapshotError as error:
    expect("refuses a plain folder", "not a SemanticGIS folder" in str(error), True)

# -- read back, in the panel ---------------------------------------------------------------------------------------------
content = S.read_source(source)
expect("read back", S.summary(content), "Rødovre project, 3 datasets, no problems")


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
dock._attach_sources([source], {source.id: (S.read_source(source), None)})
problems = dock.sources[0][1].problems
expect("problems: only the terrain's missing leaf", [p.split(":")[0] for p in problems], ["terrain-of-roedovre"])
copy = dock.catalogue.datasets["roedovre-project/kindergartens-in-roedovre"]
expect("copy knows its original", copy.derived_from, "sgis-000972")
expect("copy takes the original's leaves", copy.leaves, [leaf])
expect("copy not twice in the leaf", copy in dock.catalogue.leaves[leaf].datasets, original.id not in [d.id for d in dock.catalogue.leaves[leaf].datasets])
dock.rebuild()
root = dock.model.invisibleRootItem()
mine = find(root, lambda i: i.text().startswith("📁 Your copy in Rødovre project, 2026-12-29"))
expect("listed under the original as your copy", mine is not None, True)
data = find(mine, lambda i: (i.data(ROLE) or ("",))[0] == "sharefile").data(ROLE)
from semanticgis.layers import build_layer
leaf_, ds_, service = dock._share_lookup(data)
expect("your copy loads", build_layer(service, ds_).featureCount() in (10, 3, 5), True)

# -- Add source › Local folder on an empty folder --------------------------------------------------------------------------
empty = os.path.join(top, "empty")
os.makedirs(empty)
dialog = SourceDialog("local", set(), None, set(catalogue.leaves), set(catalogue.datasets))
dialog.address.setText(empty)
dialog.check()
expect("empty folder: not yet", (dialog.result.text(), dialog.make.isHidden(), dialog.add.isEnabled()),
       ("This folder is not a SemanticGIS folder yet.", False, False))
dialog.name.setText("Field work")
dialog._make()
expect("made, and can be added", (S.is_semanticgis_folder(empty), dialog.add.isEnabled(), dialog.make.isHidden()), (True, True, True))
expect("its name", json.load(open(os.path.join(empty, "catalog.json")))["title"], "Field work")

# -- the dialog's prefill ---------------------------------------------------------------------------------------------------
dlg = N.SnapshotDialog(None, catalogue, points)
expect("dialog: original found", dlg.original.id if dlg.original else None, "sgis-000972")
expect("dialog: leaf checked", dlg.picker.checked(), [leaf])
expect("dialog: folder offered", dlg.folder.currentData(), folder)
expect("dialog: study area offered", [dlg.extent.itemText(i) for i in range(dlg.extent.count())][-1], "Study area: Study area")
expect("dialog: licence and attribution", (dlg.licence.text(), dlg.attribution.text()), ("CC-BY-4.0", "GEUS"))

# a layer that kept only its metadata (a tool's output, or a GeoPackage opened again): leaves from its keywords
reopened = QgsVectorLayer("Point?crs=EPSG:25832", "Reopened", "memory")
md = reopened.metadata(); md.setKeywords({"SemanticGIS": ["sgis-000972", leaf]}); reopened.setMetadata(md)
dlg2 = N.SnapshotDialog(None, catalogue, reopened)
expect("keywords: leaf ticked", dlg2.picker.checked(), [leaf])
expect("keywords: original found", dlg2.original.id if dlg2.original else None, "sgis-000972")
expect("ticked leaves listed first", dlg2.picker.item(0).data(256), leaf)
plain = QgsVectorLayer("Point?crs=EPSG:25832", "Drawn by hand", "memory")
dlg3 = N.SnapshotDialog(None, catalogue, plain)
expect("own layer: nothing ticked", dlg3.picker.checked(), [])

# DHM WCS loaded from In Denmark (no leaf): its leaf through the Datafordeleren register, Elevation
dhm = QgsVectorLayer("Point?crs=EPSG:25832", "DHM WCS", "memory")      # stands in for the WCS: only its properties matter
dhm.setCustomProperty(PROPERTY_PREFIX + "dataset", "datafordeler:4:5"); dhm.setCustomProperty(PROPERTY_PREFIX + "leaf", "")
dlg4 = N.SnapshotDialog(None, catalogue, dhm)
expect("register dataset: leaf through its register", dlg4.picker.checked(), ["elevation"])

app.exitQgis()
print("ALL OK" if not failures else f"{failures} FAILED")
sys.exit(1 if failures else 0)
