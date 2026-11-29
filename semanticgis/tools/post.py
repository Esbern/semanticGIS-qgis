"""What a SemanticGIS tool's output layer carries once it is loaded: its name, its metadata, SemanticGIS's custom
properties and, for rows with periods, the temporal controller's setting. A Processing sink keeps only fields and
features, so the tools hand the rest to this post-processor. When the output is a file (a GeoPackage), the metadata is
also stored in it, so it is there when the file is opened again (custom properties live only in the project)."""
from qgis.core import QgsProcessingLayerPostProcessorInterface, QgsProviderRegistry

from ..layers import PROPERTY_PREFIX


class LayerInfo(QgsProcessingLayerPostProcessorInterface):
    kept = []                     # Processing keeps no reference to a post-processor: the class does

    def __init__(self, name=None, metadata=None, properties=None, temporal=None):
        super().__init__()
        self.name, self.metadata, self.properties, self.temporal = name, metadata, properties or {}, temporal

    @classmethod
    def attach(cls, context, dest, **info):
        if not context.willLoadLayerOnCompletion(dest):
            return None
        post = cls(**info)
        cls.kept = cls.kept[-20:] + [post]
        details = context.layerToLoadOnCompletionDetails(dest)
        if post.name:
            details.name = post.name
        details.setPostProcessor(post)
        return post

    def postProcessLayer(self, layer, context, feedback):
        if self.name:
            layer.setName(self.name)
        if self.metadata is not None:
            layer.setMetadata(self.metadata)
            persist(layer, self.metadata, feedback)
        for key, value in self.properties.items():
            layer.setCustomProperty(PROPERTY_PREFIX + key, value)
        if self.temporal:
            from qgis.core import QgsVectorLayerTemporalProperties
            tp = layer.temporalProperties()
            tp.setMode(QgsVectorLayerTemporalProperties.TemporalMode.ModeFeatureDateTimeStartAndEndFromFields)
            tp.setStartField(self.temporal[0]); tp.setEndField(self.temporal[1]); tp.setIsActive(True)


def persist(layer, metadata, feedback=None):
    """Store the metadata in the layer's file when its format can hold it (GeoPackage); memory layers keep it in the project."""
    if layer.providerType() != "ogr" or not layer.source().split("|")[0].lower().endswith(".gpkg"):
        return False
    uri = layer.source()
    if "layername=" not in uri:            # the metadata is stored per layer: name it (a tool's file holds one)
        try:
            from osgeo import ogr
            ds = ogr.Open(uri.split("|")[0])
            uri = uri.split("|")[0] + "|layername=" + ds.GetLayer(0).GetName()
            ds = None
        except Exception:
            pass
    try:
        ok, error = QgsProviderRegistry.instance().saveLayerMetadata(layer.providerType(), uri, metadata)
    except Exception as e:                 # older QGIS: no native metadata in the file
        ok, error = False, str(e)
    if not ok and feedback is not None:
        feedback.pushWarning(f"The metadata could not be stored in the file ({error}); it is kept in the project.")
    return ok


def join_metadata(table, candidate, label, when, period_field=None):
    """The table's metadata (from the StatBank tool, or a minimal one), with a section on the join."""
    from qgis.core import QgsLayerMetadata
    source = candidate.source
    md = table.metadata().clone() if hasattr(table.metadata(), "clone") else QgsLayerMetadata(table.metadata())
    if not md.title():
        md.setTitle(table.name())
    level = getattr(candidate, "level_name", None)
    how = {"today": "the units valid today", "date": f"the units {label}", "rows": f"each row to the units valid at its period ({period_field})"}.get(when, label)
    lines = [f"Joined by SemanticGIS to {source.unit} units ({getattr(source, 'title', source.label)}): {how}; "
             f"column {candidate.field}" + (f", the {level} rows" if level else "") + f", matched {candidate.describe().split(': ')[-1]}."]
    if (getattr(source, "wfs", None) or {}).get("graphql") and when in ("date", "rows"):
        lines.append("The units' borders as they were come from DAGI's history on Datafordeleren (bitemporal, as known when joined).")
    md.setAbstract("\n\n".join(x for x in (md.abstract(), "\n".join(lines)) if x))
    geometry = f"Geometry: {getattr(source, 'title', source.label)}" + (" (Klimadatastyrelsen, DAGI)" if "DAGI" in str(getattr(source, "title", "")) else "")
    md.setRights(list(md.rights()) + [geometry])
    kw = dict(md.keywords())
    kw["SemanticGIS join"] = [x for x in (getattr(source, "join_key", None), source.unit, level) if x]
    md.setKeywords(kw)
    return md


def table_properties(table):
    """SemanticGIS's custom properties of a layer (statbank_…, area_…), to carry over to a layer made from it."""
    out = {}
    for key in table.customPropertyKeys():
        if key.startswith(PROPERTY_PREFIX):
            out[key[len(PROPERTY_PREFIX):]] = table.customProperty(key)
    return out
