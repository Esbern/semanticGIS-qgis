"""Describe this folder: the data files in a local folder become datasets of a SemanticGIS folder.

A student downloads data, clips it, draws on it; the files lie in the project folder. *Describe this folder…* lists one row
per layer found (each GeoPackage table, GeoParquet, FlatGeobuf, GeoJSON, Shapefile, CSV, GeoTIFF/COG), filled in from the
layer's metadata (the SemanticGIS plugin and its tools write title, licence, attribution, leaf and the dataset it is a copy
of into it), with what is missing marked. *Describe* saves each ticked row as a snapshot dated today (snapshot.py), in the
profile of the RUC share; the working files are not changed. Each snapshot records the file it was made from
(`semanticgis:source_file`: path in the folder, size, time changed), so *describe again* reuses that file's dataset and
ticks only the files changed since.
"""
import datetime
import json
import os

from qgis.core import QgsRasterLayer, QgsVectorLayer
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QCompleter, QDialog, QDialogButtonBox, QHeaderView,
                                 QLabel, QLineEdit, QMessageBox, QProgressDialog, QTableWidget, QTableWidgetItem, QVBoxLayout)

from . import snapshot as N
from . import sources as S

VECTOR_ENDINGS = (".gpkg", ".parquet", ".fgb", ".geojson", ".json", ".shp", ".csv")
RASTER_ENDINGS = (".tif", ".tiff")
SKIP_FOLDERS = {"datasets", "views", "__pycache__", "node_modules"}
MAX_DEPTH = 4


class Found:
    """One layer found in the folder."""

    def __init__(self, path, rel, table, kind):
        self.path, self.rel, self.table, self.kind = path, rel, table, kind     # kind: vector | raster
        stat = os.stat(path)
        self.size, self.changed = stat.st_size, datetime.datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")

    @property
    def key(self):
        return self.rel + (f"|{self.table}" if self.table else "")

    @property
    def label(self):
        return self.rel + (f" › {self.table}" if self.table else "")

    def layer(self):
        if self.kind == "raster":
            return QgsRasterLayer(self.path, os.path.splitext(os.path.basename(self.path))[0])
        uri = self.path + (f"|layername={self.table}" if self.table else "")
        return QgsVectorLayer(uri, self.table or os.path.splitext(os.path.basename(self.path))[0], "ogr")

    def stamp(self):
        return {"path": self.key, "size": self.size, "changed": self.changed}


def find_files(folder):
    """The layers in the folder's data files, outside datasets/ and hidden folders."""
    from osgeo import ogr

    out = []
    top = os.path.abspath(folder)
    for here, subfolders, files in os.walk(top):
        rel_here = os.path.relpath(here, top)
        depth = 0 if rel_here == "." else rel_here.count(os.sep) + 1
        subfolders[:] = sorted(s for s in subfolders if not s.startswith(".") and not (depth == 0 and s in SKIP_FOLDERS)
                               and not s.endswith("_rasters.aux"))
        if depth >= MAX_DEPTH:
            subfolders[:] = []
        for name in sorted(files):
            low = name.lower()
            path = os.path.join(here, name)
            rel = os.path.relpath(path, top).replace(os.sep, "/")
            if name.startswith(".") or low in ("catalog.json", "collection.json", "snapshot.json") or low.endswith(".aux.xml"):
                continue
            if low.endswith(RASTER_ENDINGS):
                out.append(Found(path, rel, None, "raster"))
            elif low.endswith(".gpkg"):
                ds = ogr.Open(path)
                if ds is None:
                    continue
                tables = [ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())]
                ds = None
                out += [Found(path, rel, t, "vector") for t in tables if not t.startswith(("layer_styles", "gpkg_", "rtree_"))]
            elif low.endswith(VECTOR_ENDINGS):
                if low.endswith(".json") and not _is_geojson(path):
                    continue
                out.append(Found(path, rel, None, "vector"))
    return out


def _is_geojson(path):
    try:
        with open(path, encoding="utf-8") as f:
            head = f.read(2000)
        return '"FeatureCollection"' in head or '"Feature"' in head
    except (OSError, UnicodeDecodeError):
        return False


def described_before(folder):
    """{file key: (dataset name, title, stamp)} from the folder's snapshots, the newest per file."""
    out = {}
    root = os.path.join(folder, "datasets")
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        dataset = os.path.join(root, name)
        if not os.path.isdir(dataset):
            continue
        for stamp in sorted(os.listdir(dataset)):
            path = os.path.join(dataset, stamp, "snapshot.json")
            try:
                with open(path, encoding="utf-8") as f:
                    props = json.load(f).get("properties") or {}
            except (OSError, ValueError):
                continue
            source = props.get("semanticgis:source_file") or {}
            if source.get("path"):
                out[source["path"]] = (name, props.get("title") or name, source)
    return out


