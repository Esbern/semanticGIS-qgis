"""The table that *Save a snapshot* and *Describe this folder* share: one row per layer, with its title, description, leaf,
licence and attribution to check or fill in, and what is still missing.

A row is a dict: label, tooltip, title, description, leaves (leaf ids; the first is shown and can be changed, the others are
kept), licence, attribution, include, and optionally blocked (why the row cannot be saved: shown, not ticked)."""
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QAbstractItemView, QComboBox, QCompleter, QHeaderView, QTableWidget, QTableWidgetItem

COLUMNS = ("Title", "Description", "Leaf", "Licence", "Attribution", "Missing")
TEXT = {1: "title", 2: "description", 4: "licence", 5: "attribution"}   # column -> row key
LEAF, MISSING = 3, 6


def missing(row):
    if row.get("blocked"):
        return [row["blocked"]]
    return [name for name, value in (("title", row["title"]), ("leaf", row["leaves"]), ("licence", row["licence"]),
                                     ("attribution", row["attribution"])) if not value]


class RowTable(QTableWidget):
    def __init__(self, rows, leaves, first_column="Layer", parent=None):
        super().__init__(len(rows), len(COLUMNS) + 1, parent)
        self.rows = rows
        self.leaf_titles = {l.title: l.id for l in (leaves or {}).values()}
        self.leaf_by_id = {v: k for k, v in self.leaf_titles.items()}
        self.setHorizontalHeaderLabels((first_column,) + COLUMNS)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.horizontalHeader().setStretchLastSection(True)
        self._filling = True
        for r, row in enumerate(rows):
            item = QTableWidgetItem(row["label"])
            flags = Qt.ItemFlag.ItemIsEnabled | (Qt.ItemFlag.ItemIsUserCheckable if not row.get("blocked") else Qt.ItemFlag.NoItemFlags)
            item.setFlags(flags)
            item.setCheckState(Qt.CheckState.Checked if row["include"] and not row.get("blocked") else Qt.CheckState.Unchecked)
            item.setToolTip(row.get("tooltip") or "")
            self.setItem(r, 0, item)
            for c, key in TEXT.items():
                cell = QTableWidgetItem(row[key] or "")
                if key == "description":
                    cell.setToolTip(row[key] or "")
                self.setItem(r, c, cell)
            self.setCellWidget(r, LEAF, self._leaf_box(row["leaves"]))
            gap = QTableWidgetItem()
            gap.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.setItem(r, MISSING, gap)
        self._filling = False
        for r in range(len(rows)):
            self._mark(r)
        for c, width in enumerate((200, 160, 150, 180, 90, 140)):
            self.setColumnWidth(c, width)
        self.itemChanged.connect(lambda item: self._mark(item.row()) if item.column() in TEXT else None)

    def _leaf_box(self, leaves):
        box = QComboBox()
        box.setEditable(True)
        box.addItem("")
        names = sorted(self.leaf_titles, key=str.lower)
        box.addItems(names)
        completer = QCompleter(names, box)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        box.setCompleter(completer)
        box.setCurrentText(self.leaf_by_id.get(leaves[0], leaves[0]) if leaves else "")
        box.setToolTip(", ".join(self.leaf_by_id.get(l, l) for l in leaves) if len(leaves) > 1 else "Type to search the leaves")
        box.currentTextChanged.connect(lambda _=None, b=box: self._mark(self._row_of(b)))
        return box

    def _row_of(self, widget):
        return next((r for r in range(self.rowCount()) if self.cellWidget(r, LEAF) is widget), 0)

    def read(self, r):
        """Row r as edited."""
        row = self.rows[r]
        row["include"] = self.item(r, 0).checkState() == Qt.CheckState.Checked and not row.get("blocked")
        for c, key in TEXT.items():
            row[key] = self.item(r, c).text().strip()
        text = self.cellWidget(r, LEAF).currentText().strip()
        first = self.leaf_titles.get(text) or (text if text in self.leaf_by_id else None)
        row["leaves"] = ([first] + [l for l in row["leaves"][1:] if l != first]) if first else []
        return row

    def collect(self):
        return [self.read(r) for r in range(self.rowCount())]

    def _mark(self, r):
        if self._filling or self.cellWidget(r, LEAF) is None:
            return
        gaps = missing(self.read(r))
        self.blockSignals(True)
        self.item(r, MISSING).setText(", ".join(gaps) if gaps else "✓")
        self.blockSignals(False)
