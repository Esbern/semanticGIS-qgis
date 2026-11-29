"""Document the workflow of a layer: the Processing runs that made it, read back from QGIS's history, and the metadata
of the layers it started from, as a report (Markdown or HTML) and in the layer's own metadata."""
import os

from qgis.core import (
    QgsProcessing, QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingOutputString, QgsProcessingParameterBoolean,
    QgsProcessingParameterFileDestination, QgsProcessingParameterMapLayer,
)


class DocumentWorkflow(QgsProcessingAlgorithm):
    INPUT, REPORT, WRITE, OUTPUT_TEXT = "INPUT", "REPORT", "WRITE_METADATA", "STEPS"

    def name(self): return "documentworkflow"
    def displayName(self): return "Document the workflow of a layer"
    def group(self): return "Layer tools"
    def groupId(self): return "layertools"
    def tags(self): return ["workflow", "provenance", "lineage", "history", "metadata", "report", "documentation", "reproducible"]
    def createInstance(self): return DocumentWorkflow()

    def shortHelpString(self):
        return ("Writes down how a layer was made: the Processing tools that made it, one after the other, read back from QGIS's "
                "Processing history, with their settings and the Python command that runs each again; and the layers it started "
                "from, with their metadata (title, publisher, licence, rights and links to the SemanticGIS site, filled in when "
                "they were loaded from the SemanticGIS panel or made by its tools).<br><br>"
                "The report is written as HTML (opens in any browser), PDF or Markdown (.md), by the file name's ending; the steps also go into the layer's metadata (History), "
                "and into its GeoPackage when it is one.<br><br>"
                "Only what was done with Processing tools is in the history: editing by hand or the field calculator in an edit "
                "session is not. That is one more reason to work with the Processing Toolbox.")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterMapLayer(self.INPUT, "Layer"))
        # HTML first: every computer opens it (a .md file makes a Mac offer to install Xcode); PDF to hand in; Markdown to edit
        self.addParameter(QgsProcessingParameterFileDestination(self.REPORT, "Report", "HTML (*.html);;PDF (*.pdf);;Markdown (*.md)"))
        self.addParameter(QgsProcessingParameterBoolean(self.WRITE, "Write the steps into the layer's metadata", defaultValue=True))
        self.addOutput(QgsProcessingOutputString(self.OUTPUT_TEXT, "The report"))

    def flags(self):
        # reads the project's layers and the history, and may write the layer's metadata: on the main thread
        try:
            from qgis.core import Qgis
            return super().flags() | Qgis.ProcessingAlgorithmFlag.NoThreading
        except AttributeError:
            return super().flags() | QgsProcessingAlgorithm.FlagNoThreading

    def processAlgorithm(self, parameters, context, feedback):
        from .. import workflow
        from ..provenance import redact
        layer = self.parameterAsLayer(parameters, self.INPUT, context)
        if layer is None:
            raise QgsProcessingException("Choose a layer.")
        history = workflow.entries()
        feedback.pushInfo(f"{len(history)} runs in the Processing history")
        node = workflow.trace(layer, history, context.project())
        steps, origins = workflow.flatten(node)
        feedback.pushInfo(f"{len(steps)} steps, starting from: " + ", ".join(o.name for o in origins))
        text = workflow.report(layer, node, len(history), context.project())
        path = self.parameterAsFileOutput(parameters, self.REPORT, context)
        if path:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            if path.lower().endswith(".pdf"):
                workflow.to_pdf(text, path)
            else:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text if path.lower().endswith((".md", ".markdown", ".txt")) else workflow.to_html(text))
            feedback.pushInfo(f"Report: {path}")
        if self.parameterAsBool(parameters, self.WRITE, context) and steps:
            from .post import persist
            md = layer.metadata()
            if not md.title():
                md.setTitle(layer.name())
            if not md.abstract():                 # a result of QGIS's own tools has none: say what it is made of
                md.setAbstract(f"Made in {len(steps)} steps (see History) from: " + ", ".join(
                    (o.layer.metadata().title() or o.name) if o.layer is not None else o.name for o in origins)
                    + "".join(f", {st.title}" for st in steps if not st.sources) + ". Documented by SemanticGIS › Layer tools › Document the workflow of a layer.")
            have = set(md.history())
            md.setHistory(list(md.history()) + [l for l in workflow.history_lines(node) if l not in have])
            for o in origins:
                if o.layer is not None:
                    for l in o.layer.metadata().links():
                        if not any(x.url == l.url for x in md.links()):
                            md.addLink(l)
                    md.setRights(list(dict.fromkeys(list(md.rights()) + list(o.layer.metadata().rights()))))
            layer.setMetadata(md)
            persist(layer, md, feedback)
            feedback.pushInfo("The steps are in the layer's metadata (Layer Properties › Metadata › History).")
        return {self.REPORT: path, self.OUTPUT_TEXT: redact(text)}
