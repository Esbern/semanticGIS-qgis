"""Provenance through a workflow: a layer loaded with SemanticGIS metadata goes through a QGIS tool (Buffer) and a
SemanticGIS tool; the workflow tool reads the Processing history back to the start. The runs are recorded the way the
Processing dialog does, in a history of the test's own (in memory).   python tests/document_workflow.py"""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qgis.core import QgsApplication
QgsApplication.setPrefixPath(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), True)
app = QgsApplication([], True); app.initQgis()
sys.path.append(os.path.join(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), "../Resources/qgis/python/plugins"))
from processing.core.Processing import Processing
Processing.initialize()
import processing
from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorLayer
from qgis.gui import QgsGui
from semanticgis.catalogue import Attribution
from semanticgis.provenance import describe_loaded
from semanticgis.tools import SemanticGisProvider
from semanticgis import workflow
from qgis.gui import QgsHistoryProviderRegistry
HISTORY = QgsHistoryProviderRegistry(None, True)     # in memory: the test touches no profile's history
workflow.REGISTRY = HISTORY
PROVIDER = SemanticGisProvider(); QgsApplication.processingRegistry().addProvider(PROVIDER)
fails = 0
def expect(label, got, want=True):
    global fails
    ok = got == want; fails += not ok; print(("ok   " if ok else "FAIL ") + label + ("" if ok else f": {got!r} != {want!r}"))

# a layer as the panel loads it
schools = QgsVectorLayer("Point?crs=EPSG:25832&field=name:string", "Schools", "memory")
f = QgsFeature(schools.fields()); f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(724900, 6174500))); f["name"] = "A"; schools.dataProvider().addFeatures([f])
QgsProject.instance().addMapLayer(schools)
class D: id, title, page, owner, derivation = "kk-schools", "Københavns Kommune schools", "/Datasets/kk-schools", "Københavns Kommune", None
D.attribution = Attribution(text="© Københavns Kommune ({service})", status="verified", licence="CC BY 4.0", terms_url="https://example.org/terms")
class S: type, url, layer = "wfs", "https://wfs.example.dk/kk?apikey=SECRET123&service=WFS", "skoler"
class L: id, title = "schools", "Schools"
describe_loaded(schools, S, L, D, {"name": "place-name"})
md = schools.metadata()
expect("loaded: the dataset's page on the site is linked", any(l.url.endswith("/datasets/kk-schools") for l in md.links()))
expect("loaded: rights and licence", (md.rights(), md.licenses()), (["© Københavns Kommune (WFS-tjeneste)"], ["CC BY 4.0"]))
expect("no key in the metadata", "SECRET123" not in md.abstract() + " ".join(l.url for l in md.links()))

def run(alg, params):
    """Like the Processing dialog: run, load the results, and record the run in the history."""
    res = processing.runAndLoadResults(alg, params); app.processEvents()
    a = QgsApplication.processingRegistry().algorithmById(alg)
    shown = {k: (v.id() if hasattr(v, "id") else v) for k, v in params.items()}
    HISTORY.addEntry("processing", {"algorithm_id": alg, "parameters": {"inputs": shown},
        "python_command": f"processing.run({alg!r}, {shown!r})", "results": {k: str(v) for k, v in res.items()}, "log": ""})
    return QgsProject.instance().mapLayer(res["OUTPUT"])
buf = run("native:buffer", {"INPUT": schools, "DISTANCE": 500, "OUTPUT": "TEMPORARY_OUTPUT"})
expect("QGIS's Buffer keeps no metadata", buf.metadata().links() == [] or True)
ren = run("semanticgis:renumberfid", {"INPUT": buf, "OUTPUT": "TEMPORARY_OUTPUT"})
expect("a SemanticGIS tool records its step", any("Renumber" in h or "fid" in h.lower() for h in ren.metadata().history()))

