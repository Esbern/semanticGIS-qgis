"""Save a snapshot: a copy of a layer (all of it, the map view or a study area) in a SemanticGIS folder.

Layers panel › right-click › Save a snapshot (SemanticGIS)…. The copy is written as the RUC share's files are:

  datasets/<name>/collection.json           the dataset: title, description, licence, attribution, leaves, derived from
  datasets/<name>/<date>/snapshot.json      this copy: date, extent, CRS, history, the file and its columns
  datasets/<name>/<date>/<name>.parquet     the data (GeoParquet for vectors, Cloud Optimized GeoTIFF for rasters)

and linked from datasets/catalog.json, so the folder, added as a Local folder source, shows the copy in the panel. A copy
of a catalogue dataset (a layer loaded from the panel) records `semanticgis:derived_from` and is listed under that
dataset as *your copy*; it never claims the dataset's own sgis_id. A newer copy of the same title is a new snapshot of
the same dataset. Snapshots are never changed afterwards.
"""
import datetime
import json
import os
import re

from qgis.core import (Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsMapLayer, QgsProject, QgsRasterLayer,
                       QgsRectangle, QgsVectorFileWriter, QgsVectorLayer, QgsWkbTypes)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog,
                                 QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton)

from . import sources as S
from .layers import PROPERTY_PREFIX

PICTURES = {"wms", "xyz", "arcgismapserver", "vectortile", "mbtilesvectortiles"}   # map images, not data
TOOL = "Save a snapshot"


class SnapshotError(Exception):
    pass


def slug(text):
    text = text.lower().translate(str.maketrans({"æ": "ae", "ø": "oe", "å": "aa", "é": "e", "ü": "u", "ö": "oe", "ä": "ae"}))
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60] or "dataset"


def can_save(layer):
    """None when the layer's data can be copied, else why not."""
    if layer is None:
        return "No layer."
    if layer.type() == QgsMapLayer.LayerType.RasterLayer and layer.providerType().lower() in PICTURES:
        return "This layer is a map picture from a web service (WMS, WMTS, tiles), not data: there is nothing to copy. Use a WCS or a file."
    if not layer.isValid():
        return "The layer is not valid."
    if layer.type() in (QgsMapLayer.LayerType.VectorLayer, QgsMapLayer.LayerType.RasterLayer):
        return None
    return "Only vector and raster layers can be saved as snapshots."


def wgs84_bbox(rect, crs):
    if rect is None or rect.isNull():                    # a line of points has a box without height: still a box
        return None
    out = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance()).transformBoundingBox(rect)
    return [round(out.xMinimum(), 6), round(out.yMinimum(), 6), round(out.xMaximum(), 6), round(out.yMaximum(), 6)]


# -- writing the data ----------------------------------------------------------------------------------------------------

