"""Turning catalogue services into QGIS layers.

The URI builders are plain functions so they can be tested without a running QGIS.
`add_service_layer` creates the layer, puts it in a group per leaf and tags it with its
SPHERE provenance (leaf, dataset, service) as layer custom properties, so a saved project
still knows where each layer came from.
"""

import os
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

PREFERRED_CRS = "EPSG:25832"
ROOT_GROUP = "SemanticGIS"
PROPERTY_PREFIX = "semanticgis/"


class LayerError(RuntimeError):
    """A layer that QGIS could not create; `detail` holds QGIS's full error text (for the log)."""

    def __init__(self, layer, fallback):
        from qgis.core import QgsErrorMessage

        super().__init__(layer.error().summary() or fallback)
        self.detail = layer.error().message(QgsErrorMessage.Format.Text)


def with_params(url, **params):
    """Set query parameters on an endpoint URL (replacing any existing ones of the same name)."""
    params = {k: v for k, v in params.items() if v}
    if not params:
        return url
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k.lower() not in params] + list(params.items())
    return urlunsplit(parts._replace(query=urlencode(query)))


def pick_crs(available, preferred=PREFERRED_CRS):
    """Choose a CRS the service offers, preferring the project's and then EPSG:25832.
    Only when the service declares no CRS at all is the project CRS used unverified."""
    def norm(code):
        code = code.upper()
        if "EPSG" in code:
            return "EPSG:" + code.replace("::", ":").rstrip(":").split(":")[-1]
        return code

    offered = [norm(c) for c in available or []]
    for wanted in (preferred, PREFERRED_CRS):
        if wanted and norm(wanted) in offered:
            return norm(wanted)
    return offered[0] if offered else norm(preferred or PREFERRED_CRS)


def tile_matrix_set_crs(name):
    """Best guess of a WMTS tile matrix set's CRS from its name."""
    n = name.upper()
    if "25832" in n or "ETRS89" in n or "UTM32" in n:
        return "EPSG:25832"
    if "3857" in n or "GOOGLE" in n or "WEBMERCATOR" in n or "900913" in n:
        return "EPSG:3857"
    if "4326" in n or "WGS84" in n or "CRS84" in n:
        return "EPSG:4326"
    return PREFERRED_CRS


def wfs_uri(url, layer, only_in_view=True, post=False):
    """`post` sends GetFeature as POST, with any filter in the body: some servers sit behind a firewall
    that blocks filters in the URL (Danmarks Miljøportal answers 403 "Request Blocked").
    forceInitialGetFeature reads one feature to learn the real geometry type: GeoDanmark declares 2D
    types (Polygon) but sends 3D features (PolygonZ), which QGIS otherwise rejects."""
    params = {
        "url": url,
        "typename": layer,
        "version": "auto",
        "pagingEnabled": "true",
        "restrictToRequestBBOX": "1" if only_in_view else "0",
        "forceInitialGetFeature": "true",
    }
    if post:
        params["httpMethod"] = "post"
    return " ".join(f"{k}='{v}'" for k, v in params.items())


def wms_uri(url, layer, crs):
    return urlencode(
        [("crs", crs), ("format", "image/png"), ("layers", layer), ("styles", ""), ("url", url)]
    )


def wmts_uri(url, layer, tile_matrix_sets, formats, preferred_crs=PREFERRED_CRS):
    sets = tile_matrix_sets or ["EPSG:25832"]
    tms = next((s for s in sets if tile_matrix_set_crs(s) == preferred_crs), None) or next(
        (s for s in sets if tile_matrix_set_crs(s) == PREFERRED_CRS), sets[0]
    )
    fmt = next((f for f in formats or [] if f == "image/png"), (formats or ["image/png"])[0])
    capabilities = url + ("&" if "?" in url else "?") + "SERVICE=WMTS&REQUEST=GetCapabilities"
    return urlencode(
        [
            ("contextualWMSLegend", "0"),
            ("crs", tile_matrix_set_crs(tms)),
            ("dpiMode", "7"),
            ("format", fmt),
            ("layers", layer),
            ("styles", "default"),
            ("tileMatrixSet", tms),
            ("url", capabilities),
        ]
    )


def xyz_uri(url, zmin=0, zmax=19):
    return f"type=xyz&url={quote(url, safe='')}&zmin={zmin or 0}&zmax={zmax or 19}"