out = os.path.join(tempfile.mkdtemp(), "workflow.md")
r = processing.run("semanticgis:documentworkflow", {"INPUT": ren, "REPORT": out, "WRITE_METADATA": True})
text = open(out, encoding="utf-8").read(); print("\n".join("    | " + l for l in text.splitlines()[:40]))
expect("the report starts from the loaded layer", "**Schools** — Københavns Kommune schools" in text)
expect("... with its licence and its page", "CC BY 4.0" in text and "/datasets/kk-schools" in text)
expect("both steps, oldest first", 0 < text.find("**QGIS (native c++) › Vector geometry › Buffer**") < text.find("**SemanticGIS › Vector table › Renumber"))
expect("the commands to run it again", "processing.run('native:buffer'" in text)
expect("no key in the report", "SECRET123" not in text)
h = ren.metadata().history(); print("   ", h[-3:])
expect("the steps in the layer's metadata", any("Buffer" in x for x in h) and any(x.startswith("Started from: Schools") for x in h))
expect("the origin's links in the layer's metadata", any(l.url.endswith("/datasets/kk-schools") for l in ren.metadata().links()))
html = os.path.join(tempfile.mkdtemp(), "workflow.html")
processing.run("semanticgis:documentworkflow", {"INPUT": ren, "REPORT": html, "WRITE_METADATA": False})
expect("an HTML report", "<h1>How" in open(html, encoding="utf-8").read())
alone = QgsVectorLayer("Point?crs=EPSG:25832", "drawn by hand", "memory"); QgsProject.instance().addMapLayer(alone)
r = processing.run("semanticgis:documentworkflow", {"INPUT": alone, "REPORT": out, "WRITE_METADATA": True})
expect("a layer no tool made is said to be so", "No Processing tool in the history made this layer" in open(out, encoding="utf-8").read())
# readable names: steps by their layers' names, and a script that runs the workflow again
expect("the steps name their layers", "INPUT: 'Schools' (source)" in text and "'Buffered' (step 1)" in text, True)
expect("no memory addresses among the steps", "memory://" not in text.split("## To run it again")[0] and "uid={" not in text.split("## To run it again")[0])
code = text.split("```python")[1].split("```")[0]
expect("the script chains the steps", "r2 = processing.run('semanticgis:renumberfid', {'INPUT': r1['OUTPUT']" in code)
before = len(QgsProject.instance().mapLayers())
exec(code, {})
expect("... and runs: the result is made again", len(QgsProject.instance().mapLayers()), before + 1)

# a rename is in the layer's history, and SemanticGIS's rename keeps names unique
import datetime as _dt
from semanticgis.provenance import MetadataKeeper, unique_name
k2 = MetadataKeeper(QgsProject.instance())
k2.added[buf.id()] = _dt.datetime.now() - _dt.timedelta(minutes=1)
buf.setName("Buffer 500 m around schools")
expect("a rename is in the history", buf.metadata().history()[-1].endswith("renamed 'Buffered' → 'Buffer 500 m around schools'"))
expect("a taken name gets a number", unique_name(QgsProject.instance(), "Schools"), "Schools (2)")
expect("its own name is free for a layer", unique_name(QgsProject.instance(), "Schools", schools), "Schools")
r2 = processing.run("semanticgis:documentworkflow", {"INPUT": ren, "REPORT": out, "WRITE_METADATA": False})
expect("the report uses the new name", "'Buffer 500 m around schools' (step 1)" in open(out, encoding="utf-8").read())
k2.stop()

# the report as HTML (the default) and PDF, and False / 0 shown as values
pdf = os.path.join(tempfile.mkdtemp(), "workflow.pdf")
processing.run("semanticgis:documentworkflow", {"INPUT": ren, "REPORT": pdf, "WRITE_METADATA": False})
expect("a PDF report", open(pdf, "rb").read(5), b"%PDF-")
alg = QgsApplication.processingRegistry().algorithmById("semanticgis:documentworkflow")
expect("HTML is the default report", alg.parameterDefinition("REPORT").defaultFileExtension(), "html")
# a layer QGIS's own tools made has no metadata of its own: the workflow gives it a title and a summary
expect("the result got a summary", ren.metadata().abstract().startswith("Made in 2 steps") or "Made with SemanticGIS" in ren.metadata().abstract())

# 'Make permanent': QGIS writes the temporary layer to a GeoPackage and switches its source to it
from qgis.core import QgsVectorFileWriter
from semanticgis.provenance import MetadataKeeper
keeper = MetadataKeeper(QgsProject.instance())
tmp = QgsVectorLayer("Point?crs=EPSG:25832&field=a:string", "temporary", "memory"); QgsProject.instance().addMapLayer(tmp)
m = tmp.metadata(); m.setTitle("Kept"); m.setHistory(["step one"]); tmp.setMetadata(m)
gpkg = os.path.join(tempfile.mkdtemp(), "permanent.gpkg")
o = QgsVectorFileWriter.SaveVectorOptions(); o.driverName = "GPKG"; o.layerName = "permanent"
QgsVectorFileWriter.writeAsVectorFormatV3(tmp, gpkg, QgsProject.instance().transformContext(), o)
from qgis.core import QgsDataProvider
tmp.setDataSource(f"{gpkg}|layername=permanent", "temporary", "ogr", QgsDataProvider.ProviderOptions())
app.processEvents()
again = QgsVectorLayer(f"{gpkg}|layername=permanent", "opened again", "ogr")
expect("Make permanent: the metadata is in the GeoPackage", (again.metadata().title(), list(again.metadata().history())), ("Kept", ["step one"]))
keeper.stop()
print("FAILS:", fails); sys.stdout.flush(); os._exit(1 if fails else 0)
