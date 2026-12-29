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


class CarriesMetadata:
    """For a tool's class, before QgsProcessingAlgorithm: each output loaded into the project gets the inputs' metadata
    (titles, rights, licences, links to the SemanticGIS site) and a step in its history; a GeoPackage output keeps it.
    A tool that sets its own post-processor (join, StatBank) is left alone; one that adds its layers itself calls
    carry_to(layers, context, feedback)."""

    LAYER_TYPES = ("source", "vector", "raster", "layer", "multilayer", "mesh", "pointcloud")

    def prepareAlgorithm(self, parameters, context, feedback):
        from qgis.core import QgsProcessingUtils
        self._carry_inputs, self._carry_summary = [], []
        for p in self.parameterDefinitions():
            if p.isDestination() or parameters.get(p.name()) in (None, ""):
                continue
            value = parameters[p.name()]
            if p.type() in self.LAYER_TYPES:
                layers = []
                try:
                    if p.type() == "multilayer":
                        layers = self.parameterAsLayerList(parameters, p.name(), context)
                    else:
                        v = value.source.staticValue() if hasattr(value, "source") else value
                        l = QgsProcessingUtils.mapLayerFromString(str(v), context) if not hasattr(v, "metadata") else v
                        layers = [l] if l is not None else []
                except Exception:
                    layers = []
                self._carry_inputs += [l for l in layers if l is not None]
                self._carry_summary.append(f"{p.description()}: {', '.join(l.name() for l in layers if l is not None) or redact_value(value)}")
            elif p.type() not in ("field",) or value:
                self._carry_summary.append(f"{p.description()}: {redact_value(value)}")
        return super().prepareAlgorithm(parameters, context, feedback) if hasattr(super(), "prepareAlgorithm") else True

    def postProcessAlgorithm(self, context, feedback):
        layers = []
        for layer_id in list(context.layersToLoadOnCompletion()):
            details = context.layerToLoadOnCompletionDetails(layer_id)     # the context's own, not the map's copy
            if details.postProcessor() is not None:
                continue
            post = LayerInfo(metadata=self.carried_metadata(), properties=self.carried_properties())
            LayerInfo.kept = LayerInfo.kept[-20:] + [post]
            details.setPostProcessor(post)
            layers.append(layer_id)
        return {}

    def carried_metadata(self, inputs=None):
        from ..provenance import merged, step
        inputs = getattr(self, "_carry_inputs", []) if inputs is None else inputs
        md = merged(inputs)
        if not md.title() and not inputs:
            md.setTitle(self.displayName())
        return step(md, f"SemanticGIS › {self.group()} › {self.displayName()}", "; ".join(getattr(self, "_carry_summary", [])[:8]), inputs)

    def carried_properties(self):
        from ..provenance import properties
        out = {}
        for l in getattr(self, "_carry_inputs", [])[:1]:
            out.update({k: v for k, v in properties(l).items() if k in ("leaf", "leaf_title", "dataset", "dataset_page", "attribution", "statbank_table")})
        return out

    def carry_to(self, layers, context=None, feedback=None, inputs=None):
        """Give layers this tool added itself the carried metadata, stored in their GeoPackage."""
        from ..provenance import properties

        keep = ("leaf", "leaf_title", "dataset", "dataset_page", "attribution", "statbank_table")
        for layer in layers:
            md = self.carried_metadata(inputs)
            layer.setMetadata(md)
            persist(layer, md, feedback)
            for source in (inputs or [])[:1]:          # its leaf and dataset, as the panel set them on the input
                for key, value in properties(source).items():
                    if key in keep:
                        layer.setCustomProperty(PROPERTY_PREFIX + key, value)


def redact_value(value):
    from ..provenance import redact
    text = str(value)
    return redact(text if len(text) < 120 else text[:117] + "…")
