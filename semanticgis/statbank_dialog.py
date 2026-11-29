"""Dialog: import a table from Danmarks Statistik's StatBank as a wide QGIS table, ready to calculate and join."""

from qgis.core import Qgis, QgsApplication, QgsFeature, QgsField, QgsMessageLog, QgsProject, QgsTask, QgsVectorLayer
from qgis.PyQt.QtCore import QMetaType, Qt, QTimer
from qgis.PyQt.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QWidget, QLabel, QLineEdit, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from . import statbank
from .layers import PROPERTY_PREFIX

try:
    STRING, DOUBLE = QMetaType.Type.QString, QMetaType.Type.Double
    QgsField("probe", STRING)
except (AttributeError, TypeError):
    from qgis.PyQt.QtCore import QVariant
    STRING, DOUBLE = QVariant.String, QVariant.Double

CODE = Qt.ItemDataRole.UserRole


def build_layer(info, wide, url):
    """A table layer (no geometry) from a wide table: code and label per row variable, one number column per cell."""
    layer = QgsVectorLayer("None", f"{info.id} — {info.title}" + (f" ({', '.join(wide.fixed)})" if wide.fixed else ""), "memory")
    p = layer.dataProvider()
    fields = [QgsField(n, STRING, comment=a) for n, a, _, _ in wide.row_fields] + [QgsField(c.name, DOUBLE, comment=c.alias) for c in wide.columns]
    p.addAttributes(fields)
    layer.updateFields()
    for i, (n, a, _, _) in enumerate(wide.row_fields):
        layer.setFieldAlias(i, a)
    for j, c in enumerate(wide.columns):
        layer.setFieldAlias(len(wide.row_fields) + j, c.alias)
    feats = []
    for row in wide.rows:
        f = QgsFeature(layer.fields())
        f.setAttributes([None if v is None else (float(v) if k >= len(wide.row_fields) else v) for k, v in enumerate(row)])
        feats.append(f)
    p.addFeatures(feats)
    for key, value in {"statbank_table": info.id, "statbank_title": info.title, "statbank_unit": info.unit,
                       "statbank_updated": info.updated, "statbank_url": url, "attribution": f"Kilde: Danmarks Statistik, {info.id}"}.items():
        layer.setCustomProperty(PROPERTY_PREFIX + key, value)
    return layer