def missing(row):
    return [name for name, value in (("title", row["title"]), ("leaf", row["leaves"]), ("licence", row["licence"]),
                                     ("attribution", row["attribution"])) if not value]


def rows_for(folder, catalogue=None):
    """One row per layer found: what it will be described with, and whether it changed since it was last described."""
    before = described_before(folder)
    rows = []
    for found in find_files(folder):
        layer = found.layer()
        if not layer.isValid():
            continue
        d = N.layer_defaults(layer, catalogue)
        title = d["title"]
        if not layer.metadata().title():          # a file without a title of its own: its name, readable
            title = (found.table or os.path.splitext(os.path.basename(found.path))[0]).replace("_", " ").strip()
            title = title[:1].upper() + title[1:]
        old = before.get(found.key)
        if old:
            title = old[1]
        changed = old is None or old[2].get("size") != found.size or old[2].get("changed") != found.changed
        rows.append({"found": found, "title": title, "description": d["description"], "leaves": d["leaves"],
                     "licence": d["licence"], "attribution": d["attribution"], "derived_from": d["derived_from"],
                     "before": old[0] if old else None, "include": changed})
    return rows


def describe(folder, name, rows, today=None, progress=None):
    """Save the included rows as snapshots. Returns (saved [(row, dataset name)], errors [(row, message)])."""
    S.init_folder(folder, name)
    saved, errors = [], []
    for i, row in enumerate(r for r in rows if r["include"]):
        if progress and not progress(i, row):
            break
        layer = row["found"].layer()
        try:
            dataset, *_ = N.save_snapshot(layer, folder, row["title"], row["description"], row["leaves"], row["licence"],
                                          row["attribution"], row["derived_from"], today=today,
                                          how=f"described from {row['found'].label} with Describe this folder",
                                          source_file=row["found"].stamp())
            saved.append((row, dataset))
        except Exception as error:               # one file that cannot be read or written does not stop the others
            errors.append((row, str(error)))
    return saved, errors


# -- the dialog ---------------------------------------------------------------------------------------------------------

