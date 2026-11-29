"""Levels in an area column (STRAF11: country, regions and municipalities in one OMRÅDE): the picker's level buttons,
@region in the tool, and Detect listing the levels together (needs network and DATAFORDELER_API_KEY).
  SEMANTICGIS_CATALOGUE=<folder> python tests/statbank_levels.py"""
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

from qgis.PyQt.QtWidgets import QPushButton
from semanticgis import joinrun
from semanticgis.statbank_dialog import StatBankDialog
cat = joinrun.get_catalogue()
d = StatBankDialog(None, cat, picker=True, table="STRAF11")
expect("the picker reads the table", pump(lambda: d.info is not None, 60))
buttons = {b.text(): b for b in d.findChildren(QPushButton)}
print("   ", [t for t in buttons if "(" in t])
expect("level buttons for the area column", {"all (106)", "the whole country (1)", "municipalities (99)", "regions (5)"} <= set(buttons))
buttons["regions (5)"].click()
text = d.selection_text(); print("   ", text)
expect("a whole level is written as @region", "OMRÅDE=@region" in text)
r = processing.run("semanticgis:statbanktable", {"TABLE": "STRAF11", "SELECTION": text, "OUTPUT": "memory:"})["OUTPUT"]
QgsProject.instance().addMapLayer(r)
expect("the tool fetches the five regions", sorted(f["OMRAADE_kode"] for f in r.getFeatures()), ["081", "082", "083", "084", "085"])
L = processing.run("semanticgis:jointable", {"INPUT": r, "OUTPUT": "memory:"})["OUTPUT"]
expect("a regions-only table joins to the regions without help", (L.featureCount(), sorted(f["ref_id"] for f in L.getFeatures())), (5, ["1081", "1082", "1083", "1084", "1085"]))
full = processing.run("semanticgis:statbanktable", {"TABLE": "STRAF11", "SELECTION": "", "OUTPUT": "memory:"})["OUTPUT"]
QgsProject.instance().addMapLayer(full)
found, _, _ = joinrun.candidates(full, cat, "DK")
for c in found[:4]: print("   ", c.describe()[:110])
expect("Detect lists municipality then region for the mixed column", [getattr(c.source, "join_key", None) for c in found[:2]], ["municipality-code", "region-code"])
print("FAILS:", fails); sys.stdout.flush(); os._exit(1 if fails else 0)
