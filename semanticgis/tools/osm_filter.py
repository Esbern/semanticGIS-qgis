"""OpenStreetMap features by tags, for an area: a leaf's OSM filter (forest = landuse=forest or natural=wood) fetched
from Overpass and read by GDAL. The panel opens this tool with the leaf's filter filled in; the filter can be changed
before it runs, and the layer's metadata records the filter, the area and when the data were as fetched."""
import os
import tempfile

from qgis.core import (
    QgsAbstractMetadataBase, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsFeatureSink, QgsFields,
    QgsLayerMetadata, QgsProcessing, QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterBoolean,
    QgsProcessingParameterCrs, QgsProcessingParameterEnum, QgsProcessingParameterExtent, QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFile, QgsProcessingParameterNumber, QgsProcessingParameterString, QgsField, QgsVectorLayer,
    QgsWkbTypes,
)

from .. import osm
from .compat import STRING, advanced
from .post import CarriesMetadata, LayerInfo

GEOMETRY_LABELS = ["Areas (polygons)", "Lines", "Points (an area as a point inside it)"]
# GDAL's OSM layers for each kind of geometry
GDAL_LAYERS = {"areas": ("multipolygons",), "lines": ("lines", "multilinestrings"), "points": ("points", "multipolygons")}
SINK_TYPES = {"areas": (QgsProcessing.TypeVectorPolygon, QgsWkbTypes.MultiPolygon),
              "lines": (QgsProcessing.TypeVectorLine, QgsWkbTypes.MultiLineString),
              "points": (QgsProcessing.TypeVectorPoint, QgsWkbTypes.Point)}


def tags_of(feature, field_names):
    """All tags of a feature GDAL read: its own columns and the rest in other_tags."""
    tags = osm.hstore(feature["other_tags"]) if "other_tags" in field_names else {}
    for name in field_names:
        if name in ("osm_id", "osm_way_id", "other_tags", "z_order"):
            continue
        v = feature[name]
        if v is not None and str(v) != "NULL" and not (hasattr(v, "isNull") and v.isNull()):
            tags[name] = str(v)
    return tags


def osm_id_of(feature, field_names, layer_name):
    if layer_name == "multipolygons":
        way = feature["osm_way_id"] if "osm_way_id" in field_names else None
        if way not in (None, "") and str(way) != "NULL":
            return f"way/{way}"
        return f"relation/{feature['osm_id']}"
    return f"{'node' if layer_name == 'points' else 'way' if layer_name == 'lines' else 'relation'}/{feature['osm_id']}"