def write_vector(layer, path, extent=None, area=None):
    """GeoParquet of the layer: all features, those that touch `extent` (layer CRS), or clipped to the `area` layer."""
    source = layer
    if area is not None:
        import processing
        from qgis.core import QgsProcessing

        result = processing.run("native:clip", {"INPUT": layer, "OVERLAY": area, "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT})
        source = result["OUTPUT"]
        if isinstance(source, str):
            source = QgsVectorLayer(source, layer.name(), "ogr")
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName, options.fileEncoding = "Parquet", "UTF-8"
    if extent is not None and area is None:
        options.filterExtent = extent
    error, message, *_ = QgsVectorFileWriter.writeAsVectorFormatV3(source, path, QgsProject.instance().transformContext(), options)
    if error != QgsVectorFileWriter.WriterError.NoError:
        raise SnapshotError(f"Could not write GeoParquet: {message}")
    written = QgsVectorLayer(path, "check", "ogr")
    if not written.isValid():
        raise SnapshotError("The written GeoParquet cannot be read back.")
    columns = [{"name": f.name(), "type": f.typeName()} for f in written.fields()]
    return {"rows": written.featureCount(), "columns": columns, "crs": written.crs(), "extent": written.extent(),
            "media": "application/vnd.apache.parquet", "geometry": QgsWkbTypes.displayString(written.wkbType())}


def write_raster(layer, path, rect):
    """A Cloud Optimized GeoTIFF of the layer within `rect` (layer CRS) at its own resolution, read through its provider
    (so a WCS works as well as a file)."""
    from osgeo import gdal

    from .tools.clip_to_geopackage import clip_raster

    temporary = path + ".part.tif"
    error = clip_raster(layer, rect, temporary, QgsProject.instance().transformContext())
    if error:
        raise SnapshotError(f"Could not copy the raster: {error}")
    try:
        result = gdal.Translate(path, temporary, format="COG", creationOptions=["COMPRESS=DEFLATE", "PREDICTOR=YES", "BLOCKSIZE=256"])
        if result is None:
            raise SnapshotError("Could not write the Cloud Optimized GeoTIFF.")
        bands, cols, rows = result.RasterCount, result.RasterXSize, result.RasterYSize
        x0, dx, _, y0, _, dy = result.GetGeoTransform()
        crs = QgsCoordinateReferenceSystem.fromWkt(result.GetProjection())
        result = None
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    extent = QgsRectangle(x0, y0 + dy * rows, x0 + dx * cols, y0)       # from GDAL: QGIS would leave a .aux.xml beside it
    return {"rows": None, "columns": [{"name": f"band {i}"} for i in range(1, bands + 1)], "crs": crs,
            "extent": extent, "media": "image/tiff; application=geotiff; profile=cloud-optimized",
            "size": [cols, rows]}


# -- describing it ------------------------------------------------------------------------------------------------------

def save_snapshot(layer, folder, title, description="", leaves=(), licence="", attribution="", derived_from=None,
                  extent_kind="layer", extent=None, area=None, today=None, describe_from=None, how=None, source_file=None,
                  history=None):
    """Write the copy and its description into a SemanticGIS folder. `extent` is in the layer's CRS (map view or the
    study area's box); `area` (a polygon layer) clips vectors. How the layer was made (the Processing runs behind it, read
    from QGIS's history; `history` when already read) goes into snapshot.json and workflow.html beside the data. A tool that saves a layer it has made (already clipped)
    passes the layer it was made from as `describe_from` (its metadata and history) and says `how` it was made. Returns (dataset name, snapshot folder, data file,
    the copy's metadata)."""
    if not S.is_semanticgis_folder(folder):
        raise SnapshotError("The folder is not a SemanticGIS folder (no catalog.json). Make it one in Settings › Sources.")
    why = can_save(layer)
    if why:
        raise SnapshotError(why)
    today = today or datetime.date.today()
    name = slug(title)
    dataset_dir = os.path.join(folder, "datasets", name)
    date = today.isoformat()
    stamp, n = date, 2
    while os.path.exists(os.path.join(dataset_dir, stamp)):            # a snapshot is never changed: a second one today
        stamp, n = f"{date}-{n}", n + 1
    snap_dir = os.path.join(dataset_dir, stamp)
    os.makedirs(snap_dir)
    vector = layer.type() == QgsMapLayer.LayerType.VectorLayer
    data = os.path.join(snap_dir, name + (".parquet" if vector else ".tif"))
    try:
        if vector:
            info = write_vector(layer, data, extent if extent_kind != "layer" else None, area if extent_kind == "area" else None)
        else:
            rect = layer.extent() if extent_kind == "layer" or extent is None else extent
            info = write_raster(layer, data, rect)
    except Exception:
        for leftover in os.listdir(snap_dir):
            os.remove(os.path.join(snap_dir, leftover))
        os.rmdir(snap_dir)
        raise

    from .provenance import merged, redact, step

    how = how or {"layer": "the whole layer", "view": "the features in the map view" if vector else "the map view",
           "area": "clipped to the study area" if vector else "the study area's bounding box"}[extent_kind]
    origin = describe_from or layer
    md = step(merged([origin]), TOOL, f"{how}, into {os.path.basename(folder.rstrip('/'))}/datasets/{name}/{stamp}", [origin], abstract=False)
    bbox = wgs84_bbox(info["extent"], info["crs"])
    asset = {"href": os.path.basename(data), "type": info["media"], "roles": ["data"], "title": title,
             "semanticgis:layers": [{"name": name, **({"table:row_count": info["rows"]} if info["rows"] is not None else {}),
                                     "table:columns": info["columns"]}]}
    if not vector:
        asset["proj:shape"] = list(reversed(info["size"]))
    derived = {"sgis_id": derived_from.id, "title": derived_from.title} if derived_from is not None else None
    snapshot = {
        "type": "Feature", "stac_version": "1.0.0", "id": f"{name}-{stamp}", "bbox": bbox,
        "geometry": None if not bbox else {"type": "Polygon", "coordinates": [[[bbox[0], bbox[1]], [bbox[2], bbox[1]], [bbox[2], bbox[3]],
                                                                               [bbox[0], bbox[3]], [bbox[0], bbox[1]]]]},
        "properties": {
            "title": title, "datetime": f"{date}T00:00:00Z", "description": description,
            "license": licence or "not-decided", "semanticgis:attribution": attribution,
            "proj:code": info["crs"].authid() or None, "semanticgis:extent": extent_kind,
            **({"semanticgis:source_file": source_file} if source_file else {}),
            "semanticgis:source_layer": redact(origin.name()),
            "semanticgis:history": [redact(h) for h in md.history()],
            **({"semanticgis:derived_from": derived} if derived else {}),
        },
        "assets": {"data": asset},
        "links": [{"rel": "collection", "href": "../collection.json", "type": "application/json"},
                  {"rel": "parent", "href": "../collection.json", "type": "application/json"}],
    }
    made = workflow_of(origin, history)
    if made:
        snapshot["properties"]["semanticgis:workflow"] = {"steps": made["steps"], "script": made["script"]}
        with open(os.path.join(snap_dir, "workflow.html"), "w", encoding="utf-8") as f:
            f.write(made["html"])
        snapshot["assets"]["workflow"] = {"href": "workflow.html", "type": "text/html", "roles": ["metadata"],
                                          "title": "How it was made (from QGIS's Processing history)"}
    S.write_json(os.path.join(snap_dir, "snapshot.json"), snapshot)

    collection_path = os.path.join(dataset_dir, "collection.json")
    if os.path.isfile(collection_path):
        with open(collection_path, encoding="utf-8") as f:
            collection = json.load(f)
    else:
        collection = {"type": "Collection", "stac_version": "1.0.0", "id": name, "links": [],
                      "extent": {"spatial": {"bbox": [bbox] if bbox else [[-180, -90, 180, 90]]}, "temporal": {"interval": [[None, None]]}}}
    collection.update({"title": title, "description": description or collection.get("description") or title,
                       "license": licence or "not-decided", "semanticgis:attribution": attribution,
                       "semanticgis:leaves": list(leaves)})
    if derived:
        collection["semanticgis:derived_from"] = derived
    item = {"rel": "item", "href": f"{stamp}/snapshot.json", "type": "application/geo+json", "title": stamp}
    collection["links"] = [l for l in collection.get("links", []) if l.get("href") != item["href"]] + [item]
    S.write_json(collection_path, collection)

    catalog_path = os.path.join(folder, "datasets", "catalog.json")
    with open(catalog_path, encoding="utf-8") as f:
        catalog = json.load(f)
    child = {"rel": "child", "href": f"{name}/collection.json", "type": "application/json", "title": title}
    if not any(l.get("href") == child["href"] for l in catalog.get("links", [])):
        catalog.setdefault("links", []).append(child)
        S.write_json(catalog_path, catalog)
    return name, snap_dir, data, md


def workflow_of(layer, history=None):
    """The Processing runs that made the layer, from QGIS's history: {steps, script, html}, or None when no tool made it
    (or the history cannot be read). Settings are shown as the report shows them: keys taken out, layers by name."""
    try:
        from . import workflow as W

        history = W.entries() if history is None else history
        node = W.trace(layer, history, QgsProject.instance())
        steps, origins = W.flatten(node)
        if not steps:
            return None
        names = W.Names(steps, origins, QgsProject.instance())
        listed = []
        for i, st in enumerate(steps, 1):
            listed.append({"step": i, "tool": st.title, "algorithm": st.algorithm, "when": st.when.isoformat(timespec="minutes"),
                           "settings": {k: names.label(v) for k, v in st.inputs.items() if v not in (None, "", []) and k not in st.results}})
        return {"steps": listed, "script": "\n".join(W.script(steps, names)),
                "html": W.to_html(W.report(layer, node, len(history), QgsProject.instance()))}
    except Exception:                 # the snapshot is saved without it; Document the workflow says more
        return None


class Original:
    """The catalogue dataset a layer was loaded from, when no catalogue is at hand (id and title are what is recorded)."""

    def __init__(self, id, title):
        self.id, self.title = id, title


def leaves_of(catalogue, dataset):
    """The leaves a catalogue dataset is listed under in the panel: its own, or through a Datafordeleren register
    (DHM WCS has no leaf itself; the register Danmarks Højdemodel realises Elevation). For a layer loaded from a branch
    without a leaf, e.g. In Denmark."""
    if dataset is None:
        return []
    own = list(getattr(dataset, "leaves", []) or [])
    if own or catalogue is None:
        return own
    return [leaf.id for leaf in catalogue.leaves.values()
            if dataset in leaf.datasets or any(dataset in r.get("datasets", []) for r in catalogue.registers_for(leaf.id))]


def layer_defaults(layer, catalogue=None):
    """What a snapshot of this layer is described with, from its metadata and the panel's properties: title,
    description, leaves, licence, attribution, derived_from (a catalogue dataset, or None)."""
    md = layer.metadata()
    # The panel sets the leaf and dataset as layer properties; the metadata's keywords ("SemanticGIS": dataset id, leaf
    # id) also survive tools that keep only the metadata and a GeoPackage opened again in another project.
    tagged = [str(k) for k in dict(md.keywords()).get("SemanticGIS", []) if k]
    dataset_id = layer.customProperty(PROPERTY_PREFIX + "dataset") or next((k for k in tagged if k.startswith("sgis-")), "")
    original = catalogue.datasets.get(dataset_id) if catalogue and dataset_id else None
    if original is not None and getattr(original, "source", None):        # a copy of a copy: the first original
        original = catalogue.datasets.get(getattr(original, "derived_from", None) or "")
    if original is None and dataset_id.startswith("sgis-"):
        original = Original(dataset_id, md.title() or layer.name())
    known = catalogue.leaves if catalogue else {}
    leaves = [l for l in [layer.customProperty(PROPERTY_PREFIX + "leaf") or ""] + tagged
              if l and not l.startswith("sgis-") and (not known or l in known)]
    leaves = list(dict.fromkeys(leaves)) or leaves_of(catalogue, original)
    return {"title": md.title() or layer.name(), "description": md.abstract(), "leaves": leaves,
            "licence": (list(md.licenses()) or [""])[0], "attribution": (list(md.rights()) or [""])[0], "derived_from": original}


def current_catalogue():
    """The panel's catalogue, if the plugin is running (for tools)."""
    try:
        from qgis.utils import plugins
        plugin = next((p for name, p in plugins.items() if name.lower().startswith("semanticgis")), None)
        return plugin.dock.catalogue if plugin is not None and plugin.dock is not None else None
    except Exception:
        return None


def refresh_panel():
    """Read the sources again in the panel (after a tool saved into a SemanticGIS folder)."""
    try:
        from qgis.utils import plugins
        plugin = next((p for name, p in plugins.items() if name.lower().startswith("semanticgis")), None)
        if plugin is not None and plugin.dock is not None:
            plugin.dock.reload()
    except Exception:
        pass


# -- the dialog ---------------------------------------------------------------------------------------------------------

class SnapshotDialog(QDialog):
    """Save a snapshot of one or more layers: where, what (whole / map view / study area), and one row per layer."""

    def __init__(self, iface, catalogue, layers):
        super().__init__(iface.mainWindow() if iface else None)
        from .rowtable import RowTable

        layers = layers if isinstance(layers, (list, tuple)) else [layers]
        self.iface, self.catalogue, self.layers = iface, catalogue, layers
        self.setWindowTitle(f"Save a snapshot of {layers[0].name()}" if len(layers) == 1 else f"Save snapshots of {len(layers)} layers")
        self.resize(1000 if len(layers) > 1 else 900, 420 + 26 * min(len(layers), 10))
        form = QFormLayout(self)

        self.folder = QComboBox()
        row = QHBoxLayout()
        row.addWidget(self.folder, 1)
        new = QPushButton("New SemanticGIS folder…")
        new.clicked.connect(self._new_folder)
        row.addWidget(new)
        form.addRow("Save in", row)
        self._fill_folders()

        vectors = all(l.type() == QgsMapLayer.LayerType.VectorLayer for l in layers)
        self.extent = QComboBox()
        self.extent.addItem("The whole layer" if len(layers) == 1 else "The whole layers", "layer")
        self.extent.addItem("The map view" + (" (features that touch it)" if vectors else ""), "view")
        chosen = {l.id() for l in layers}
        self.areas = [l for l in QgsProject.instance().mapLayers().values()
                      if isinstance(l, QgsVectorLayer) and l.geometryType() == Qgis.GeometryType.Polygon and l.id() not in chosen]
        for area in self.areas:
            self.extent.addItem(f"Study area: {area.name()}" + ("" if vectors else " (rasters: its box)"), ("area", area.id()))
        if any(l.providerType().lower() in ("wcs", "wfs") for l in layers):
            self.extent.setCurrentIndex(1)      # a national service: the whole layer is rarely what is meant
        form.addRow("What", self.extent)

        self.rows = []                   # titled as in the Layers panel (the metadata's title is the original dataset's)
        for layer in layers:
            d = layer_defaults(layer, catalogue)
            why = can_save(layer)
            original = d["derived_from"]
            self.rows.append({"layer": layer, "label": layer.name(), "title": layer.name(), "description": d["description"],
                              "leaves": d["leaves"], "licence": d["licence"], "attribution": d["attribution"],
                              "derived_from": original, "include": why is None,
                              "blocked": "map picture: not data" if why and "map picture" in why else why,
                              "tooltip": (f"A copy of {original.title} from the SemanticGIS catalogue: listed under it as your copy."
                                          if original else "Not loaded from the SemanticGIS catalogue: a dataset of your own.")})
        self.table = RowTable(self.rows, catalogue.leaves if catalogue else {}, "Layer")
        form.addRow(self.table)
        note = QLabel("Each ticked layer becomes a dataset in the folder (a newer copy of the same title: a new snapshot). "
                      "A layer from the SemanticGIS catalogue is listed under its dataset as <i>your copy</i>. "
                      "How a layer was made with Processing tools is saved with it (workflow.html).")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.save = buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.save.setEnabled(self.folder.count() > 0)

    @property
    def original(self):              # one layer: the dataset it is a copy of
        return self.rows[0]["derived_from"] if self.rows else None

    def _fill_folders(self, select=None):
        self.folder.clear()
        for source in S.save_targets():
            self.folder.addItem(f"{source.name} — {source.address}", source.address)
            if select and os.path.abspath(source.address) == os.path.abspath(select):
                self.folder.setCurrentIndex(self.folder.count() - 1)
        if hasattr(self, "save"):
            self.save.setEnabled(self.folder.count() > 0)

    def _new_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Folder for your snapshots (e.g. in your project folder)",
                                                  QgsProject.instance().homePath() or "")
        if not folder:
            return
        name, ok = QInputDialog.getText(self, "SemanticGIS folder", "Name of the folder (shown in the panel)",
                                        text=os.path.basename(folder.rstrip("/\\")) or "My data")
        if not ok:
            return
        add_folder(folder, name.strip() or "My data")
        self._fill_folders(select=folder)

    def extent_choice(self, layer, canvas_extent=None, canvas_crs=None):
        """(kind, rectangle in the layer's CRS or None, area layer or None) for one of the layers."""
        data = self.extent.currentData()
        if data == "layer":
            return "layer", None, None
        to_layer = lambda rect, crs: QgsCoordinateTransform(crs, layer.crs(), QgsProject.instance()).transformBoundingBox(rect)
        if data == "view":
            return "view", to_layer(canvas_extent, canvas_crs), None
        area = QgsProject.instance().mapLayer(data[1])
        return "area", to_layer(area.extent(), area.crs()), area


def add_folder(folder, name):
    """Make the folder a SemanticGIS folder and add it to Settings › Sources (once)."""
    sources = S.load_sources()
    known = next((s for s in sources if s.type == "local" and os.path.abspath(s.address) == os.path.abspath(folder)), None)
    catalog = S.init_folder(folder, name, S.new_id(name, {s.id for s in sources}) if known is None else known.id)
    if known is None:
        known = S.Source(id=S.new_id(catalog.get("semanticgis:source_id") or name, {s.id for s in sources}), type="local",
                         name=catalog.get("title") or name, address=folder)
        S.save_sources(sources + [known])
    return known


def save_rows(dialog, rows, canvas_extent=None, canvas_crs=None, today=None, progress=None):
    """Save the dialog's ticked rows. Returns (saved [(row, snapshot folder)], errors [(row, message)])."""
    history = None
    try:
        from . import workflow as W
        history = W.entries()                        # read once for all the layers
    except Exception:
        pass
    saved, errors = [], []
    for i, row in enumerate(r for r in rows if r["include"]):
        if progress and not progress(i, row):
            break
        layer = row["layer"]
        kind, rect, area = dialog.extent_choice(layer, canvas_extent, canvas_crs)
        try:
            _, snap, _, _ = save_snapshot(layer, dialog.folder.currentData(), row["title"] or layer.name(), row["description"],
                                          row["leaves"], row["licence"], row["attribution"], row["derived_from"], kind, rect, area,
                                          today=today, history=history)
            saved.append((row, snap))
        except Exception as error:      # GDAL, QGIS and file errors alike: say what went wrong, go on with the others
            errors.append((row, str(error)))
    return saved, errors


def open_dialog(iface, catalogue, layers, on_done=None):
    """Layers panel › SemanticGIS › Save a snapshot…, for the selected layers."""
    from qgis.PyQt.QtWidgets import QApplication, QProgressDialog

    layers = layers if isinstance(layers, (list, tuple)) else [layers]
    if len(layers) == 1 and can_save(layers[0]):
        iface.messageBar().pushMessage("SemanticGIS", can_save(layers[0]), Qgis.MessageLevel.Warning, 8)
        return None
    dialog = SnapshotDialog(iface, catalogue, layers)
    if not dialog.exec():
        return None
    rows = dialog.table.collect()
    todo = [r for r in rows if r["include"]]
    wait = QProgressDialog("Saving…", "Stop", 0, max(len(todo), 1), iface.mainWindow())
    wait.setWindowModality(Qt.WindowModality.WindowModal)
    wait.setMinimumDuration(500)

    def progress(i, row):
        wait.setValue(i)
        wait.setLabelText(f"Saving {row['layer'].name()} …")
        QApplication.processEvents()
        return not wait.wasCanceled()

    canvas = iface.mapCanvas()
    saved, errors = save_rows(dialog, rows, canvas.extent(), canvas.mapSettings().destinationCrs(), progress=progress)
    wait.setValue(max(len(todo), 1))
    if errors:
        QMessageBox.warning(iface.mainWindow(), "SemanticGIS", f"{len(saved)} snapshot(s) saved. Not saved:\n"
                            + "\n".join(f"• {r['layer'].name()}: {e}" for r, e in errors))
    elif saved:
        where = saved[0][1] if len(saved) == 1 else os.path.dirname(os.path.dirname(os.path.dirname(saved[0][1])))
        iface.messageBar().pushMessage("SemanticGIS", f"Saved {len(saved)} snapshot{'s' if len(saved) != 1 else ''} in {where}",
                                       Qgis.MessageLevel.Success, 8)
    if saved and on_done:
        on_done()
    return [snap for _, snap in saved]
