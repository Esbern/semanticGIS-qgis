"""Import a table from Danmarks Statistik's StatBank: the same as the panel's dialog, as a Processing tool (models, batch)."""
from qgis.core import (
    QgsFeature, QgsFeatureSink, QgsField, QgsFields, QgsProcessing, QgsProcessingAlgorithm, QgsProcessingException,
    QgsProcessingLayerPostProcessorInterface,
    QgsProcessingParameterBoolean, QgsProcessingParameterFeatureSink, QgsProcessingParameterString, QgsWkbTypes,
)

from .. import statbank
from .compat import DOUBLE, STRING


def join_levels():
    """{level: codes} of the catalogue's join keys (the panel's, else the cached copy): which codes are municipalities,
    regions, parishes, postcodes."""
    try:
        from ..joinrun import get_catalogue
        return statbank.join_levels(getattr(get_catalogue(), "join_keys", None))
    except Exception:
        return {}


class TableMetadata(QgsProcessingLayerPostProcessorInterface):
    """The table's description from the API in the layer's metadata, and what its area column holds as custom properties
    (semanticgis/area_field, area_level_field, area_levels): the join tool reads them before it guesses."""
    instance = None

    def __init__(self, info, tid, selection, described):
        super().__init__()
        self.info, self.tid, self.selection, self.described = info, tid, selection, described

    def postProcessLayer(self, layer, context, feedback):
        import json
        from qgis.core import QgsAbstractMetadataBase, QgsLayerMetadata
        from ..layers import PROPERTY_PREFIX
        info = self.info
        md = QgsLayerMetadata()
        md.setIdentifier(f"statbank:{self.tid}")
        md.setTitle(f"{self.tid}: {info.title}")
        md.setAbstract("\n\n".join(x for x in (info.description, f"Unit: {info.unit}. Updated {info.updated[:10]}.",
                                                  f"Values fetched: {self.selection or 'the defaults'}.", info.footnote) if x))
        md.setType("dataset"); md.setLanguage("da")
        md.setKeywords({"StatBank": [self.tid, info.source] + [v.id for v in info.variables]})
        md.setRights([f"Kilde: {info.source}, {self.tid}"])
        md.setLicenses(["Danmarks Statistik: free to use with the source given (Kilde: Danmarks Statistik)"])
        for name, url in (("statistikbanken.dk", f"https://www.statistikbanken.dk/{self.tid}"), ("Documentation", info.documentation),
                          ("API description", tableinfo_url_of(self.tid))):
            if url:
                link = QgsAbstractMetadataBase.Link(name, "WWW:LINK", url)
                md.addLink(link)
        layer.setMetadata(md)
        if getattr(self, "name", None):
            layer.setName(self.name)
        props = {"statbank_table": self.tid, "statbank_title": info.title, "statbank_unit": info.unit, "statbank_updated": info.updated,
                 "statbank_selection": self.selection, "attribution": f"Kilde: {info.source}, {self.tid}"}
        if self.described:
            code_field, level_field, found, _ = self.described
            props.update({"area_field": code_field, "area_level_field": level_field, "area_levels": json.dumps(found)})
        for key, value in props.items():
            layer.setCustomProperty(PROPERTY_PREFIX + key, value)

    @classmethod
    def create(cls, *args):
        cls.instance = cls(*args)          # Processing keeps no reference: the class does
        return cls.instance


def tableinfo_url_of(tid):
    return statbank.tableinfo_url(tid)