class OsmFilter(CarriesMetadata, QgsProcessingAlgorithm):
    TAGS, GEOMETRY, EXTENT, LABEL, LEAF, CRS, MAX_KM2, ENDPOINT, FILE, ALL_TAGS, OUTPUT = (
        "TAGS", "GEOMETRY", "EXTENT", "LABEL", "LEAF", "CRS", "MAX_KM2", "ENDPOINT", "FILE", "ALL_TAGS", "OUTPUT")

    def name(self): return "osmfilter"
    def displayName(self): return "OpenStreetMap features by tags"
    def group(self): return "Data access"
    def groupId(self): return "dataaccess"
    def tags(self): return ["openstreetmap", "osm", "overpass", "tags", "filter", "forest", "download"]
    def createInstance(self): return OsmFilter()

    def shortHelpString(self):
        return ("OpenStreetMap is <b>one dataset of the whole world</b>. A forest, a kindergarten or a sidewalk in it is not a "
                "layer of its own but the features that carry certain <b>tags</b>. This tool fetches the features that match a "
                "tag filter inside an area, from the Overpass API, and keeps their tags as columns.<br><br>"
                "Opened from a leaf in the SemanticGIS panel, the filter is the one SemanticGIS describes for that leaf "
                "(e.g. Forests: <code>landuse=forest; natural=wood</code>). <b>The filter is a choice</b>: change it, and say "
                "why, if your question needs something else.<br><br>"
                "<b>Filter</b>: one line per alternative (or); on a line, conditions separated by commas must all hold (and). "
                "A line may start with a name, <code>Parks: leisure=park</code>: the part of the leaf it stands for, kept in a column <i>part</i>. "
                "<code>landuse=forest</code> a value; <code>natural=wood|scrub</code> one of these; <code>building=*</code> "
                "any value; <code>access!=private</code> not this value. Semicolons also separate lines.<br><br>"
                "<b>Area</b>: required, and at most the size under Advanced parameters, because the public Overpass servers are "
                "shared. Features that cross the edge come whole; clip them if you need to.<br><br>"
                "The layer's metadata records the filter, the area and the time the data were as fetched. "
                "Credit: © OpenStreetMap contributors (ODbL).")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterString(self.TAGS, "Tag filter", "landuse=forest; natural=wood", multiLine=True))
        self.addParameter(QgsProcessingParameterEnum(self.GEOMETRY, "Geometry", GEOMETRY_LABELS, False, 0))
        self.addParameter(QgsProcessingParameterExtent(self.EXTENT, "Area"))
        self.addParameter(QgsProcessingParameterString(self.LABEL, "Name of what the filter finds (for the layer name)", "", optional=True))
        self.addParameter(advanced(QgsProcessingParameterString(self.LEAF, "SemanticGIS leaf it realises (id)", "", optional=True)))
        self.addParameter(advanced(QgsProcessingParameterCrs(self.CRS, "Output CRS", "ProjectCrs")))
        self.addParameter(advanced(QgsProcessingParameterNumber(self.MAX_KM2, "Largest area (km²)", QgsProcessingParameterNumber.Type.Double, osm.MAX_KM2, False, 1)))
        self.addParameter(advanced(QgsProcessingParameterString(self.ENDPOINT, "Overpass server", osm.ENDPOINT)))
        self.addParameter(advanced(QgsProcessingParameterBoolean(self.ALL_TAGS, "Keep all tags (other_tags column)", True)))
        self.addParameter(advanced(QgsProcessingParameterFile(self.FILE, "Use an .osm file already downloaded instead", extension="osm", optional=True)))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "OpenStreetMap features", QgsProcessing.TypeVectorAnyGeometry))

    def _with_step(self, md, summary):
        from ..provenance import step
        return step(md, f"SemanticGIS › {self.group()} › {self.displayName()}", summary, abstract=False)

    def _filter(self, parameters, context):
        try:
            return osm.parse(self.parameterAsString(parameters, self.TAGS, context))
        except ValueError as e:
            raise QgsProcessingException(str(e))

    def checkParameterValues(self, parameters, context):
        try:
            osm.parse(self.parameterAsString(parameters, self.TAGS, context))
        except ValueError as e:
            return False, str(e)
        return super().checkParameterValues(parameters, context)

    def processAlgorithm(self, parameters, context, feedback):
        lines = self._filter(parameters, context)
        geometry = osm.GEOMETRIES[self.parameterAsEnum(parameters, self.GEOMETRY, context)]
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        r = self.parameterAsExtent(parameters, self.EXTENT, context, wgs84)
        if r.isNull() or r.isEmpty():
            raise QgsProcessingException("Give an area: OpenStreetMap is the whole world.")
        bbox = (r.xMinimum(), r.yMinimum(), r.xMaximum(), r.yMaximum())
        path = self.parameterAsFile(parameters, self.FILE, context)
        size, limit = osm.km2(bbox), self.parameterAsDouble(parameters, self.MAX_KM2, context)
        if not path and size > limit:
            raise QgsProcessingException(f"The area is {size:,.0f} km², more than {limit:,.0f} km². Zoom in or choose a smaller area; "
                                         "for a whole country use an extract (Geofabrik) or a SemanticGIS snapshot.")
        filter_text = osm.text_of(lines)
        if path:
            with open(path, "rb") as f:
                head = f.read(2000)
            stamp, source = osm.timestamp_of(head), path
            feedback.pushInfo(f"Reading {path}")
        else:
            endpoint = self.parameterAsString(parameters, self.ENDPOINT, context) or osm.ENDPOINT
            q = osm.query(lines, bbox, geometry)
            feedback.pushInfo(f"Overpass query ({size:,.0f} km²):\n{q}")
            data = osm.fetch(q, endpoint, progress=lambda got: feedback.setProgressText(f"{got / 1e6:.1f} MB received"),
                             stopped=feedback.isCanceled)
            stamp, source = osm.timestamp_of(data), endpoint
            path = os.path.join(tempfile.mkdtemp(prefix="semanticgis-osm-"), "overpass.osm")
            with open(path, "wb") as f:
                f.write(data)
            feedback.pushInfo(f"{len(data) / 1e6:.1f} MB; data as of {stamp or 'unknown'}")
        feedback.setProgress(50)

        crs = self.parameterAsCrs(parameters, self.CRS, context)
        if not crs.isValid():
            crs = wgs84
        keys, keep_all = osm.keys_of(lines), self.parameterAsBoolean(parameters, self.ALL_TAGS, context)
        fields = QgsFields()
        parts = osm.has_parts(lines)
        for name in ["osm_id"] + (["part"] if parts else []) + ["name"] + [k for k in keys if k != "name"] + (["other_tags"] if keep_all else []):
            fields.append(QgsField(name, STRING))
        kind, wkb = SINK_TYPES[geometry]
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, fields, wkb, crs)
        transform = QgsCoordinateTransform(wgs84, crs, context.transformContext())
        seen, kept = set(), 0
        for layer_name in GDAL_LAYERS[geometry]:
            layer = QgsVectorLayer(f"{path}|layername={layer_name}", layer_name, "ogr")
            if not layer.isValid():
                continue
            names = layer.fields().names()
            for f in layer.getFeatures():
                if feedback.isCanceled():
                    break
                tags = tags_of(f, names)
                if not osm.matches(tags, lines):       # the parts features are made of come too: keep only the matches
                    continue
                oid = osm_id_of(f, names, layer_name)
                if oid in seen or not f.hasGeometry():
                    continue
                seen.add(oid)
                g = f.geometry()
                g.transform(transform)
                if geometry != "points":
                    g.convertToMultiType()
                elif layer_name == "multipolygons":
                    g = g.pointOnSurface()
                out = QgsFeature(fields)
                out.setGeometry(g)
                rest = {k: v for k, v in tags.items() if k not in keys and k != "name"}
                out.setAttributes([oid] + ([osm.part_of(tags, lines)] if parts else []) + [tags.get("name")] + [tags.get(k) for k in keys if k != "name"]
                                  + ([",".join(f'"{k}"=>"{v}"' for k, v in sorted(rest.items()))] if keep_all else []))
                sink.addFeature(out, QgsFeatureSink.FastInsert)
                kept += 1
        feedback.setProgress(100)
        if kept == 0:
            feedback.pushWarning("No features match the filter in this area.")
        feedback.pushInfo(f"{kept} features match {filter_text}.")

        label = self.parameterAsString(parameters, self.LABEL, context).strip()
        leaf = self.parameterAsString(parameters, self.LEAF, context).strip()
        name = f"OpenStreetMap — {label or filter_text}"
        md = QgsLayerMetadata()
        md.setIdentifier("osm:" + filter_text)
        md.setTitle(name)
        md.setAbstract("\n\n".join(x for x in (
            f"OpenStreetMap features that match the tag filter {filter_text} ({GEOMETRY_LABELS[osm.GEOMETRIES.index(geometry)].lower()}).",
            f"Area (west, south, east, north, WGS84): {', '.join(f'{v:.5f}' for v in bbox)}.",
            f"Data as of {stamp}." if stamp else None,
            f"Fetched from {source}." if source else None,
            "OpenStreetMap is one dataset of the world, mapped by volunteers: what a tag means, and how completely it is mapped, "
            "varies from place to place.") if x))
        md.setType("dataset")
        md.setKeywords({"OpenStreetMap": keys})
        md.setRights([osm.ATTRIBUTION])
        md.setLicenses([osm.LICENCE])
        md.addLink(QgsAbstractMetadataBase.Link("OpenStreetMap copyright", "WWW:LINK", "https://www.openstreetmap.org/copyright"))
        for k in keys:
            md.addLink(QgsAbstractMetadataBase.Link(f"Tag {k} on the OSM wiki", "WWW:LINK", f"https://wiki.openstreetmap.org/wiki/Key:{k}"))
        LayerInfo.attach(context, dest, name=name, metadata=self._with_step(md, f"OpenStreetMap features where {filter_text}"),
                         properties={"attribution": osm.ATTRIBUTION, "osm_filter": filter_text, "osm_timestamp": stamp or "",
                                     "osm_bbox": ",".join(f"{v:.6f}" for v in bbox), "dataset": "openstreetmap",
                                     **({"leaf": leaf, "leaf_title": label} if leaf else {})})
        return {self.OUTPUT: dest}
