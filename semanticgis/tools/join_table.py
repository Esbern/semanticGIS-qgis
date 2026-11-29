"""Join a table to reference units (municipalities, parishes, postcodes, regions, NUTS, LAU, Copenhagen's units…):
the panel's join as a Processing tool, for models and batch runs. The join is detected from the values; Detect… beside
the Join column field shows the candidates to choose from."""
import datetime as dt

from qgis.core import (
    QgsFeatureSink, QgsProcessing, QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingLayerPostProcessorInterface,
    QgsProcessingParameterBoolean, QgsProcessingParameterDateTime, QgsProcessingParameterEnum, QgsProcessingParameterFeatureSink,
    QgsProcessingParameterField, QgsProcessingParameterString, QgsProcessingParameterVectorLayer,
)

from .compat import advanced

WHEN_LABELS = ["Automatic (each row at its period if the table has a period column; a table with periods in its column names: "
               "the start of the latest; else today)", "Today (the units valid now)", "On a date", "Each row at its own period"]


class TemporalLayer(QgsProcessingLayerPostProcessorInterface):
    """Sets the joined layer up for the temporal controller (rows with their period's dates)."""
    instance = None

    def __init__(self, start, end):
        super().__init__()
        self.start, self.end = start, end

    def postProcessLayer(self, layer, context, feedback):
        from qgis.core import QgsVectorLayerTemporalProperties
        tp = layer.temporalProperties()
        tp.setMode(QgsVectorLayerTemporalProperties.TemporalMode.ModeFeatureDateTimeStartAndEndFromFields)
        tp.setStartField(self.start); tp.setEndField(self.end); tp.setIsActive(True)

    @classmethod
    def create(cls, start, end):
        cls.instance = cls(start, end)        # Processing keeps no reference: the class does
        return cls.instance


