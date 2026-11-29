"""Danmarks Statistik's regions (084) join to DAGI's (1084): FOLK1A from StatBank through both tools (needs network and DATAFORDELER_API_KEY).
  SEMANTICGIS_CATALOGUE=<folder> python tests/join_processing.py"""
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
r = processing.run("semanticgis:statbanktable", {"TABLE": "FOLK1A", "SELECTION": "", "TIME_ROWS": False, "OUTPUT": "memory:"})["OUTPUT"]
QgsProject.instance().addMapLayer(r)
print("    FOLK1A rows:", r.featureCount(), [f.name() for f in r.fields()])
L = processing.run("semanticgis:jointable", {"INPUT": r, "REFERENCE": "region-code", "OUTPUT": "memory:"})["OUTPUT"]
print("    regions joined:", L.featureCount(), sorted((f["OMRAADE_kode"], f["ref_id"]) for f in L.getFeatures()))
expect("FOLK1A's five regions join to DAGI's", L.featureCount(), 5)
L = processing.run("semanticgis:jointable", {"INPUT": r, "OUTPUT": "memory:"})["OUTPUT"]
print("    detected:", L.featureCount(), "rows")
expect("detected without help: the municipalities (the larger set)", L.featureCount() >= 98)
print("FAILS:", fails); sys.stdout.flush(); os._exit(1 if fails else 0)