class StatBankDialog(QDialog):
    def __init__(self, iface, catalogue, parent=None, open_join=None, picker=False, table=""):
        """picker: only choose the values (for the Processing tool's Values field): OK returns them as selection_text()."""
        super().__init__(parent)
        self.picker = picker
        self.iface, self.catalogue, self.open_join = iface, catalogue, open_join
        self.info, self.layer, self._tasks = None, None, set()
        self.setWindowTitle("Import a table from Danmarks Statistik")
        self.setMinimumWidth(620); self.setMinimumHeight(560)
        layout = QVBoxLayout(self)
        intro = QLabel("Fetches a StatBank table straight from Danmarks Statistik (no file to download or edit): codes and names "
                       "for each area, and one number column per combination of the other values you tick — e.g. Kvinder and "
                       "Maend, or one column per period — so you can calculate ratios and changes in the field calculator, "
                       "and join the table to the map. Give a table code (FOLK1A) or paste a link to the table.")
        intro.setWordWrap(True); layout.addWidget(intro)
        row = QHBoxLayout()
        self.table = QLineEdit(); self.table.setPlaceholderText("FOLK1A"); self.table.returnPressed.connect(self.fetch_info)
        # the table is fetched by itself when typing stops (Enter and the button still work)
        self._typing = QTimer(self); self._typing.setSingleShot(True); self._typing.setInterval(800); self._typing.timeout.connect(self._typed)
        self.table.textEdited.connect(lambda _: self._typing.start())
        self._fetched = None
        self.fetch_button = QPushButton("Fetch table"); self.fetch_button.clicked.connect(self.fetch_info)
        row.addWidget(self.table); row.addWidget(self.fetch_button); layout.addLayout(row)
        self.title = QLabel(); self.title.setWordWrap(True); layout.addWidget(self.title)
        # the levels hiding in the area column (country, regions, municipalities…): one click selects a whole level
        self.level_box = QWidget(); self.level_row = QHBoxLayout(self.level_box); self.level_row.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.level_box); self.level_box.hide()
        self.tree = QTreeWidget(); self.tree.setHeaderLabels(["Variables and values (tick what you want)"])
        self.tree.itemChanged.connect(self._changed); layout.addWidget(self.tree)
        self.time_rows = QCheckBox("Keep time as rows (one row per area and period) instead of one column per period")
        self.time_rows.toggled.connect(self._changed); layout.addWidget(self.time_rows)
        self.size = QLabel(); layout.addWidget(self.size)
        buttons = QHBoxLayout()
        self.import_button = QPushButton("Import table"); self.import_button.setEnabled(False); self.import_button.clicked.connect(self.run_import)
        self.join_button = QPushButton("Join it to the map…"); self.join_button.setEnabled(False); self.join_button.clicked.connect(self._join)
        buttons.addWidget(self.import_button); buttons.addWidget(self.join_button); buttons.addStretch(); layout.addLayout(buttons)
        self.details = QLabel(); self.details.setWordWrap(True); layout.addWidget(self.details)
        if picker:
            self.setWindowTitle("Choose the values to import from Danmarks Statistik")
            intro.setText("Tick the values to fetch; OK writes them into the tool's Values field. Variables left unticked that "
                          "can be left out give their total.")
            for w in (self.time_rows, self.import_button, self.join_button):
                w.hide()
            box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            box.accepted.connect(self.accept); box.rejected.connect(self.reject)
            self.ok_button = box.button(QDialogButtonBox.StandardButton.Ok); self.ok_button.setEnabled(False)
            layout.addWidget(box)
        if table:
            self.table.setText(table)
            QTimer.singleShot(0, self.fetch_info)

    def _start(self, task):
        self._tasks.add(task)
        task.taskCompleted.connect(lambda: self._tasks.discard(task)); task.taskTerminated.connect(lambda: self._tasks.discard(task))
        QgsApplication.taskManager().addTask(task)

    # -- the table's variables ----------------------------------------------------------------------
    def _typed(self):
        tid = statbank.table_id(self.table.text())
        if tid and len(tid) >= 4 and tid != self._fetched:
            self.fetch_info()

    def fetch_info(self):
        self._typing.stop()
        tid = statbank.table_id(self.table.text())
        if not tid:
            self.details.setText("Give a table code such as FOLK1A, or a link to a table on statistikbanken.dk."); return
        self._fetched = tid
        self.fetch_button.setEnabled(False); self.details.setText(f"Fetching the description of {tid}…")

        def task_function(task):
            return statbank.parse_tableinfo(statbank.fetch(statbank.tableinfo_url(tid)))

        def done(exception, info=None):
            self.fetch_button.setEnabled(True)
            if exception is not None:
                self._fetched = None
                QgsMessageLog.logMessage(f"StatBank {tid}: {exception!r}", "SemanticGIS", Qgis.MessageLevel.Warning)
                self.details.setText(f"Could not fetch {tid}: {exception}" + (" (is the code right? It is shown at the top of the table's page on statistikbanken.dk)" if "404" in str(exception) or "400" in str(exception) else "")); return
            try:
                self.show_info(info)
            except Exception as error:          # say it, rather than leave the dialog waiting
                import traceback
                QgsMessageLog.logMessage(f"StatBank {tid}: {traceback.format_exc()}", "SemanticGIS", Qgis.MessageLevel.Critical)
                self.details.setText(f"Could not show the variables of {tid}: {error}"); return
            self.details.setText("Tick the values you want under each variable, then Import table.")

        self._start(QgsTask.fromFunction(f"Fetch StatBank table {tid}", task_function, on_finished=done))

    def show_info(self, info):
        self.info = info
        self.title.setText(f"<b>{info.id}: {info.title}</b> ({info.unit}; updated {info.updated[:10]})")
        self.join_levels = statbank.join_levels(getattr(self.catalogue, "join_keys", None))
        self.join_codes = list(self.join_levels.values())
        sel = info.default_selection(self.join_codes)
        area = info.area(self.join_codes)
        self.area_var = area
        self.area_levels = info.levels(area, self.join_levels) if area else []
        self._fill_levels()
        self.tree.blockSignals(True); self.tree.clear()
        for v in info.variables:
            what = "the map: one row per area" if v is area else "time" if v.time else "leave all unticked for the total" if v.elimination else "tick at least one"
            top = QTreeWidgetItem([f"{v.id} — {v.text} ({len(v.values)} values; {what})"])
            top.setData(0, CODE, v.id); top.setFlags(top.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable)
            for code, label in v.values:
                it = QTreeWidgetItem([f"{code}  {label}" if code != label else code]); it.setData(0, CODE, code)
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(0, Qt.CheckState.Checked if code in sel.get(v.id, []) else Qt.CheckState.Unchecked)
                top.addChild(it)
            self.tree.addTopLevelItem(top)
            top.setExpanded(not v.map and len(v.values) <= 12)
        self.tree.blockSignals(False); self._changed()

    LEVEL_NAMES = {"country": "the whole country", "municipality": "municipalities", "region": "regions", "parish": "parishes",
                   "postcode-area": "postcode areas", "other": "other areas"}

    def _fill_levels(self):
        while self.level_row.count():
            w = self.level_row.takeAt(0).widget()
            if w:
                w.deleteLater()
        if len(self.area_levels) < 2:
            self.level_box.hide(); return
        self.level_row.addWidget(QLabel(f"{self.area_var.id}: select"))
        for name, codes in [("all", [c for c, _ in self.area_var.values])] + self.area_levels:
            b = QPushButton(f"{'all' if name == 'all' else self.LEVEL_NAMES.get(name, name)} ({len(codes)})")
            b.setToolTip("Only these areas: " + ", ".join(codes[:12]) + (" …" if len(codes) > 12 else ""))
            b.clicked.connect(lambda _=False, codes=codes: self.select_area(codes))
            self.level_row.addWidget(b)
        self.level_row.addStretch(); self.level_box.show()

    def select_area(self, codes):
        """Tick exactly these codes of the area variable."""
        want = set(codes)
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top.data(0, CODE) == self.area_var.id:
                for j in range(top.childCount()):
                    top.child(j).setCheckState(0, Qt.CheckState.Checked if top.child(j).data(0, CODE) in want else Qt.CheckState.Unchecked)
        self.tree.blockSignals(False); self._changed()

    def selection(self):
        sel = {}
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            codes = [top.child(j).data(0, CODE) for j in range(top.childCount()) if top.child(j).checkState(0) == Qt.CheckState.Checked]
            if codes:
                sel[top.data(0, CODE)] = codes
        return sel

    def _changed(self, *args):
        if not self.info:
            return
        sel = self.selection(); n = statbank.cells(sel, self.info)
        missing = [v.id for v in self.info.variables if not v.elimination and v.id not in sel]
        ok = not missing and 0 < n <= statbank.MAX_CELLS
        self.size.setText(f"{n:,} cells selected" + (f" — tick at least one value of {', '.join(missing)}" if missing else "")
                          + (f" — too many (at most {statbank.MAX_CELLS:,})" if n > statbank.MAX_CELLS else ""))
        self.import_button.setEnabled(ok)
        if self.picker:
            self.ok_button.setEnabled(not missing and n > 0)

    def selection_text(self):
        """The ticked values as the Processing tool writes them: VARIABLE=code,code; '*' for all; VARIABLE= for the total."""
        sel, parts = self.selection(), []
        for v in self.info.variables:
            codes = sel.get(v.id)
            level = next((n for n, c in getattr(self, "area_levels", []) if v is self.area_var and set(c) == set(codes or [])), None)
            if codes and level:
                parts.append(f"{v.id}=@{level}")                 # a whole level: stays right when the codes change
            elif codes:
                parts.append(f"{v.id}=" + ("*" if len(codes) == len(v.values) else ",".join(codes)))
            elif v.elimination:
                parts.append(f"{v.id}=")
        return "; ".join(parts)

    # -- import -------------------------------------------------------------------------------------
    def run_import(self):
        info, sel = self.info, self.selection(); url = statbank.data_url(info.id, sel)
        area = info.area(getattr(self, "join_codes", None)); rows = [area.id] if area else [next(v.id for v in info.variables if not v.time)]
        time_rows = self.time_rows.isChecked()
        self.import_button.setEnabled(False); self.details.setText(f"Fetching {statbank.cells(sel, info):,} cells…")

        def task_function(task):
            return statbank.pivot(statbank.read_jsonstat(statbank.fetch_data(info.id, sel, info=info)), rows, time_as_rows=time_rows)

        def done(exception, wide=None):
            self.import_button.setEnabled(True)
            if exception is not None:
                self.details.setText(f"Import failed: {exception}"); return
            self.layer = build_layer(info, wide, url)
            QgsProject.instance().addMapLayer(self.layer)
            self.iface.setActiveLayer(self.layer)
            self.join_button.setEnabled(self.open_join is not None)
            cols = ", ".join(c.name for c in wide.columns[:6]) + (" …" if len(wide.columns) > 6 else "")
            self.details.setText(f"Added '{self.layer.name()}': {len(wide.rows)} rows; columns {cols}. "
                                 f"In the field calculator e.g. \"{wide.columns[-1].name}\" / \"{wide.columns[0].name}\".")
            self.iface.messageBar().pushMessage("SemanticGIS", f"Imported {info.id} from Danmarks Statistik", Qgis.MessageLevel.Success, 5)

        self._start(QgsTask.fromFunction(f"Import StatBank {info.id}", task_function, on_finished=done))

    def _join(self):
        if self.open_join and self.layer:
            self.open_join(self.layer)
