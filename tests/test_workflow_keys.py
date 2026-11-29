"""How layers are named in the Processing history, without QGIS: the same service layer written two ways matches.
  python3 tests/test_workflow_keys.py"""
import os, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "semanticgis"))
sys.modules.setdefault("qgis", types.ModuleType("qgis")); core = types.ModuleType("qgis.core")
core.QgsAbstractMetadataBase = core.QgsLayerMetadata = object; sys.modules["qgis.core"] = core
sys.modules["semanticgis"] = types.ModuleType("semanticgis"); sys.modules["semanticgis"].__path__ = [os.path.join(os.path.dirname(__file__), "..", "semanticgis")]
layers = types.ModuleType("semanticgis.layers"); layers.PROPERTY_PREFIX = "semanticgis/"; sys.modules["semanticgis.layers"] = layers
from semanticgis import workflow as W
recorded = "WFS://url='https://wfs.datafordeler.dk/GEODKV/GEODKV_WFS/1.0.0/WFS' typename='geodkv_v001:bykerne_current' version='auto'"
layer_source = "pagingEnabled='true' restrictToRequestBBOX='1' typename='geodkv_v001:bykerne_current' url='https://wfs.datafordeler.dk/GEODKV/GEODKV_WFS/1.0.0/WFS?apikey=SECRET' version='auto'"
assert W.keys_of(recorded) & W.keys_of(layer_source), "the two spellings of one WFS layer match"
assert W.keys_of("memory://Point?crs=EPSG:25832&uid={AbC-1}") & W.keys_of("Point?crs=EPSG:25832&uid={abc-1}"), "a memory layer by its uid"
assert W.Origin(recorded).name == "geodkv_v001:bykerne_current (WFS)"
assert W._short(False) == "False" and W._short(0) == "0"
print("ok  workflow keys")
