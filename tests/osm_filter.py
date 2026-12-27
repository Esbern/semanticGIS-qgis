"""OpenStreetMap by tags: the filter, the Overpass query, and the tool on a small .osm file (no network unless OSM_NET=1).
  QT_QPA_PLATFORM=offscreen python tests/osm_filter.py"""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qgis.core import *
QgsApplication.setPrefixPath(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), True)
if os.environ.get("QGIS_PLUGINPATH"): QgsApplication.setPluginPath(os.environ["QGIS_PLUGINPATH"])
app = QgsApplication([], True); app.initQgis()
from semanticgis import osm
from semanticgis.tools import osm_filter
fails = 0
def expect(label, got, want=True):
    global fails
    ok = got == want; fails += not ok; print(("ok   " if ok else "FAIL ") + label + ("" if ok else f": {got!r} != {want!r}"))

F = osm.parse("landuse=forest; natural=wood")
expect("two alternatives", osm.text_of(F), "landuse=forest; natural=wood")
expect("matches either", (osm.matches({"landuse": "forest"}, F), osm.matches({"natural": "wood"}, F), osm.matches({"natural": "water"}, F)), (True, True, False))
G = osm.parse("highway=footway, footway=sidewalk\nbuilding=*\naccess!=private, amenity=kindergarten|childcare")
expect("and on a line", (osm.matches({"highway": "footway"}, G), osm.matches({"highway": "footway", "footway": "sidewalk"}, G)), (False, True))
expect("any value", osm.matches({"building": "yes"}, G))
expect("not and one of", (osm.matches({"amenity": "childcare"}, G), osm.matches({"amenity": "childcare", "access": "private"}, G)), (True, False))
expect("keys", osm.keys_of(G), ["highway", "footway", "building", "access", "amenity"])
def refused(text):
    try: osm.parse(text); return False
    except ValueError: return True
expect("bad filters refused", (refused(""), refused("forest"), refused("access!=private"), refused("a b=c")), (True, True, True, True))
A = osm.parse("Parks: leisure=park\nPlaygrounds: leisure=playground; Cemeteries: landuse=cemetery\nhighway=*, sidewalk:both=yes")
expect("named lines", [l.label for l in A], ["Parks", "Playgrounds", "Cemeteries", None])
expect("a key with a colon is not a name", osm.text_of(A[3:]), "highway=*, sidewalk:both=yes")
expect("part of", (osm.part_of({"leisure": "playground"}, A), osm.part_of({"natural": "wood"}, A), osm.has_parts(F)), ("Playgrounds", None, False))
expect("names kept in the text", osm.text_of(A[:2]), "Parks: leisure=park; Playgrounds: leisure=playground")
q = osm.query(F, (12.0, 55.6, 12.1, 55.65))
expect("query: ways and multipolygons, recursed, one output", ('way["landuse"="forest"](55.6000000,12.0000000,55.6500000,12.1000000);' in q,
       'relation["natural"="wood"]["type"~"^(multipolygon|boundary)$"]' in q, "(._;>;);\nout body qt;" in q), (True, True, True))
expect("one of becomes a regex", osm.Condition("amenity", "=", ("kindergarten", "childcare")).overpass(), '["amenity"~"^(kindergarten|childcare)$"]')
expect("points query", "node[" in osm.query(G, (12, 55, 12.1, 55.1), "points"))
expect("area", round(osm.km2((12.0, 55.6, 12.1, 55.7))), 69)
expect("hstore", osm.hstore('"leaf_type"=>"broadleaved","name:en"=>"A \\"wood\\""'), {"leaf_type": "broadleaved", "name:en": 'A "wood"'})
expect("remark", osm.remark_of(b'<osm><remark> runtime error: Query timed out </remark></osm>'), "runtime error: Query timed out")

# a small OSM file: a forest way, a wood relation (two untagged outer ways), a lake, a tagged forest node (not an area)
N = [(1, 12.00, 55.60), (2, 12.01, 55.60), (3, 12.01, 55.61), (4, 12.00, 55.61), (5, 12.02, 55.60), (6, 12.03, 55.60), (7, 12.03, 55.61), (8, 12.02, 55.61),
     (9, 12.04, 55.60), (10, 12.05, 55.60), (11, 12.05, 55.61)]
