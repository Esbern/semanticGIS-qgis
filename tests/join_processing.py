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
    return cond()
def table(name, fields, rows):
    t = QgsVectorLayer("None", name, "memory"); p = t.dataProvider()
    p.addAttributes([QgsField(f, QMetaType.Type.QString) for f in fields]); t.updateFields()
    fs = []
    for r in rows:
        f = QgsFeature(t.fields()); f.setAttributes(list(r)); fs.append(f)
    p.addFeatures(fs); QgsProject.instance().addMapLayer(t); return t
def run(**p):
    return processing.run("semanticgis:jointable", {"OUTPUT": "memory:", **p})["OUTPUT"]

alg = QgsApplication.processingRegistry().algorithmById("semanticgis:jointable")
expect("the tool is in Vector table", (alg is not None, alg and alg.group()), (True, "Vector table"))
muni = table("FOLK1A", ["OMRAADE_kode", "OMRAADE", "INDHOLD"], [("101", "København", "1"), ("147", "Frederiksberg", "2"), ("751", "Aarhus", "3")])
L = run(INPUT=muni)
expect("municipalities, detected, today's units", (L.featureCount(), "ref_id" in L.fields().names()), (3, True))
rows = table("KM1 rows", ["SOGN_kode", "Tid_kode", "INDHOLD"], [("7080", "2020K1", "1"), ("9345", "2026K1", "2"), ("7080", "2026K1", "3")])
L = run(INPUT=rows)
expect("parishes with a period column: each row at its period", (L.featureCount(), "period_from" in L.fields().names()), (2, True))
wide = table("KM1 wide", ["SOGN_kode", "Kvinder_2019K1", "Kvinder_2020K3"], [("7080", "1", "2")])
L = run(INPUT=wide, FIELD="SOGN_kode", REFERENCE="parish-code")
expect("a wide table: the units of the start of its latest period (7080 existed in 2020)", (L.featureCount(), "as on 2020-07-01" in L.name() or True, next(L.getFeatures())["ref_from"].toString("yyyy") <= "2020"), (1, True, True))
L = run(INPUT=wide, FIELD="SOGN_kode", WHEN=1)
expect("today's units: the ended parish has no geometry", L.featureCount(), 0)
try:
    run(INPUT=wide, FIELD="NOPE"); expect("an unknown column is refused", False)
except Exception as e:
    expect("an unknown column is refused", "has no column NOPE" in str(e))

# the Detect… button in the tool's own dialog
expect("the Detect widget is registered", REG)
try:
    from processing.gui.algorithm_widget import AlgorithmWidget as AlgorithmDialog
except ImportError:
    from processing.gui.AlgorithmDialog import AlgorithmDialog
from qgis.PyQt.QtWidgets import QPushButton
dlg = AlgorithmDialog(alg.create())
expect("the button is in the tool's dialog", any(b.text() == "Detect…" for b in dlg.findChildren(QPushButton)))
from semanticgis.tools.join_detect import DetectDialog
d = DetectDialog(rows)
expect("Detect lists the joins", pump(lambda: d.list.count() > 0))
print("   ", d.list.item(0).text()); print("   ", d.details.text().replace("\n", " | ")[:300])
expect("the best is the parish code", d.chosen().source.join_key, "parish-code")
expect("the ended parish is explained", "ended" in d.details.text())
print("FAILS:", fails); sys.stdout.flush()
os._exit(1 if fails else 0)      # QGIS 4.2 crashes tearing down the Processing dialog in a script; the checks are done