class DescribeDialog(QDialog):
    COLUMNS = ("File", "Title", "Leaf", "Licence", "Attribution", "Missing")

    def __init__(self, folder, catalogue=None, parent=None):
        super().__init__(parent)
        self.folder, self.catalogue = folder, catalogue
        self.setWindowTitle(f"Describe {os.path.basename(folder.rstrip('/')) or folder}")
        self.resize(980, 520)
        layout = QVBoxLayout(self)
        intro = QLabel("Each ticked file is saved as a snapshot of a dataset in this folder (in <code>datasets/</code>), "
                       "described as below. Your working files are not changed. Files described before and not changed "
                       "since are not ticked. Fill in what is missing, or leave it: the dataset is then listed under "
                       "<i>Not placed</i> or with its licence <i>not decided</i>.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.name = QLineEdit(self._folder_name())
        self.name.setPlaceholderText("Name of the folder, shown in the panel")
        from qgis.PyQt.QtWidgets import QFormLayout
        form = QFormLayout()
        form.addRow("Name of the folder", self.name)
        layout.addLayout(form)
        self.rows = rows_for(folder, catalogue)
        self.leaf_titles = {l.title: l.id for l in (catalogue.leaves.values() if catalogue else [])}
        self.leaf_by_id = {v: k for k, v in self.leaf_titles.items()}
        self.table = QTableWidget(len(self.rows), len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        for r, row in enumerate(self.rows):
            item = QTableWidgetItem(row["found"].label + ("  (described before)" if row["before"] else ""))
            item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            item.setCheckState(Qt.CheckState.Checked if row["include"] else Qt.CheckState.Unchecked)
            item.setToolTip(row["found"].path + (f"\nA copy of {row['derived_from'].title}" if row["derived_from"] else ""))
            self.table.setItem(r, 0, item)
            self.table.setItem(r, 1, QTableWidgetItem(row["title"]))
            self.table.setCellWidget(r, 2, self._leaf_box(row["leaves"]))
            self.table.setItem(r, 3, QTableWidgetItem(row["licence"]))
            self.table.setItem(r, 4, QTableWidgetItem(row["attribution"]))
            gap = QTableWidgetItem()
            gap.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(r, 5, gap)
            self._mark(r)
        for c, width in enumerate((210, 170, 190, 90, 140)):
            self.table.setColumnWidth(c, width)
        self.table.itemChanged.connect(lambda item: self._mark(item.row()) if item.column() in (1, 3, 4) else None)
        layout.addWidget(self.table)
        if not self.rows:
            layout.addWidget(QLabel("<b>No data files found</b> (GeoPackage, GeoParquet, FlatGeobuf, GeoJSON, Shapefile, CSV, GeoTIFF)."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.go = buttons.addButton("Describe", QDialogButtonBox.ButtonRole.AcceptRole)
        self.go.setEnabled(bool(self.rows))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _folder_name(self):
        path = os.path.join(self.folder, "catalog.json")
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as f:
                    return json.load(f).get("title") or ""
            except (OSError, ValueError):
                pass
        return os.path.basename(self.folder.rstrip("/\\"))

    def _leaf_box(self, leaves):
        box = QComboBox()
        box.setEditable(True)
        box.addItem("")
        box.addItems(sorted(self.leaf_titles, key=str.lower))
        completer = QCompleter(sorted(self.leaf_titles, key=str.lower), box)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        box.setCompleter(completer)
        box.setCurrentText(self.leaf_by_id.get(leaves[0], leaves[0]) if leaves else "")
        box.setToolTip(", ".join(self.leaf_by_id.get(l, l) for l in leaves) if len(leaves) > 1 else "Type to search the leaves")
        box.currentTextChanged.connect(lambda _=None, b=box: self._mark(self._row_of(b)))
        return box

    def _row_of(self, widget):
        return next((r for r in range(self.table.rowCount()) if self.table.cellWidget(r, 2) is widget), 0)

    def _read(self, r):
        """Row r as edited in the table."""
        row = self.rows[r]
        row["include"] = self.table.item(r, 0).checkState() == Qt.CheckState.Checked
        row["title"] = self.table.item(r, 1).text().strip()
        text = self.table.cellWidget(r, 2).currentText().strip()
        first = self.leaf_titles.get(text) or (text if text in self.leaf_by_id else None)
        row["leaves"] = ([first] + [l for l in row["leaves"][1:] if l != first]) if first else []
        row["licence"] = self.table.item(r, 3).text().strip()
        row["attribution"] = self.table.item(r, 4).text().strip()
        return row

    def collect(self):
        return [self._read(r) for r in range(len(self.rows))]

    def _mark(self, r):
        if any(self.table.item(r, c) is None for c in (0, 1, 3, 4, 5)) or self.table.cellWidget(r, 2) is None:
            return
        gaps = missing(self._read(r))
        self.table.blockSignals(True)
        self.table.item(r, 5).setText(", ".join(gaps) if gaps else "✓")
        self.table.blockSignals(False)


def open_dialog(folder, catalogue=None, parent=None, iface=None):
    """Describe the folder; returns the folder's Source (added to Settings › Sources) or None."""
    catalogue = catalogue or N.current_catalogue()
    dialog = DescribeDialog(folder, catalogue, parent)
    if not dialog.exec():
        return None
    rows = dialog.collect()
    todo = [r for r in rows if r["include"] and r["title"]]
    for r in rows:
        if not r["title"]:
            r["include"] = False
    name = dialog.name.text().strip() or os.path.basename(folder.rstrip("/\\")) or "My data"
    wait = QProgressDialog("Describing…", "Stop", 0, max(len(todo), 1), parent)
    wait.setWindowModality(Qt.WindowModality.WindowModal)
    wait.setMinimumDuration(500)

    def progress(i, row):
        wait.setValue(i)
        wait.setLabelText(f"Saving {row['found'].label} …")
        QApplication.processEvents()
        return not wait.wasCanceled()

    source = N.add_folder(folder, name)
    saved, errors = describe(folder, name, rows, progress=progress)
    wait.setValue(max(len(todo), 1))
    text = f"{len(saved)} file{'s' if len(saved) != 1 else ''} described in {name}."
    if errors:
        text += "\n\nNot described:\n" + "\n".join(f"• {r['found'].label}: {e}" for r, e in errors)
    if iface is not None and not errors:
        from qgis.core import Qgis
        iface.messageBar().pushMessage("SemanticGIS", text, Qgis.MessageLevel.Success, 8)
    else:
        QMessageBox.information(parent, "SemanticGIS", text)
    return source
