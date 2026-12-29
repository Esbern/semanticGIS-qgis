"""Offscreen: Save snapshots of several layers at once (snapshot.py, Layers panel › SemanticGIS), with the study area:
each layer a dataset, a map picture refused in its row; how a layer was made (the Processing runs in QGIS's history, here a
history of the test's own, in memory) saved with it as workflow.html and in snapshot.json. Clip project layers to one
GeoPackage no longer saves snapshots, and the layers it adds keep their leaf. Nothing is written to the QGIS settings.

  QT_QPA_PLATFORM=offscreen SEMANTICGIS_CATALOGUE=<folder or URL> python tests/snapshots_many.py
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
from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsRasterLayer, QgsRectangle, QgsVectorLayer
from qgis.gui import QgsHistoryProviderRegistry

from semanticgis import snapshot as N
from semanticgis import sources as S
from semanticgis import workflow
from semanticgis.catalogue import load_catalogue
from semanticgis.layers import PROPERTY_PREFIX

failures = 0


def expect(label, got, want):
    global failures
    good = got == want
    failures += not good
    print(f"{'ok  ' if good else 'FAIL'} {label}: {got!r}" + ("" if good else f" (expected {want!r})"))


RECORDS = []
S.load_sources = lambda: list(RECORDS)
S.save_sources = lambda sources: RECORDS.__setitem__(slice(None), list(sources))
HISTORY = QgsHistoryProviderRegistry(None, True)       # in memory: no profile's history is touched
workflow.REGISTRY = HISTORY
catalogue, _ = load_catalogue(os.environ["SEMANTICGIS_CATALOGUE"])
top = tempfile.mkdtemp(prefix="sgis-many-")
folder = os.path.join(top, "data")
os.makedirs(folder)
N.add_folder(folder, "Rødovre project")

from semanticgis.tools import SemanticGisProvider
PROVIDER = SemanticGisProvider()            # keep a reference: the tools live only as long as it does
QgsApplication.processingRegistry().addProvider(PROVIDER)

points = QgsVectorLayer("Point?crs=EPSG:25832&field=n:integer", "Kindergartens", "memory")
fs = []
for i in range(10):
    f = QgsFeature(points.fields()); f.setAttributes([i]); f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(710000 + 100 * i, 6175000))); fs.append(f)
points.dataProvider().addFeatures(fs)
points.setCustomProperty(PROPERTY_PREFIX + "dataset", "sgis-000972")
points.setCustomProperty(PROPERTY_PREFIX + "leaf", "surface-deposit")
md = points.metadata(); md.setTitle("Danmarks Digitale Jordartskort"); md.setLicenses(["CC-BY-4.0"]); md.setRights(["GEUS"]); points.setMetadata(md)
area = QgsVectorLayer("Polygon?crs=EPSG:25832", "Study area", "memory")
f = QgsFeature(); f.setGeometry(QgsGeometry.fromRect(QgsRectangle(709950, 6174900, 710450, 6175100))); area.dataProvider().addFeatures([f])
picture = QgsRasterLayer("type=xyz&url=https://tile.openstreetmap.org/{z}/{x}/{y}.png", "OSM", "wms")
QgsProject.instance().addMapLayers([points, area])

# a step made with Processing, recorded as the Processing dialog records it
res = processing.runAndLoadResults("native:buffer", {"INPUT": points, "DISTANCE": 30, "OUTPUT": "TEMPORARY_OUTPUT"})
buffered = QgsProject.instance().mapLayer(res["OUTPUT"])
buffered.setName("Kindergartens, 30 m")
HISTORY.addEntry("processing", {"algorithm_id": "native:buffer", "parameters": {"inputs": {"INPUT": points.id(), "DISTANCE": 30, "OUTPUT": "TEMPORARY_OUTPUT"}},
                                "python_command": "", "results": {"OUTPUT": res["OUTPUT"]}, "log": ""})

dialog = N.SnapshotDialog(None, catalogue, [points, buffered, picture])
expect("one row per layer", [r["label"] for r in dialog.rows], ["Kindergartens", "Kindergartens, 30 m", "OSM"])
expect("map picture blocked", (dialog.rows[2]["include"], dialog.table.item(2, 6).text()), (False, "map picture: not data"))
expect("study area offered", any(dialog.extent.itemText(i).startswith("Study area: Study area") for i in range(dialog.extent.count())), True)
dialog.extent.setCurrentIndex(next(i for i in range(dialog.extent.count()) if dialog.extent.itemText(i).startswith("Study area: Study area")))
rows = dialog.table.collect()
rows[1]["title"] = "Kindergarten buffers"
saved, errors = N.save_rows(dialog, rows, today=datetime.date(2026, 12, 29))
expect("saved two, none failed", (len(saved), errors), (2, []))
catalog = json.load(open(os.path.join(folder, "datasets", "catalog.json")))
expect("one dataset each", sorted(l["href"].split("/")[0] for l in catalog["links"]), ["kindergarten-buffers", "kindergartens"])
snap = lambda d: json.load(open(os.path.join(folder, "datasets", d, "2026-12-29", "snapshot.json")))
expect("clipped to the study area", snap("kindergartens")["assets"]["data"]["semanticgis:layers"][0]["table:row_count"], 5)
w = snap("kindergarten-buffers")["properties"].get("semanticgis:workflow") or {}
expect("workflow: the buffer step", [(s["step"], s["algorithm"]) for s in w.get("steps", [])], [(1, "native:buffer")])
expect("workflow: its settings", w["steps"][0]["settings"].get("DISTANCE"), "30")
expect("workflow: a script to run it again", "processing.run('native:buffer'" in w.get("script", ""), True)
expect("workflow.html beside the data", os.path.isfile(os.path.join(folder, "datasets", "kindergarten-buffers", "2026-12-29", "workflow.html")), True)
expect("workflow is metadata, not data", snap("kindergarten-buffers")["assets"]["workflow"]["roles"], ["metadata"])
expect("no workflow for a loaded layer", "semanticgis:workflow" in snap("kindergartens")["properties"], False)
content = S.read_source(S.Source("roedovre-project", "local", "Rødovre project", folder))
expect("read back: html not listed as a file", [len(d["snapshots"][0]["files"]) for d in content.datasets], [1, 1])

# the clip tool: no folder option any more; the layers it adds keep their leaf
alg = QgsApplication.processingRegistry().algorithmById("semanticgis:cliptogeopackage")
expect("clip tool: no folder option", alg.parameterDefinition("FOLDER"), None)
processing.run("semanticgis:cliptogeopackage", {"AREA": area, "ONLY_VISIBLE": False, "LOAD_RESULT": True, "OUTPUT": os.path.join(top, "c.gpkg")})
clipped = next(l for l in QgsProject.instance().mapLayers().values() if l.source().startswith(os.path.join(top, "c.gpkg")) and l.name() == "Kindergartens")
expect("clipped layer keeps its leaf", clipped.customProperty(PROPERTY_PREFIX + "leaf"), "surface-deposit")
expect("clipped layer keeps its dataset", clipped.customProperty(PROPERTY_PREFIX + "dataset"), "sgis-000972")

app.exitQgis()
print("ALL OK" if not failures else f"{failures} FAILED")
sys.exit(1 if failures else 0)