xml = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6" generator="test">', '<meta osm_base="2026-12-27T10:00:00Z"/>']
xml += [f'<node id="{i}" lat="{y}" lon="{x}"/>' for i, x, y in N]
xml.append('<node id="12" lat="55.605" lon="12.005"><tag k="landuse" v="forest"/></node>')
xml.append('<way id="100"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="1"/><tag k="landuse" v="forest"/><tag k="name" v="Testskov"/><tag k="leaf_type" v="broadleaved"/></way>')
xml.append('<way id="101"><nd ref="5"/><nd ref="6"/><nd ref="7"/></way><way id="102"><nd ref="7"/><nd ref="8"/><nd ref="5"/></way>')
xml.append('<way id="103"><nd ref="9"/><nd ref="10"/><nd ref="11"/><nd ref="9"/><tag k="natural" v="water"/></way>')
xml.append('<relation id="200"><member type="way" ref="101" role="outer"/><member type="way" ref="102" role="outer"/><tag k="type" v="multipolygon"/><tag k="natural" v="wood"/></relation>')
xml.append('</osm>')
d = tempfile.mkdtemp(); p = os.path.join(d, "t.osm"); open(p, "w").write("\n".join(xml)); out = os.path.join(d, "o.gpkg")
alg = osm_filter.OsmFilter(); alg.initAlgorithm(); ctx, fb = QgsProcessingContext(), QgsProcessingFeedback()
QgsProject.instance().setCrs(QgsCoordinateReferenceSystem("EPSG:25832")); ctx.setProject(QgsProject.instance())
P = {"TAGS": "landuse=forest\nnatural=wood", "GEOMETRY": 0, "EXTENT": "11.99,12.06,55.59,55.62 [EPSG:4326]", "FILE": p, "LABEL": "Forests", "LEAF": "forest-management", "OUTPUT": out}
res, ok = alg.run(P, ctx, fb); expect("the tool runs", ok)
l = QgsVectorLayer(out, "l", "ogr"); fs = sorted(l.getFeatures(), key=lambda f: f["osm_id"])
expect("forest way and wood relation, not the lake or the node", [(f["osm_id"], f["landuse"], f["natural"]) for f in fs], [("relation/200", None, "wood"), ("way/100", "forest", None)])
expect("name and other tags", (fs[1]["name"], fs[1]["other_tags"]), ("Testskov", '"leaf_type"=>"broadleaved"'))
expect("in the project CRS", l.crs().authid(), "EPSG:25832")
expect("polygons", QgsWkbTypes.geometryType(l.wkbType()), Qgis.GeometryType.Polygon)
res, ok = alg.run({**P, "TAGS": "Forest: landuse=forest\nWood: natural=wood", "OUTPUT": out[:-5] + "_parts.gpkg"}, ctx, fb)
pl = QgsVectorLayer(out[:-5] + "_parts.gpkg", "p", "ogr")
expect("a part column for named lines", sorted((f["osm_id"], f["part"]) for f in pl.getFeatures()), [("relation/200", "Wood"), ("way/100", "Forest")])
expect("empty filter refused", alg.checkParameterValues({**P, "TAGS": "forest"}, ctx)[0], False)
too_big = alg.run({**P, "FILE": None, "EXTENT": "8,13,54.5,57.8 [EPSG:4326]", "OUTPUT": "memory:"}, ctx, QgsProcessingFeedback())[1]
expect("Denmark is too big for Overpass", too_big, False)
if os.environ.get("OSM_NET"):        # Ledreborg, from Overpass
    import time; t0 = time.time(); fb = QgsProcessingFeedback()
    res, ok = alg.run({**P, "FILE": None, "EXTENT": "11.93,12.00,55.59,55.63 [EPSG:4326]", "OUTPUT": os.path.join(d, "n.gpkg")}, ctx, fb)
    n = QgsVectorLayer(os.path.join(d, "n.gpkg"), "n", "ogr")
    print(fb.textLog()[-400:]); expect("Ledreborg from Overpass", ok and n.featureCount() > 5); print(n.featureCount(), "features", round(time.time() - t0), "s")
print("failures:", fails); app.exitQgis(); sys.exit(bool(fails))