def layer_source(service, only_in_view=True, preferred_crs=PREFERRED_CRS, filtered=False):
    """(uri, provider) for a loadable service. The URI never contains a key: keys are added to
    each request as it is sent (access.py), so saved projects carry none."""
    url = service.endpoint
    check = service.check
    if service.type == "xyz":
        return xyz_uri(url, service.zmin, service.zmax), "wms"
    if service.type == "wcs":
        # Real values (e.g. heights), not a picture. Request a CRS the coverage supports (the
        # project CRS if it is one of them); QGIS reprojects on the fly. Asking for an unsupported
        # CRS returns empty cells, so with no known list let QGIS use the coverage's own CRS.
        params = [("cache", "PreferNetwork")]
        if check.get("crs"):
            params.append(("crs", pick_crs(check["crs"], preferred_crs)))
        params += [("format", "GTiff"), ("identifier", service.layer_name), ("url", url)]
        return urlencode(params), "wcs"
    if service.type == "wfs":
        return wfs_uri(url, service.layer_name, only_in_view, post=filtered), "WFS"
    if service.type == "wms":
        return wms_uri(url, service.layer_name, pick_crs(check.get("crs"), preferred_crs)), "wms"
    if service.type == "wmts":
        return wmts_uri(url, service.layer_name, check.get("tile_matrix_sets"), check.get("formats"), preferred_crs), "wms"
    if service.type == "file":
        from .access import KEYS
        from .share import LINK, source

        provider = "gdal" if getattr(service, "kind", "vector") == "raster" else "ogr"
        sublayer = getattr(service, "sublayer", "")                    # one table of a GeoPackage with several
        suffix = f"|layername={sublayer}" if sublayer and provider == "ogr" else ""
        if service.url.startswith(("https://", "http://")):           # a file on the web, not on the share
            return "/vsicurl/" + service.url + suffix, provider
        if service.url.startswith("/vsi") or os.path.isabs(service.url):   # a file in a source (sources.py made the path)
            return service.url + suffix, provider
        return source(KEYS.key(LINK), service.url) + suffix, provider
    raise ValueError(f"Service type {service.type} cannot be loaded as a layer")


def build_layer(service, dataset, only_in_view=True, preferred_crs=PREFERRED_CRS, filtered=False):
    """Create (but do not add) the layer. Talks to the server, so it may be slow; safe to run in a
    QgsTask as long as the caller moves the layer to the main thread before adding it.

    Raises RuntimeError with the provider's error when the layer is invalid.
    """
    from qgis.core import QgsRasterLayer, QgsVectorLayer

    uri, provider = layer_source(service, only_in_view, preferred_crs, filtered)
    name = f"{dataset.title} — {service.label}" if service.label != dataset.title else dataset.title
    layer = QgsVectorLayer(uri, name, provider) if provider in ("WFS", "ogr") else QgsRasterLayer(uri, name, provider)
    if not layer.isValid():
        raise LayerError(layer, f"The {service.type.upper()} layer could not be loaded")
    return layer


def crs_definition(layer):
    """The layer's CRS as plain text (authority id and WKT), to survive a change of thread."""
    crs = layer.crs()
    return crs.authid(), crs.toWkt()


