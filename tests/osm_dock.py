"""OpenStreetMap in the panel: the leaf's filter tool sits under that leaf only, and opens with the filter and the map's view.

  SEMANTICGIS_CATALOGUE=<folder or URL> python tests/osm_dock.py
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.append(os.path.join(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), "../Resources/qgis/python/plugins"))
from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsProject, QgsRectangle
QgsApplication.setPrefixPath(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), True)
if os.environ.get("QGIS_PLUGINPATH"):
    QgsApplication.setPluginPath(os.environ["QGIS_PLUGINPATH"])
app = QgsApplication([], True); app.initQgis()
from qgis.PyQt.QtWidgets import QMainWindow
import processing
from semanticgis.catalogue import load_catalogue
from semanticgis.dock import ROLE, SemanticGisDock

failures = 0
def expect(label, got, want):
    global failures
    good = got == want; failures += not good
    print(f"{'ok  ' if good else 'FAIL'} {label}: {got!r}" + ("" if good else f" (expected {want!r})"))

class Bar:
    def __init__(self): self.messages = []
    def pushMessage(self, title, text, *a, **k): self.messages.append(text)
class Canvas:
    def extent(self): return QgsRectangle(690000, 6160000, 700000, 6170000)
class Iface:
    def __init__(self): self.w = QMainWindow(); self.bar = Bar()
    def messageBar(self): return self.bar
    def mainWindow(self): return self.w
    def mapCanvas(self): return Canvas()

def find(item, predicate):
    for i in range(item.rowCount()):
        child = item.child(i)
        if predicate(child): return child
        hit = find(child, predicate)
        if hit: return hit

def tools_under(leaf_id):
    leaf = find(root, lambda i: (i.data(ROLE) or ("",))[0] == "leaf" and i.data(ROLE)[1] == leaf_id)
    ds = find(leaf, lambda i: (i.data(ROLE) or ("",))[0] == "dataset" and i.data(ROLE)[1] == "openstreetmap") if leaf else None
    return [ds.child(i).text() for i in range(ds.rowCount()) if (ds.child(i).data(ROLE) or ("",))[0] == "tool"] if ds else None

iface = Iface()
dock = SemanticGisDock(iface)
dock.catalogue, _ = load_catalogue(os.environ["SEMANTICGIS_CATALOGUE"])
dock.rebuild()
root = dock.model.invisibleRootItem()
expect("Forests: OpenStreetMap with its filter tool", tools_under("forest-management"), ["⚙ Get OpenStreetMap features for Forests …"])
expect("Buildings: OpenStreetMap without the forest tool", tools_under("buildings") in (None, []), True)

QgsProject.instance().setCrs(QgsCoordinateReferenceSystem("EPSG:25832"))
opened = {}
processing.execAlgorithmDialog = lambda alg, params: opened.update(alg=alg, params=params)
from qgis.core import QgsApplication as A
from semanticgis.tools import SemanticGisProvider
provider = SemanticGisProvider(); A.processingRegistry().addProvider(provider)
dock.open_tool(next(t for t in dock.catalogue.datasets["openstreetmap"].tools if t["leaf"] == "forest-management"))
expect("opens the OSM tool", opened.get("alg"), "semanticgis:osmfilter")
expect("with the leaf's filter", opened.get("params", {}).get("TAGS"), "landuse=forest\nnatural=wood")
expect("and the map's view", opened.get("params", {}).get("EXTENT"), "690000.0,700000.0,6160000.0,6170000.0 [EPSG:25832]")
app.exitQgis()
sys.exit(1 if failures else 0)
