"""The join as a Processing tool, with its Detect… button (needs network and DATAFORDELER_API_KEY).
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
from semanticgis import joinrun
r = processing.run("semanticgis:statbanktable", {"TABLE": "STRAF11", "SELECTION": "", "TIME_ROWS": False, "OUTPUT": "memory:"})["OUTPUT"]
QgsProject.instance().addMapLayer(r)
print("rows", r.featureCount(), [f.name() for f in r.fields()])
cat = joinrun.get_catalogue()
found, problems, cols = joinrun.candidates(r, cat, "DK")
for c in found: print("  ", c.describe())
print(problems)
os._exit(0)
