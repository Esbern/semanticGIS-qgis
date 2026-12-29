"""Offscreen: Clip project layers to one GeoPackage, with 'Also save each layer as a snapshot in a SemanticGIS folder':
every clipped layer (and raster) becomes a snapshot described from the layer it was clipped from. Source records are kept
in memory: nothing is written to the QGIS settings.

  QT_QPA_PLATFORM=offscreen SEMANTICGIS_CATALOGUE=<folder or URL> python tests/clip_snapshots.py
"""
import json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qgis.core import QgsApplication
QgsApplication.setPrefixPath(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), True)
app = QgsApplication([], True); app.initQgis()
sys.path.append(os.path.join(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), "../Resources/qgis/python/plugins"))
from processing.core.Processing import Processing
Processing.initialize()
import processing
from osgeo import gdal, osr
from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsRasterLayer, QgsRectangle, QgsVectorLayer

from semanticgis import sources as S
from semanticgis.layers import PROPERTY_PREFIX

failures = 0


def expect(label, got, want):
    global failures
    good = got == want
    failures += not good
    print(f"{'ok  ' if good else 'FAIL'} {label}: {got!r}" + ("" if good else f" (expected {want!r})"))


RECORDS = []
S.load_sources = lambda: list(RECORDS)
S.save_sources = lambda sources: RECORDS.__setitem__(slice(None), list(sources))
top = tempfile.mkdtemp(prefix="sgis-clip-")
folder = os.path.join(top, "data")
os.makedirs(folder)
S.init_folder(folder, "Rødovre project")
RECORDS.append(S.Source("roedovre-project", "local", "Rødovre project", folder))

from semanticgis.tools import SemanticGisProvider
PROVIDER = SemanticGisProvider()            # keep a reference: the tools live only as long as it does
QgsApplication.processingRegistry().addProvider(PROVIDER)

points = QgsVectorLayer("Point?crs=EPSG:25832&field=n:integer", "Kindergartens", "memory")
fs = []
for i in range(10):
    f = QgsFeature(points.fields()); f.setAttributes([i]); f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(710000 + 100 * i, 6175000))); fs.append(f)
points.dataProvider().addFeatures(fs)
points.setCustomProperty(PROPERTY_PREFIX + "dataset", "sgis-000972")
points.setCustomProperty(PROPERTY_PREFIX + "leaf", "surface-deposit")
md = points.metadata(); md.setTitle("Danmarks Digitale Jordartskort"); md.setLicenses(["CC-BY-4.0"]); md.setRights(["GEUS"]); points.setMetadata(md)
area = QgsVectorLayer("Polygon?crs=EPSG:25832", "Study area", "memory")
f = QgsFeature(); f.setGeometry(QgsGeometry.fromRect(QgsRectangle(709950, 6174900, 710450, 6175100))); area.dataProvider().addFeatures([f])
tif = os.path.join(top, "dem.tif")
ds = gdal.GetDriverByName("GTiff").Create(tif, 200, 100, 1, gdal.GDT_Float32)
ds.SetGeoTransform([709000, 10, 0, 6175500, 0, -10]); srs = osr.SpatialReference(); srs.ImportFromEPSG(25832); ds.SetProjection(srs.ExportToWkt())
ds.GetRasterBand(1).Fill(42.0); ds = None
dem = QgsRasterLayer(tif, "Terrain")
QgsProject.instance().addMapLayers([points, area, dem])

alg = QgsApplication.processingRegistry().algorithmById("semanticgis:cliptogeopackage")
param = alg.parameterDefinition("FOLDER")
expect("folder choices", param.options(), ["No, only the GeoPackage", f"Rødovre project ({folder})"])

gpkg = os.path.join(top, "clipped.gpkg")
processing.run("semanticgis:cliptogeopackage", {"AREA": area, "ONLY_VISIBLE": False, "INCLUDE_RASTERS": True, "LOAD_RESULT": False,
                                                "OUTPUT": gpkg, "FOLDER": 1})
expect("GeoPackage still written", os.path.isfile(gpkg), True)
catalog = json.load(open(os.path.join(folder, "datasets", "catalog.json")))
expect("one dataset per layer", sorted(l["href"].split("/")[0] for l in catalog["links"]), ["kindergartens", "study-area", "terrain"])
snaps = {d: json.load(open(os.path.join(folder, "datasets", d, sorted(x for x in os.listdir(os.path.join(folder, "datasets", d)) if x[0].isdigit())[0], "snapshot.json")))
         for d in ("kindergartens", "study-area", "terrain")}
k = snaps["kindergartens"]
expect("rows: the clipped ones", k["assets"]["data"]["semanticgis:layers"][0]["table:row_count"], 5)
expect("derived from the catalogue dataset", k["properties"]["semanticgis:derived_from"]["sgis_id"], "sgis-000972")
expect("described from the input", (k["properties"]["license"], k["properties"]["semanticgis:attribution"]), ("CC-BY-4.0", "GEUS"))
expect("history says how", any("clipped to the study area Study area with Clip project layers" in h for h in k["properties"]["semanticgis:history"]), True)
expect("source layer is the input", k["properties"]["semanticgis:source_layer"], "Kindergartens")
collection = json.load(open(os.path.join(folder, "datasets", "kindergartens", "collection.json")))
expect("leaf from the panel", collection["semanticgis:leaves"], ["surface-deposit"])
expect("raster as COG", snaps["terrain"]["assets"]["data"]["type"], "image/tiff; application=geotiff; profile=cloud-optimized")
content = S.read_source(RECORDS[0])
expect("folder reads back", S.summary(content), "Rødovre project, 3 datasets, 2 problems")
expect("the problems: no attribution for own layers", sorted(p.split(":")[0] for p in content.problems),
       ["datasets/study-area/collection.json", "datasets/terrain/collection.json"])

processing.run("semanticgis:cliptogeopackage", {"AREA": area, "ONLY_VISIBLE": False, "LOAD_RESULT": False, "OUTPUT": os.path.join(top, "b.gpkg"), "FOLDER": 0})
expect("'No' saves no snapshots", len(json.load(open(os.path.join(folder, "datasets", "catalog.json")))["links"]), 3)

processing.run("semanticgis:cliptogeopackage", {"AREA": area, "ONLY_VISIBLE": False, "LOAD_RESULT": True, "OUTPUT": os.path.join(top, "c.gpkg"), "FOLDER": 0})
clipped = next(l for l in QgsProject.instance().mapLayers().values() if l.source().startswith(os.path.join(top, "c.gpkg")) and l.name() == "Kindergartens")
expect("clipped layer keeps its leaf", clipped.customProperty(PROPERTY_PREFIX + "leaf"), "surface-deposit")
expect("clipped layer keeps its dataset", clipped.customProperty(PROPERTY_PREFIX + "dataset"), "sgis-000972")

app.exitQgis()
print("ALL OK" if not failures else f"{failures} FAILED")
sys.exit(1 if failures else 0)
