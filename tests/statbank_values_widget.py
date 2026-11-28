"""The Processing tool's Values field: a 'Choose values…' button shows the table's variables (needs the network).
  python tests/statbank_values_widget.py"""
import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qgis.core import QgsApplication
QgsApplication.setPrefixPath(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), True)
app = QgsApplication([], True); app.initQgis()
sys.path.append(os.path.join(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), "../Resources/qgis/python/plugins"))
from processing.core.Processing import Processing
Processing.initialize()
from qgis.PyQt.QtCore import Qt
from semanticgis import statbank
from semanticgis.statbank_dialog import StatBankDialog
from semanticgis.tools import SemanticGisProvider, statbank_values
expect_registered = statbank_values.register()
PROVIDER = SemanticGisProvider(); QgsApplication.processingRegistry().addProvider(PROVIDER)
fails = 0
def expect(label, got, want=True):
    global fails
    ok = got == want; fails += not ok; print(("ok   " if ok else "FAIL ") + label + ("" if ok else f": {got!r} != {want!r}"))
def pump(cond, s=60):
    t = time.time()
    while time.time() - t < s and not cond(): app.processEvents(); time.sleep(0.05)
    return cond()

expect("the widget type is registered", expect_registered)
alg = QgsApplication.processingRegistry().algorithmById("semanticgis:statbanktable")
try:                                                   # QGIS 4
    from processing.gui.algorithm_widget import AlgorithmWidget as AlgorithmDialog
except ImportError:                                    # QGIS 3
    from processing.gui.AlgorithmDialog import AlgorithmDialog
dlg = AlgorithmDialog(alg.create())
from qgis.gui import QgsGui, QgsProcessingGui
values = QgsGui.processingGuiRegistry().createParameterWidgetWrapper(alg.parameterDefinition("SELECTION"), QgsProcessingGui.WidgetType.Standard)
table = QgsGui.processingGuiRegistry().createParameterWidgetWrapper(alg.parameterDefinition("TABLE"), QgsProcessingGui.WidgetType.Standard)
from qgis.core import QgsProcessingContext
ctx = QgsProcessingContext()
kept = [values.createWrappedWidget(ctx), table.createWrappedWidget(ctx)]   # (in a dialog the layout keeps them)
values.postInitialize([values, table])
wrappers = {"SELECTION": values, "TABLE": table}
expect("the Values field has the Choose values button", (type(values).__name__, values.button.text()), ("ValuesWrapper", "Choose values…"))
from qgis.PyQt.QtWidgets import QPushButton
expect("the button is in the tool's own dialog", any(b.text() == "Choose values…" for b in dlg.findChildren(QPushButton)))
table.setParameterValue("KMSTA003", ctx)
expect("the button reads the table from the Table field", values.table_text(), "KMSTA003")

picker = StatBankDialog(None, None, picker=True, table=values.table_text())
expect("the picker fetches the table by itself", pump(lambda: picker.info is not None))
kb = next(picker.tree.topLevelItem(i) for i in range(picker.tree.topLevelItemCount()) if picker.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole) == "KIRKEBEV")
for j in range(3):
    kb.child(j).setCheckState(0, Qt.CheckState.Checked)
expect("OK is allowed", picker.ok_button.isEnabled())
text = picker.selection_text(); print("   ", text)
sel = statbank.parse_selection(text, picker.info)
expect("the text reads back as the ticked values", (sel["SOGN"] == [c for c, _ in picker.info.variables[0].values], len(sel["KIRKEBEV"]), len(sel["Tid"])), (True, 3, 1))   # the first is ticked by default
# the picker's table goes back into the Table field (FOLK1A left in the field + KMSTA003 typed gave FOLK1AKMSTA003)
table.setParameterValue("FOLK1AKMSTA003", ctx)
picker.exec = lambda: True
import semanticgis.statbank_dialog as SD
orig = SD.StatBankDialog
class Ready(orig):
    def __init__(self, *a, **k):
        super().__init__(*a, **{**k, "table": ""}); self.info = picker.info; self.selection_text = lambda: text
    def exec(self): return True
SD.StatBankDialog = Ready
values.choose()
SD.StatBankDialog = orig
expect("the Table field gets the picker's table", table.parameterValue(), "KMSTA003")
expect("the Table field starts empty", alg.parameterDefinition("TABLE").defaultValue() in (None, ""))
values.setParameterValue(text, ctx)
expect("the field returns the text to the tool", values.parameterValue(), text)
picker.deleteLater(); dlg.deleteLater(); app.processEvents(); del values, table, wrappers, picker, dlg, kept
print("FAILS:", fails); app.exitQgis(); sys.exit(1 if fails else 0)
