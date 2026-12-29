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
from qgis.PyQt.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel, QLineEdit, QMessageBox, QProgressDialog, QVBoxLayout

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
    from .rowtable import missing as gaps
    return gaps(row)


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
    def __init__(self, folder, catalogue=None, parent=None):
        super().__init__(parent)
        from qgis.PyQt.QtWidgets import QFormLayout

        from .rowtable import RowTable

        self.folder, self.catalogue = folder, catalogue
        self.setWindowTitle(f"Describe {os.path.basename(folder.rstrip('/')) or folder}")
        self.resize(1040, 520)
        layout = QVBoxLayout(self)
        intro = QLabel("Each ticked file is saved as a snapshot of a dataset in this folder (in <code>datasets/</code>), "
                       "described as below. Your working files are not changed. Files described before and not changed "
                       "since are not ticked. Fill in what is missing, or leave it: the dataset is then listed under "
                       "<i>Not placed</i> or with its licence <i>not decided</i>.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.name = QLineEdit(self._folder_name())
        self.name.setPlaceholderText("Name of the folder, shown in the panel")
        form = QFormLayout()
        form.addRow("Name of the folder", self.name)
        layout.addLayout(form)
        self.rows = rows_for(folder, catalogue)
        for row in self.rows:
            row["label"] = row["found"].label + ("  (described before)" if row["before"] else "")
            row["tooltip"] = row["found"].path + (f"\nA copy of {row['derived_from'].title}" if row["derived_from"] else "")
        self.table = RowTable(self.rows, catalogue.leaves if catalogue else {}, "File")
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

    def collect(self):
        return self.table.collect()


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
