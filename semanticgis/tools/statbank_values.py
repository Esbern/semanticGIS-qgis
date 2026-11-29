"""The Values field of 'Import a table from Danmarks Statistik' in the Processing dialog: the text, and a 'Choose values…'
button that shows the table's variables to tick.

Registered with QGIS's Processing GUI registry as a widget type (works in QGIS 3.x and 4.x; QGIS 4.5 has no Python
widget wrappers any more). Without the registration (qgis_process, tests) the field is plain text.
"""
from qgis.core import QgsProcessingParameterString
from qgis.gui import QgsAbstractProcessingParameterWidgetWrapper, QgsGui, QgsProcessingParameterWidgetFactoryInterface
from qgis.PyQt.QtWidgets import QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from .. import statbank

WIDGET_TYPE = "semanticgis_statbank_values"
TABLE = "TABLE"
_factory = None


class ValuesWrapper(QgsAbstractProcessingParameterWidgetWrapper):
    def __init__(self, parameter, type, parent=None):
        super().__init__(parameter, type, parent)
        self.table_wrapper = None

    def createWidget(self):
        box = QWidget(); row = QHBoxLayout(box); row.setContentsMargins(0, 0, 0, 0)
        self.text = QPlainTextEdit(); self.text.setPlaceholderText("e.g. KØN=1,2; Tid=2025K4  (empty: the defaults)"); self.text.setMaximumHeight(70)
        self.text.textChanged.connect(lambda: self.widgetValueHasChanged.emit(self))
        col = QVBoxLayout(); self.button = QPushButton("Choose values…"); self.button.clicked.connect(self.choose)
        self.button.setToolTip("Show the table's variables and codes to tick")
        col.addWidget(self.button); col.addStretch()
        row.addWidget(self.text); row.addLayout(col)
        return box

    def postInitialize(self, wrappers):
        super().postInitialize(wrappers)
        self.table_wrapper = next((w for w in wrappers if w.parameterDefinition().name() == TABLE), None)

    def table_text(self):
        try:
            v = self.table_wrapper.parameterValue() if self.table_wrapper is not None else None
        except Exception:
            v = None
        return str(v) if v else ""

    def choose(self):
        from ..statbank_dialog import StatBankDialog
        try:
            from ..joinrun import get_catalogue
            catalogue = get_catalogue()              # its join keys tell the levels of an area column
        except Exception:
            catalogue = None
        dialog = StatBankDialog(None, catalogue, self.text, picker=True, table=self.table_text())
        if dialog.exec() and dialog.info is not None:
            self.text.setPlainText(dialog.selection_text())
            # the values belong to the table the picker showed: write its code into the Table field
            if self.table_wrapper is not None and statbank.table_id(self.table_text()) != dialog.info.id:
                from qgis.core import QgsProcessingContext
                self.table_wrapper.setParameterValue(dialog.info.id, QgsProcessingContext())

    def setWidgetValue(self, value, context):
        self.text.setPlainText("" if value is None else str(value))

    def widgetValue(self):
        return self.text.toPlainText()


class ValuesFactory(QgsProcessingParameterWidgetFactoryInterface):
    def parameterType(self):
        return WIDGET_TYPE

    def createWidgetWrapper(self, parameter, type):
        return ValuesWrapper(parameter, type)

    def compatibleParameterTypes(self):
        return [QgsProcessingParameterString.typeName()]

    def compatibleOutputTypes(self):
        return []


def register():
    global _factory
    if _factory is None:
        f = ValuesFactory()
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
