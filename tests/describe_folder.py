"""Offscreen: Describe this folder (describe.py). A project folder with a GeoPackage (one table carrying SemanticGIS metadata,
one without), a drawn GeoJSON, a CSV table and a GeoTIFF, plus folders that must be skipped; rows filled in from metadata,
missing fields marked; Describe writes snapshots; describe again ticks only changed files and reuses their datasets.
Source records are kept in memory: nothing is written to the QGIS settings.

  QT_QPA_PLATFORM=offscreen SEMANTICGIS_CATALOGUE=<folder or URL> python tests/describe_folder.py
"""
import json, os, sys, tempfile, time, datetime
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qgis.core import QgsApplication
QgsApplication.setPrefixPath(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), True)
app = QgsApplication([], True); app.initQgis()
from osgeo import gdal, ogr, osr
from qgis.core import QgsVectorLayer

from semanticgis import describe as D
from semanticgis import sources as S
from semanticgis.catalogue import load_catalogue
from semanticgis.settings import SourceDialog
from semanticgis.tools.post import persist

failures = 0


def expect(label, got, want):
    global failures
    good = got == want
    failures += not good
    print(f"{'ok  ' if good else 'FAIL'} {label}: {got!r}" + ("" if good else f" (expected {want!r})"))


RECORDS = []
S.load_sources = lambda: list(RECORDS)
S.save_sources = lambda sources: RECORDS.__setitem__(slice(None), list(sources))
catalogue, _ = load_catalogue(os.environ["SEMANTICGIS_CATALOGUE"])
leaf = catalogue.datasets["sgis-000972"].leaves[0]

folder = tempfile.mkdtemp(prefix="sgis-describe-")
srs = osr.SpatialReference(); srs.ImportFromEPSG(25832)


def points(path, driver, tables, n=3):
    ds = ogr.GetDriverByName(driver).CreateDataSource(path)
    for t in tables:
        layer = ds.CreateLayer(t, srs, ogr.wkbPoint)
        layer.CreateField(ogr.FieldDefn("n", ogr.OFTInteger))
        for i in range(n):
            f = ogr.Feature(layer.GetLayerDefn()); f.SetField("n", i)
            f.SetGeometry(ogr.CreateGeometryFromWkt(f"POINT ({710000 + i * 10} 6175000)")); layer.CreateFeature(f)
    ds = None


points(os.path.join(folder, "work.gpkg"), "GPKG", ["soil_clip", "my_points"])
gpkg_layer = QgsVectorLayer(os.path.join(folder, "work.gpkg") + "|layername=soil_clip", "soil_clip", "ogr")
md = gpkg_layer.metadata(); md.setTitle("Soil types, clipped"); md.setLicenses(["CC-BY-4.0"]); md.setRights(["GEUS"])
md.setKeywords({"SemanticGIS": ["sgis-000972", leaf]}); gpkg_layer.setMetadata(md)
expect("metadata stored in the GeoPackage", persist(gpkg_layer, md), True)
os.makedirs(os.path.join(folder, "drawn"))
points(os.path.join(folder, "drawn", "playgrounds.geojson"), "GeoJSON", ["playgrounds"])
with open(os.path.join(folder, "table.csv"), "w") as f:
    f.write("kommune,antal\n175,12\n101,40\n")
ds = gdal.GetDriverByName("GTiff").Create(os.path.join(folder, "dem.tif"), 20, 10, 1, gdal.GDT_Float32)
ds.SetGeoTransform([710000, 10, 0, 6175100, 0, -10]); ds.SetProjection(srs.ExportToWkt()); ds.GetRasterBand(1).Fill(7); ds = None
for skipped in ("datasets/old", ".git", "node_modules"):
    os.makedirs(os.path.join(folder, skipped), exist_ok=True)
    points(os.path.join(folder, skipped, "ignored.geojson"), "GeoJSON", ["x"])
with open(os.path.join(folder, "notes.json"), "w") as f:
    f.write('{"not": "geojson"}')

# -- finding and filling in -----------------------------------------------------------------------------------------------
found = sorted(f.label for f in D.find_files(folder))
expect("files found", found, ["dem.tif", "drawn/playgrounds.geojson", "table.csv", "work.gpkg › my_points", "work.gpkg › soil_clip"])
rows = {r["found"].label: r for r in D.rows_for(folder, catalogue)}
soil = rows["work.gpkg › soil_clip"]
expect("from metadata: title, licence, attribution", (soil["title"], soil["licence"], soil["attribution"]), ("Soil types, clipped", "CC-BY-4.0", "GEUS"))
expect("from metadata: leaf and original", (soil["leaves"], soil["derived_from"].id), ([leaf], "sgis-000972"))
expect("no metadata: title from the name", rows["drawn/playgrounds.geojson"]["title"], "Playgrounds")
expect("missing marked", D.missing(rows["drawn/playgrounds.geojson"]), ["leaf", "licence", "attribution"])
expect("all ticked the first time", all(r["include"] for r in rows.values()), True)