class StatBankTable(QgsProcessingAlgorithm):
    TABLE, SELECTION, TIME_ROWS, OUTPUT = "TABLE", "SELECTION", "TIME_ROWS", "OUTPUT"

    def name(self): return "statbanktable"
    def displayName(self): return "Import a table from Danmarks Statistik"
    def group(self): return "Data access"
    def groupId(self): return "dataaccess"
    def tags(self): return ["statbank", "statistikbanken", "danmarks statistik", "dst", "statistics", "table", "folk1a", "jsonstat", "kommune", "postnummer"]
    def createInstance(self): return StatBankTable()

    def shortHelpString(self):
        return ("Fetches a table from Danmarks Statistik's StatBank (api.statbank.dk, no key) and writes it as a table: a code and "
                "a name column for each area, and one number column per combination of the other values (e.g. Kvinder and Maend, "
                "or one column per period), ready for the field calculator and for <i>Join a table to reference units</i>.<br><br>"
                "<b>Table</b>: a code such as FOLK1A, or a link to the table on statistikbanken.dk.<br>"
                "<b>Values</b>: what to fetch beyond the defaults, as <code>VARIABLE=code,code</code> separated by semicolons, e.g. "
                "<code>KØN=1,2; Tid=2025K4,2026K4</code>; <code>*</code> means all values, an empty list leaves the variable out (its total); for an area column that mixes levels "
                "(the country, regions and municipalities in one OMRÅDE) <code>@municipality</code>, <code>@region</code> or "
                "<code>@country</code> takes one level. "
                "Defaults: all areas, the latest period, the total for every variable that can be left out, else its first value. "
                "<b>Choose values…</b> beside the field shows the table's variables and codes to tick.")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterString(self.TABLE, "Table (code such as FOLK1A, or a link)"))
        values = QgsProcessingParameterString(self.SELECTION, "Values (VARIABLE=code,code; …)", optional=True, multiLine=True)
        try:
            from . import statbank_values               # the Choose values… button, when the plugin has registered it
            if statbank_values.registered():
                values.setMetadata({"widget_wrapper": {"widget_type": statbank_values.WIDGET_TYPE}})
        except ImportError:
            pass
        self.addParameter(values)
        self.addParameter(QgsProcessingParameterBoolean(self.TIME_ROWS, "Keep time as rows (one row per area and period)", defaultValue=False))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Table", QgsProcessing.TypeVector))

    def processAlgorithm(self, parameters, context, feedback):
        tid = statbank.table_id(self.parameterAsString(parameters, self.TABLE, context))
        if not tid:
            raise QgsProcessingException("Give a table code such as FOLK1A, or a link to a table on statistikbanken.dk.")
        feedback.pushInfo(f"Fetching the description of {tid}…")
        try:
            info = statbank.parse_tableinfo(statbank.fetch(statbank.tableinfo_url(tid)))
        except Exception as e:
            if "400" in str(e) or "404" in str(e):
                raise QgsProcessingException(f"Danmarks Statistik has no table {tid}: check the code (it is at the top of the table's page "
                                             f"on statistikbanken.dk), or use Choose values… to look it up.") from None
            raise QgsProcessingException(f"Could not fetch {tid} from Danmarks Statistik: {e}") from None
        levels = join_levels(); codes = list(levels.values())
        try:
            sel = statbank.parse_selection(self.parameterAsString(parameters, self.SELECTION, context), info, levels)
        except ValueError as e:
            raise QgsProcessingException(str(e))
        area = info.area(codes)
        if area and area.id not in sel:
            sel[area.id] = [c for c, _ in area.values]
        missing = [v.id for v in info.variables if not v.elimination and v.id not in sel]
        if missing:
            raise QgsProcessingException(f"Choose at least one value of {', '.join(missing)}")
        n = statbank.cells(sel, info)
        if n > statbank.MAX_CELLS:
            raise QgsProcessingException(f"{n:,} cells: at most {statbank.MAX_CELLS:,}; choose fewer values")
        feedback.pushInfo(f"{info.title}: fetching {n:,} cells ({'; '.join(f'{k}={len(v)} values' for k, v in sel.items())})")
        rows = [area.id] if area else [next(v.id for v in info.variables if not v.time)]
        wide = statbank.pivot(statbank.read_jsonstat(statbank.fetch_data(tid, sel, info=info)), rows,
                              time_as_rows=self.parameterAsBool(parameters, self.TIME_ROWS, context))
        described = statbank.area_description(info, wide, area, levels)
        fields = QgsFields()
        for name, alias, _, _ in wide.row_fields:
            fields.append(QgsField(name, STRING, comment=alias))
        if described:                       # the level of each row: the join reads it, and it survives a save to file
            code_field, level_field, found, of = described
            fields.append(QgsField(level_field, STRING, comment=f"Level of {area.id}: " + ", ".join(found)))
            ci = [n for n, _, _, _ in wide.row_fields].index(code_field)
        for c in wide.columns:
            fields.append(QgsField(c.name, DOUBLE, comment=c.alias))
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, fields, QgsWkbTypes.NoGeometry)
        k = len(wide.row_fields)
        for row in wide.rows:
            f = QgsFeature(fields)
            values = [None if v is None else (float(v) if i >= k else v) for i, v in enumerate(row)]
            if described:
                values = values[:k] + [of.get(row[ci], "other")] + values[k:]
            f.setAttributes(values)
            sink.addFeature(f, QgsFeatureSink.FastInsert)
        if described:
            feedback.pushInfo(f"{area.id} holds: " + ", ".join(f"{lv} ({x['rows']} rows)" for lv, x in found.items())
                              + f"; each row's level is in {level_field}, which the join reads.")
        if context.willLoadLayerOnCompletion(dest):
            details = context.layerToLoadOnCompletionDetails(dest)
            details.name = f"{tid} — {info.title}" + (f" ({', '.join(wide.fixed)})" if wide.fixed else "")   # not 'Table'
            post = TableMetadata.create(info, tid, self.parameterAsString(parameters, self.SELECTION, context), described)
            post.name = details.name
            details.setPostProcessor(post)
        feedback.pushInfo(f"{len(wide.rows)} rows; columns: {', '.join(c.name for c in wide.columns[:8])}{' …' if len(wide.columns) > 8 else ''}. "
                          f"Source: Danmarks Statistik, {tid} (updated {info.updated[:10]}).")
        return {self.OUTPUT: dest}