def rebind_crs(layer, definition):
    """Give a layer built in a background thread a CRS object made on the current (main) thread.

    QGIS ties a CRS object's PROJ data to the thread that created it; when QGIS retires that
    worker thread (after ~30 s idle) the layer's CRS loses its definition: saving then writes
    'Undefined SRS', GeoParquet export crashes and new transformations fail, so layers are drawn
    unprojected. A CRS created from the saved text on the main thread does not depend on it."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform

    # QGIS also put the thread-bound CRS into its global cache: asking for "EPSG:3035" again would
    # return the same object. Clear the caches so the CRS (and transforms) are built on this thread.
    QgsCoordinateReferenceSystem.invalidateCache()
    QgsCoordinateTransform.invalidateCache()
    authid, wkt = definition
    crs = QgsCoordinateReferenceSystem(authid) if authid else QgsCoordinateReferenceSystem.fromWkt(wkt)
    if crs.isValid():
        layer.setCrs(crs)


def ensure_project_crs(project, layer):
    """A project without a coordinate system draws every layer in its own raw coordinates, so
    layers in different CRSs (EPSG:25832 and EPSG:3035) end up kilometres apart. Give such a
    project the CRS of the layer being added, as QGIS does for the first layer of a new project."""
    if not project.crs().isValid() and layer.crs().isValid():
        project.setCrs(layer.crs())


def _add_to_group(layer, group_name):
    from qgis.core import QgsProject

    project = QgsProject.instance()
    root = project.layerTreeRoot()
    group = root.findGroup(ROOT_GROUP) or root.insertGroup(0, ROOT_GROUP)
    sub = group.findGroup(group_name) or group.addGroup(group_name)
    ensure_project_crs(project, layer)
    project.addMapLayer(layer, False)
    sub.insertLayer(0, layer)
    return layer


def place_layer(layer, service, leaf, dataset, group_name=None, legend=None, locale="en"):
    """Tag the layer with its SPHERE provenance and add it under SemanticGIS > <leaf or owner>.

    `leaf` may be None for a dataset browsed by owner. Main thread only.
    """
    from .attribution import stamp

    stamp(layer, dataset.attribution, service.type)
    for key, value in {
        "leaf": leaf.id if leaf else "",
        "leaf_title": leaf.title if leaf else "",
        "dataset": dataset.id,
        "dataset_page": dataset.page,
        "service": service.id,
        "access": service.access or "",
    }.items():
        layer.setCustomProperty(PROPERTY_PREFIX + key, value)
    _apply_meanings(layer, service, dataset)
    try:                                   # what it is and where it came from, in the layer's own metadata
        from .provenance import describe_loaded
        used = dict(x.split("=", 1) for x in (layer.customProperty(PROPERTY_PREFIX + "variables") or "").split(",") if "=" in x)
        describe_loaded(layer, service, leaf, dataset, used)
    except Exception:
        pass
    from qgis.core import QgsVectorLayer

    if isinstance(layer, QgsVectorLayer) and service.type == "file":
        from . import legends

        legends.apply(layer, dataset, service, legend, locale)
    return _add_to_group(layer, leaf.title if leaf else (group_name or "Datasets"))


def _apply_meanings(layer, service, dataset):
    """Name each column after the variable it holds (as field alias; the field names stay), whatever service it came from."""
    from qgis.core import QgsVectorLayer

    from .catalogue_v2 import columns_of

    columns = columns_of(dataset, service) if isinstance(layer, QgsVectorLayer) else {}
    used = {}
    for i, f in enumerate(layer.fields()) if columns else ():
        variable = VARIABLES.get(columns.get(f.name()))
        if variable is not None and not layer.attributeAlias(i):
            layer.setFieldAlias(i, f"{variable.title} [{f.name()}]")
            used[f.name()] = variable.id
    if used:
        layer.setCustomProperty(PROPERTY_PREFIX + "variables", ",".join(f"{k}={v}" for k, v in used.items()))


VARIABLES = {}   # variable id -> Variable, of the loaded catalogue (set by the panel)
BASEMAP_GROUP = "Basemaps"


def build_basemap_layer(basemap, service, preferred_crs=PREFERRED_CRS):
    """Create (not add) a basemap layer; safe in a QgsTask like build_layer."""
    from qgis.core import QgsRasterLayer, QgsVectorLayer

    uri, provider = layer_source(service, True, preferred_crs)
    name = basemap.title + (f" ({basemap.period})" if basemap.period and basemap.period not in basemap.title else "")
    layer = QgsVectorLayer(uri, name, provider) if provider == "WFS" else QgsRasterLayer(uri, name, provider)
    if not layer.isValid():
        raise LayerError(layer, f"The basemap {basemap.title} could not be loaded")
    return layer


def place_basemap_layer(layer, basemap, service):
    """Add a basemap at the bottom of the layer tree (under the user's data), with attribution."""
    from qgis.core import QgsProject

    from .attribution import stamp

    stamp(layer, basemap.attribution, service.type)
    for key, value in {"basemap": basemap.id, "basemap_page": basemap.page, "service": service.id,
                       "access": service.access or "", "licence": basemap.licence or ""}.items():
        layer.setCustomProperty(PROPERTY_PREFIX + key, value)
    project = QgsProject.instance()
    root = project.layerTreeRoot()
    group = root.findGroup(BASEMAP_GROUP) or root.addGroup(BASEMAP_GROUP)   # addGroup appends at the bottom
    ensure_project_crs(project, layer)
    project.addMapLayer(layer, False)
    group.insertLayer(0, layer)   # the basemap just added is the visible one
    return layer


def build_reference_layer(source, geometry):
    """A layer for one geometry of a reference unit, read remotely (range requests) by OGR.

    Safe to run in a QgsTask; the caller moves it to the main thread.
    """
    from qgis.core import QgsVectorLayer

    url = geometry.url
    path = "/vsicurl/" + url if url.startswith(("http://", "https://")) else url
    layer = QgsVectorLayer(path, f"{source.unit} {geometry.scale}", "ogr")
    if not layer.isValid():
        raise LayerError(layer, f"Could not open {url}")
    return layer


def place_reference_layer(layer, source, geometry):
    for key, value in {
        "reference": source.realisation,
        "reference_unit": source.unit,
        "id_scheme": source.id_scheme,
        "scale": geometry.scale,
        "leaf": source.leaf or "",
    }.items():
        layer.setCustomProperty(PROPERTY_PREFIX + key, value)
    return _add_to_group(layer, "Reference Framework")


def add_service_layer(service, leaf, dataset, only_in_view=True):
    """Build and place a layer in one blocking call (used by scripts and tests)."""
    from qgis.core import QgsProject

    preferred = QgsProject.instance().crs().authid() or PREFERRED_CRS
    layer = build_layer(service, dataset, only_in_view, preferred)
    return place_layer(layer, service, leaf, dataset)