dialog = D.DescribeDialog(folder, catalogue)
labels = [dialog.table.item(r, 0).text() for r in range(dialog.table.rowCount())]
r_play = next(i for i, t in enumerate(labels) if t.startswith("drawn/playgrounds"))
expect("missing column", dialog.table.item(r_play, 5).text(), "leaf, licence, attribution")
r_soil = next(i for i, t in enumerate(labels) if t.startswith("work.gpkg › soil_clip"))
expect("complete row", dialog.table.item(r_soil, 5).text(), "✓")
playground_leaf = next(l for l in catalogue.leaves.values() if "playground" in l.id)
dialog.table.cellWidget(r_play, 2).setCurrentText(playground_leaf.title)
dialog.table.item(r_play, 3).setText("CC-BY-4.0")
dialog.table.item(r_play, 4).setText("Drawn by the student")
expect("filled in: complete", dialog.table.item(r_play, 5).text(), "✓")
r_csv = next(i for i, t in enumerate(labels) if t.startswith("table.csv"))
from qgis.PyQt.QtCore import Qt
dialog.table.item(r_csv, 0).setCheckState(Qt.CheckState.Unchecked)          # not this one
edited = dialog.collect()
expect("leaf from the title typed", next(r for r in edited if r["found"].label.startswith("drawn/"))["leaves"], [playground_leaf.id])

# -- describing ------------------------------------------------------------------------------------------------------------
day = datetime.date(2026, 12, 29)
saved, errors = D.describe(folder, "Rødovre project", edited, today=day)
expect("described", (len(saved), errors), (4, []))
expect("working files untouched", os.path.isfile(os.path.join(folder, "drawn", "playgrounds.geojson")), True)
source = S.Source("roedovre-project", "local", "Rødovre project", folder)
content = S.read_source(source)
expect("read back", S.summary(content), "Rødovre project, 4 datasets, 2 problems")
expect("the problems: what was left empty", content.problems, ["datasets/dem/collection.json: no attribution.", "datasets/my-points/collection.json: no attribution."])
snap = json.load(open(os.path.join(folder, "datasets", "soil-types-clipped", "2026-12-29", "snapshot.json")))
expect("records its file", snap["properties"]["semanticgis:source_file"]["path"], "work.gpkg|soil_clip")
expect("a copy of its original", snap["properties"]["semanticgis:derived_from"]["sgis_id"], "sgis-000972")
expect("history says how", any("described from work.gpkg › soil_clip with Describe this folder" in h for h in snap["properties"]["semanticgis:history"]), True)

# -- describing again --------------------------------------------------------------------------------------------------------
again = {r["found"].label: r for r in D.rows_for(folder, catalogue)}
expect("again: nothing changed, nothing ticked", sorted(l for l, r in again.items() if r["include"]), ["table.csv"])
expect("again: title from before", again["drawn/playgrounds.geojson"]["title"], "Playgrounds")
time.sleep(1.1)
points(os.path.join(folder, "drawn", "playgrounds.geojson"), "GeoJSON", ["playgrounds"], n=5)
again = {r["found"].label: r for r in D.rows_for(folder, catalogue)}
expect("again: the changed file ticked", sorted(l for l, r in again.items() if r["include"]), ["drawn/playgrounds.geojson", "table.csv"])
rows2 = [dict(r, include=(l == "drawn/playgrounds.geojson"), leaves=[playground_leaf.id], licence="CC-BY-4.0", attribution="Drawn by the student")
         for l, r in again.items()]
saved, errors = D.describe(folder, "Rødovre project", rows2, today=day)
expect("again: a new snapshot of the same dataset", sorted(os.listdir(os.path.join(folder, "datasets", "playgrounds"))),
       ["2026-12-29", "2026-12-29-2", "collection.json"])
expect("again: still 4 datasets", S.summary(S.read_source(source)), "Rødovre project, 4 datasets, 2 problems")

# -- from Add source › Local folder ------------------------------------------------------------------------------------------
plain = tempfile.mkdtemp(prefix="sgis-plain-")
points(os.path.join(plain, "a.gpkg"), "GPKG", ["a"])
sd = SourceDialog("local", set())
sd.address.setText(plain)
sd.check()
expect("Add source offers both", (sd.make.isHidden(), sd.describe.isHidden()), (False, False))
empty = tempfile.mkdtemp(prefix="sgis-empty-")
sd.address.setText(empty)
sd.check()
expect("empty folder: only Make", (sd.make.isHidden(), sd.describe.isHidden()), (False, True))

app.exitQgis()
print("ALL OK" if not failures else f"{failures} FAILED")
sys.exit(1 if failures else 0)
