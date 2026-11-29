"""The StatBank table says what its area column holds (metadata, a level column) and the join reads it before it guesses
(needs network and DATAFORDELER_API_KEY).   SEMANTICGIS_CATALOGUE=<folder> python tests/statbank_metadata.py"""
import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qgis.core import QgsApplication, QgsFeature, QgsField, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QMetaType
QgsApplication.setPrefixPath(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), True)
app = QgsApplication([], True); app.initQgis()
sys.path.append(os.path.join(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), "../Resources/qgis/python/plugins"))
from processing.core.Processing import Processing
Processing.initialize()
import processing
from semanticgis.access import KEYS
from semanticgis.tools import SemanticGisProvider, join_detect
REG = join_detect.register()
PROVIDER = SemanticGisProvider(); QgsApplication.processingRegistry().addProvider(PROVIDER)
KEYS.use({"datafordeler": os.environ["DATAFORDELER_API_KEY"]})
fails = 0
def expect(label, got, want=True):
    global fails
    ok = got == want; fails += not ok; print(("ok   " if ok else "FAIL ") + label + ("" if ok else f": {got!r} != {want!r}"))
def pump(cond, s=120):
    t = time.time()
    while time.time() - t < s and not cond(): app.processEvents(); time.sleep(0.05)
    return cond()

import tempfile
from qgis.core import QgsVectorFileWriter
from semanticgis.layers import PROPERTY_PREFIX
res = processing.runAndLoadResults("semanticgis:statbanktable", {"TABLE": "STRAF11", "SELECTION": "", "OUTPUT": "TEMPORARY_OUTPUT"})
app.processEvents()
t = QgsProject.instance().mapLayer(res["OUTPUT"]) or next(iter(QgsProject.instance().mapLayersByName(res["OUTPUT"])), None)
t = t or [l for l in QgsProject.instance().mapLayers().values()][-1]
print("    name:", t.name())
expect("named after the table", t.name().startswith("STRAF11 — Anmeldte forbrydelser"))
md = t.metadata(); print("    abstract:", md.abstract()[:120].replace("\n", " "))
expect("the API's description in the metadata", "Anmeldte forbrydelser efter område" in md.abstract() and md.identifier() == "statbank:STRAF11")
expect("links to statistikbanken.dk", any("statistikbanken.dk/STRAF11" in l.url for l in md.links()))
expect("the area column is named in the properties", (t.customProperty(PROPERTY_PREFIX + "area_field"), t.customProperty(PROPERTY_PREFIX + "area_level_field")), ("OMRAADE_kode", "OMRAADE_level"))
levels = {f["OMRAADE_level"] for f in t.getFeatures()}
expect("each row has its level", levels, {"country", "municipality", "region", "other"})
J = processing.run("semanticgis:jointable", {"INPUT": t, "OUTPUT": "memory:"})["OUTPUT"]
expect("without Level: the largest level, from the table (no guess)", J.featureCount(), 99)
J = processing.run("semanticgis:jointable", {"INPUT": t, "LEVEL": "region", "OUTPUT": "memory:"})["OUTPUT"]
expect("Level region: the five regions", sorted(f["ref_id"] for f in J.getFeatures()), ["1081", "1082", "1083", "1084", "1085"])
J = processing.run("semanticgis:jointable", {"INPUT": t, "REFERENCE": "region-code", "OUTPUT": "memory:"})["OUTPUT"]
expect("Reference region-code picks the region rows too", J.featureCount(), 5)
gpkg = os.path.join(tempfile.mkdtemp(), "straf11.gpkg")
o = QgsVectorFileWriter.SaveVectorOptions(); o.driverName = "GPKG"
QgsVectorFileWriter.writeAsVectorFormatV3(t, gpkg, QgsProject.instance().transformContext(), o)
g = QgsVectorLayer(gpkg, "straf11 saved", "ogr"); QgsProject.instance().addMapLayer(g)
expect("a saved copy has no properties", g.customProperty(PROPERTY_PREFIX + "area_field"), None)
J = processing.run("semanticgis:jointable", {"INPUT": g, "LEVEL": "region", "OUTPUT": "memory:"})["OUTPUT"]
expect("... but its level column still says which rows are regions", J.featureCount(), 5)
from semanticgis import joinrun
found, _, _ = joinrun.candidates(t, joinrun.get_catalogue(), "DK")
expect("Detect: one candidate per level, as the table says", [(c.level_name, getattr(c.source, "join_key", None)) for c in found], [("municipality", "municipality-code"), ("region", "region-code")])
try:
    processing.run("semanticgis:jointable", {"INPUT": t, "LEVEL": "parish", "OUTPUT": "memory:"}); expect("an absent level is refused", False)
except Exception as e:
    expect("an absent level is refused", "No column" in str(e) or "does not say" in str(e))
# the metadata follows the join, and stays in a saved file
def loaded(res):
    app.processEvents()
    return QgsProject.instance().mapLayer(res["OUTPUT"]) or [l for l in QgsProject.instance().mapLayers().values()][-1]
J = loaded(processing.runAndLoadResults("semanticgis:jointable", {"INPUT": t, "LEVEL": "region", "OUTPUT": "TEMPORARY_OUTPUT"}))
a = J.metadata().abstract(); print("    joined:", J.name(), "|", a[-220:].replace("\n", " "))
expect("the joined layer keeps the table's metadata", "Anmeldte forbrydelser efter område" in a and J.metadata().identifier() == "statbank:STRAF11")
expect("... and says what it was joined to", "Joined by SemanticGIS to region units" in a and "the region rows" in a)
expect("... with the geometry's source in the rights", any("DAGI" in r for r in J.metadata().rights()))
expect("the table's properties follow", (J.customProperty(PROPERTY_PREFIX + "statbank_table"), J.customProperty(PROPERTY_PREFIX + "join_reference")), ("STRAF11", "join-key/region-code"))
out = os.path.join(tempfile.mkdtemp(), "joined.gpkg")
processing.runAndLoadResults("semanticgis:jointable", {"INPUT": t, "LEVEL": "region", "OUTPUT": out}); app.processEvents()
again = QgsVectorLayer(out, "opened again", "ogr")
expect("a joined GeoPackage holds the metadata when opened again", "Joined by SemanticGIS" in again.metadata().abstract() and "Anmeldte forbrydelser" in again.metadata().abstract())
sb = os.path.join(tempfile.mkdtemp(), "straf11.gpkg")
processing.runAndLoadResults("semanticgis:statbanktable", {"TABLE": "STRAF11", "SELECTION": "OMRÅDE=@region", "OUTPUT": sb}); app.processEvents()
expect("so does the StatBank table saved as a GeoPackage", QgsVectorLayer(sb, "x", "ogr").metadata().identifier(), "statbank:STRAF11")
print("FAILS:", fails); sys.stdout.flush(); os._exit(1 if fails else 0)