class JoinTable(QgsProcessingAlgorithm):
    INPUT, FIELD, REFERENCE, LEVEL, WHEN, DATE, PERIOD, DETAILED, COUNTRY, OUTPUT = (
        "INPUT", "FIELD", "REFERENCE", "LEVEL", "WHEN", "DATE", "PERIOD", "DETAILED", "COUNTRY", "OUTPUT")

    def name(self): return "jointable"
    def displayName(self): return "Join a table to reference units"
    def group(self): return "Vector table"
    def groupId(self): return "vectortable"
    def tags(self): return ["join", "statistics", "kommune", "sogn", "postnummer", "region", "nuts", "lau", "dagi", "statbank", "reference units", "time"]
    def createInstance(self): return JoinTable()

    def shortHelpString(self):
        return ("Gives a table that carries unit codes or names (e.g. a StatBank table per municipality or parish, or a table per "
                "NUTS region) the geometry of those units. The join is found from the values: codes in any format (101, 0101, "
                "'101 København', DK_101) and names as a last resort; <b>Detect…</b> beside <i>Join column</i> shows the candidates "
                "and fills in the one you choose. Left empty, the best match is used and the others are listed in the log. A table from "
                "<i>Import a table from Danmarks Statistik</i> says which rows are municipalities, regions, … (its <i>…_level</i> "
                "column): then nothing is guessed, and <b>Level</b> chooses one when there are several.<br><br>"
                "<b>Units as they were</b> (municipalities, parishes, postcodes, regions: DAGI's history on Datafordeleren since "
                "January 2018, with your API key): the units valid today, on a date, or each row at its own period (time kept as "
                "rows; the layer then steps with the temporal controller). Parishes are merged often: a table from 2019 needs the "
                "parishes of 2019.")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterVectorLayer(self.INPUT, "Table", [QgsProcessing.TypeVector]))
        field = QgsProcessingParameterString(self.FIELD, "Join column (empty: detected)", optional=True)
        try:
            from . import join_detect
            if join_detect.registered():
                field.setMetadata({"widget_wrapper": {"widget_type": join_detect.WIDGET_TYPE}})
        except ImportError:
            pass
        self.addParameter(field)
        self.addParameter(QgsProcessingParameterString(self.REFERENCE, "Reference units (empty: detected; e.g. parish-code, municipality-code)", optional=True))
        self.addParameter(QgsProcessingParameterString(self.LEVEL, "Level (when the table names the levels of its area column, e.g. region; empty: the largest)", optional=True))
        self.addParameter(QgsProcessingParameterEnum(self.WHEN, "Units as they were", options=WHEN_LABELS, defaultValue=0))
        self.addParameter(QgsProcessingParameterDateTime(self.DATE, "Date (for 'on a date'; empty: today)", type=QgsProcessingParameterDateTime.Type.Date, optional=True))
        self.addParameter(QgsProcessingParameterField(self.PERIOD, "Period column (for 'each row'; empty: detected, e.g. Tid_kode)", parentLayerParameterName=self.INPUT, optional=True))
        self.addParameter(advanced(QgsProcessingParameterBoolean(self.DETAILED, "Most detailed geometry (else the smallest file; today's units only)", defaultValue=True)))
        self.addParameter(advanced(QgsProcessingParameterString(self.COUNTRY, "Country for national codes", defaultValue="DK")))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Joined", QgsProcessing.TypeVectorPolygon))

    def processAlgorithm(self, parameters, context, feedback):
        from .. import joinrun
        from ..joiner import table_columns
        layer = self.parameterAsVectorLayer(parameters, self.INPUT, context)
        if layer is None:
            raise QgsProcessingException("Choose a table.")
        field = self.parameterAsString(parameters, self.FIELD, context).strip() or None
        reference = self.parameterAsString(parameters, self.REFERENCE, context).strip() or None
        if field and field not in layer.fields().names():
            raise QgsProcessingException(f"The table has no column {field}.")
        try:
            catalogue = joinrun.get_catalogue()
            feedback.pushInfo("Reading the reference units…")
            found, problems, columns = joinrun.candidates(layer, catalogue, self.parameterAsString(parameters, self.COUNTRY, context).strip().upper() or "DK",
                                                          field, reference, level=self.parameterAsString(parameters, self.LEVEL, context).strip() or None)
        except (RuntimeError, ValueError) as e:
            raise QgsProcessingException(str(e))
        for p in problems:
            feedback.pushWarning(p)
        if not found:
            raise QgsProcessingException("No column of the table matches reference units" + (f" ({field})" if field else "") + (f" of {reference}" if reference else "") + ".")
        c = found[0]
        if getattr(c, "from_table", False):
            feedback.pushInfo(f"The table names the levels of {c.field}: " + ", ".join(f"{x.level_name} ({x.table.featureCount()} rows)" for x in found)
                              + f". Joining {c.level_name}" + (f"; for another, set Level (e.g. {found[1].level_name})." if len(found) > 1 else "."))
            columns = table_columns(c.table)
        feedback.pushInfo("Join: " + c.describe() + (" — needs your Datafordeleren API key" if joinrun.needs_key(c.source) else ""))
        for other in found[1:6]:
            feedback.pushInfo("   also possible: " + other.describe())
        if joinrun.needs_key(c.source):
            raise QgsProcessingException("These units' geometry comes from Datafordeleren: set your Datafordeleren API key in the SemanticGIS settings.")
        when = joinrun.WHEN[self.parameterAsEnum(parameters, self.WHEN, context)]
        day = None
        if parameters.get(self.DATE) not in (None, ""):
            q = self.parameterAsDateTime(parameters, self.DATE, context)
            if q.isValid():
                day = dt.date(q.date().year(), q.date().month(), q.date().day())
        period = self.parameterAsString(parameters, self.PERIOD, context) or None

        def progress(i, n):
            feedback.setProgress(100 * i / max(n, 1))
            return feedback.isCanceled()
        try:
            joined, matched, unmatched, (used, label, pfield) = joinrun.run(getattr(c, "table", None) or layer, c, columns, when, day, period,
                                                                           self.parameterAsBool(parameters, self.DETAILED, context), progress, feedback.pushInfo)
        except (RuntimeError, ValueError) as e:
            raise QgsProcessingException(str(e))
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, joined.fields(), joined.wkbType(), joined.crs())
        for f in joined.getFeatures():
            sink.addFeature(f, QgsFeatureSink.FastInsert)
        feedback.pushInfo(f"{matched} rows joined to {c.source.unit} {label}" + (f"; unmatched: {', '.join(unmatched[:10])}" if unmatched else ""))
        if context.willLoadLayerOnCompletion(dest):
            context.layerToLoadOnCompletionDetails(dest).name = joined.name()      # e.g. "STRAF11 — … — region full detail"
        if pfield and context.willLoadLayerOnCompletion(dest):
            names = joined.fields().names()
            start = next(n for n in names if n.endswith("period_from")); end = next(n for n in names if n.endswith("period_to"))
            context.layerToLoadOnCompletionDetails(dest).setPostProcessor(TemporalLayer.create(start, end))
        return {self.OUTPUT: dest}
