"""The Join column field of 'Join a table to reference units' in the Processing dialog: the column, and a Detect… button
that lists the possible joins (column → reference units, with how much matches and notes) and fills in the one chosen.
Registered with QGIS's Processing GUI registry like statbank_values (QGIS 4.5 has no Python widget wrappers)."""
from qgis.core import QgsApplication, QgsMapLayer, QgsProcessingContext, QgsProcessingParameterString, QgsProject, QgsTask
from qgis.gui import QgsAbstractProcessingParameterWidgetWrapper, QgsGui, QgsProcessingParameterWidgetFactoryInterface
from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton, QVBoxLayout, QWidget

WIDGET_TYPE = "semanticgis_join_detect"
_factory = None


class DetectDialog(QDialog):
    """Detects the joins of `layer` in a background task and lists them; chosen() is the candidate picked."""

    def __init__(self, layer, country="DK", parent=None, catalogue=None):
        super().__init__(parent)
        self.layer, self.country, self.catalogue = layer, country, catalogue
        self.found, self.columns, self._tasks = [], {}, set()
        self.setWindowTitle(f"Joins found for {layer.name()}")
        self.setMinimumWidth(620)
        v = QVBoxLayout(self)
        self.status = QLabel("Reading the reference units… (the first time per country can take a few seconds)"); self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.list = QListWidget(); self.list.currentRowChanged.connect(self._show); self.list.itemDoubleClicked.connect(lambda _: self.accept())
        v.addWidget(self.list)
        self.details = QLabel(); self.details.setWordWrap(True); v.addWidget(self.details)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept); box.rejected.connect(self.reject)
        self.ok = box.button(QDialogButtonBox.StandardButton.Ok); self.ok.setEnabled(False)
        v.addWidget(box)
        self.start()

    def start(self):
        from .. import joinrun
        try:
            catalogue = self.catalogue or joinrun.get_catalogue()
        except RuntimeError as e:
            self.status.setText(str(e)); return

        def task_function(task):
            return joinrun.candidates(self.layer, catalogue, self.country, task=task)

        def done(exception, result=None):
            if exception is not None:
                self.status.setText(f"Detection failed: {exception}"); return
            self.show_found(*result)

        task = QgsTask.fromFunction("Detect SemanticGIS join", task_function, on_finished=done)
        self._tasks.add(task)
        task.taskCompleted.connect(lambda: self._tasks.discard(task)); task.taskTerminated.connect(lambda: self._tasks.discard(task))
        QgsApplication.taskManager().addTask(task)

    def show_found(self, found, problems, columns):
        from .. import joinrun
        self.found, self.columns = found[:10], columns
        for c in self.found:
            self.list.addItem((f"[{c.level_name}, as the table says] " if getattr(c, "from_table", False) else "") + c.describe() + (" — needs your Datafordeleren API key" if joinrun.needs_key(c.source) else ""))
        self.status.setText(("Choose the join:" if self.found else "No column of this table matches reference units.")
                            + "".join(f"\n{p}" for p in problems))
        if self.found:
            self.list.setCurrentRow(0)

    def _show(self, row):
        from ..join import explain
        self.ok.setEnabled(0 <= row < len(self.found))
        if not self.ok.isEnabled():
            return
        c = self.found[row]
        notes = explain(c, self.columns.get(c.field, []))
        history = " Its units can be taken as they were on a date since 2018." if (getattr(c.source, "wfs", None) or {}).get("graphql") else ""
        self.details.setText(f"From: {c.source.title}.{history}\nUnmatched values (examples): {', '.join(c.unmatched) or 'none'}" + "".join(f"\n• {n}" for n in notes))

    def chosen(self):
        row = self.list.currentRow()
        return self.found[row] if 0 <= row < len(self.found) else None


def layer_of(value):
    """The layer a Processing layer widget's value names (a layer, its id, its source or name)."""
    if isinstance(value, QgsMapLayer):
        return value
    if not value:
        return None
    project = QgsProject.instance()
    text = str(value)
    return project.mapLayer(text) or next((l for l in project.mapLayers().values() if text in (l.source(), l.name())), None)


class DetectWrapper(QgsAbstractProcessingParameterWidgetWrapper):
    def __init__(self, parameter, type, parent=None):
        super().__init__(parameter, type, parent)
        self.others = {}

    def createWidget(self):
        box = QWidget(); row = QHBoxLayout(box); row.setContentsMargins(0, 0, 0, 0)
        self.text = QLineEdit(); self.text.setPlaceholderText("empty: detected when the tool runs")
        self.text.textChanged.connect(lambda _: self.widgetValueHasChanged.emit(self))
        self.button = QPushButton("Detect…"); self.button.setToolTip("Find which column joins to which reference units, and choose")
        self.button.clicked.connect(self.choose)
        row.addWidget(self.text); row.addWidget(self.button)
        return box

    def postInitialize(self, wrappers):
        super().postInitialize(wrappers)
        self.others = {w.parameterDefinition().name(): w for w in wrappers}

    def _value(self, name):
        w = self.others.get(name)
        try:
            return w.parameterValue() if w is not None else None
        except Exception:
            return None

    def choose(self):
        from .. import joinrun
        layer = layer_of(self._value("INPUT"))
        if layer is None:
            self.text.setPlaceholderText("choose the table first"); return
        dialog = DetectDialog(layer, str(self._value("COUNTRY") or "DK").upper(), self.text)
        if dialog.exec() and dialog.chosen() is not None:
            c = dialog.chosen()
            self.text.setText(c.field)
            ref = self.others.get("REFERENCE")
            if ref is not None:
                ref.setParameterValue(joinrun.source_key(c.source), QgsProcessingContext())
            lv = self.others.get("LEVEL")
            if lv is not None:
                lv.setParameterValue(getattr(c, "level_name", "") or "", QgsProcessingContext())

    def setWidgetValue(self, value, context):
        self.text.setText("" if value is None else str(value))

    def widgetValue(self):
        return self.text.text()


class DetectFactory(QgsProcessingParameterWidgetFactoryInterface):
    def parameterType(self):
        return WIDGET_TYPE

    def createWidgetWrapper(self, parameter, type):
        return DetectWrapper(parameter, type)

    def compatibleParameterTypes(self):
        return [QgsProcessingParameterString.typeName()]

    def compatibleOutputTypes(self):
        return []


def register():
    global _factory
    if _factory is None:
        f = DetectFactory()
        if QgsGui.processingGuiRegistry().addParameterWidgetFactory(f):
            _factory = f
    return _factory is not None


def unregister():
    global _factory
    if _factory is not None:
        QgsGui.processingGuiRegistry().removeParameterWidgetFactory(_factory)
        _factory = None


def registered():
    return _factory is not None
