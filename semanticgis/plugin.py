"""Plugin entry point: a toolbar/menu action that shows the SemanticGIS dock."""

import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

from qgis.core import Qgis, QgsApplication, QgsMessageLog, QgsProject

from . import certificates, network, repository
from .access import KEYS
from .attribution import copy_layer_attributions
from .dock import SemanticGisDock, plugin_version

MENU = "&SemanticGIS"


class SemanticGisPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.dock = None
        self.action = None
        self.network_fix = None
        self.layer_menu_signal = None
        self.provider = None

    def initProcessing(self):
        """The SemanticGIS tools in the Processing Toolbox (QGIS calls this, as metadata says hasProcessingProvider)."""
        if self.provider is None:
            from .tools import SemanticGisProvider, join_detect, statbank_values

            statbank_values.register()           # before the tools are created: they ask for it in initAlgorithm
            join_detect.register()
            self.provider = SemanticGisProvider()
            QgsApplication.processingRegistry().addProvider(self.provider)

    def initGui(self):
        try:   # 0.9.0: v2 is on semanticgis.org; forget the test site's saved addresses
            from .settings import forget_test_site
            forget_test_site()
        except Exception:
            pass
        self.initProcessing()
        try:   # 'Make permanent' keeps a layer's metadata in its GeoPackage
            from .provenance import MetadataKeeper
            self.metadata_keeper = MetadataKeeper(QgsProject.instance())
        except Exception as error:
            self.metadata_keeper = None
            QgsMessageLog.logMessage(f"Could not watch layer metadata: {error}", "SemanticGIS", Qgis.MessageLevel.Warning)
        self.network_fix = network.install()
        try:   # roots Datafordeleren and Dataforsyningen need, if QGIS does not trust them (SSL errors)
            certificates.ensure_roots()
        except Exception as error:   # never stop the plugin from loading
            QgsMessageLog.logMessage(f"Could not check root certificates: {error}", "SemanticGIS", Qgis.MessageLevel.Warning)
        repository.register(plugin_version())   # QGIS then offers updates of the plugin
        # Keys are added to requests as they are sent; an encrypted store stays locked until needed.
        KEYS.load(prompt=False)
        KEYS.install()
        # Keys that expire (Dataforsyningen: 14 days for a private user): warn before, and when a provider refuses one.
        KEYS.watch(lambda message: self.iface.messageBar().pushMessage("SemanticGIS", message, Qgis.MessageLevel.Warning, 15))
        for message in KEYS.expiry_messages():
            self.iface.messageBar().pushMessage("SemanticGIS", message, Qgis.MessageLevel.Warning, 15)
        QgsProject.instance().readProject.connect(self._project_read)
        icon = QIcon(os.path.join(os.path.dirname(__file__), "icon.svg"))
        self.action = QAction(icon, "SemanticGIS data network", self.iface.mainWindow())
        self.action.setCheckable(True)
        # Only user clicks drive the panel. Qt reports a docked panel as "not visible" while it
        # sits behind another tab; reacting to that would close the panel and drop its tab.
        self.action.triggered.connect(self.toggle_dock)
        self.iface.addWebToolBarIcon(self.action)
        self.iface.addPluginToWebMenu(MENU, self.action)
        # Right-click in the Layers panel: copy the attributions of the selected layers.
        # QgsLayerTreeView announces its context menu with contextMenuAboutToShow (QGIS >= 3.32).
        view = self.iface.layerTreeView()
        self.layer_menu_signal = next(
            (getattr(view, name) for name in ("contextMenuAboutToShow", "contextMenuAboutToBeShown")
             if view is not None and hasattr(view, name)), None)
        if self.layer_menu_signal is not None:
            self.layer_menu_signal.connect(self._layer_tree_menu)

    def _project_read(self, *_):
        """A project with layers that need a key, opened while the encrypted keys are locked:
        ask for the master password once, then load those layers again."""
        if KEYS.loaded:
            return
        layers = [layer for layer in QgsProject.instance().mapLayers().values()
                  if layer.customProperty("semanticgis/access")]
        if layers and KEYS.load(prompt=True):
            for layer in layers:
                layer.setDataSource(layer.source(), layer.name(), layer.providerType())

    def _layer_tree_menu(self, menu):
        """Right-click in the Layers panel: SemanticGIS ▸ save, document, rename, credit."""
        layers = self.iface.layerTreeView().selectedLayers()
        catalogue = self.dock.catalogue if self.dock is not None else None
        menu.addSeparator()
        sub = menu.addMenu("SemanticGIS")
        if layers:
            sub.addAction("Save a snapshot…" if len(layers) == 1 else f"Save snapshots of {len(layers)} layers…",
                          lambda: self._save_snapshot(layers))
        if len(layers) == 1:
            sub.addAction("Document the workflow…", lambda: self._document_workflow(layers[0]))
            from .provenance import rename_dialog
            sub.addAction("Rename…", lambda: rename_dialog(self.iface, layers[0]))
        sub.addSeparator()
        if layers:
            sub.addAction("Copy attribution", lambda: copy_layer_attributions(self.iface, layers, catalogue))
        sub.addAction("Copy attributions of all layers", lambda: copy_layer_attributions(self.iface, None, catalogue))

    def _document_workflow(self, layer):
        import processing
        processing.execAlgorithmDialog("semanticgis:documentworkflow", {"INPUT": layer.id()})

    def _save_snapshot(self, layers):
        from .snapshot import open_dialog

        catalogue = self.dock.catalogue if self.dock is not None else None
        open_dialog(self.iface, catalogue, layers, on_done=lambda: self.dock.reload() if self.dock is not None else None)

    def _ensure_dock(self):
        if self.dock is None:
            self.dock = SemanticGisDock(self.iface, self.iface.mainWindow())
            self.dock.visibilityChanged.connect(self._sync_action)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
            self.dock.reload()
        return self.dock

    def _sync_action(self, *_):
        # Checked means "open", whether or not the panel's tab is the one in front.
        if self.dock is not None:
            self.action.setChecked(not self.dock.isHidden())

    def _behind_another_tab(self):
        tabbed = self.iface.mainWindow().tabifiedDockWidgets(self.dock)
        return bool(tabbed) and (not self.dock.isVisible() or self.dock.visibleRegion().isEmpty())

    def toggle_dock(self, *_):
        """Toolbar/menu click: open a closed panel, bring a tabbed-away panel to the front,
        or close a panel that is already in front."""
        fresh = self.dock is None
        dock = self._ensure_dock()
        if fresh or dock.isHidden():
            dock.show()
            dock.raise_()
        elif self._behind_another_tab():
            dock.raise_()
        else:
            dock.hide()
        self._sync_action()

    def unload(self):
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None
            from .tools import join_detect, statbank_values
            statbank_values.unregister()
            join_detect.unregister()
        KEYS.uninstall()
        KEYS.unwatch()
        if getattr(self, "metadata_keeper", None) is not None:
            self.metadata_keeper.stop()
            self.metadata_keeper = None
        try:
            QgsProject.instance().readProject.disconnect(self._project_read)
        except (TypeError, RuntimeError):
            pass
        if self.layer_menu_signal is not None:
            try:
                self.layer_menu_signal.disconnect(self._layer_tree_menu)
            except (TypeError, RuntimeError):
                pass
        network.uninstall(self.network_fix)
        self.network_fix = None
        self.iface.removePluginWebMenu(MENU, self.action)
        self.iface.removeWebToolBarIcon(self.action)
        if self.dock is not None:
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None
