# SemanticGIS for QGIS

A QGIS plugin for browsing the [SemanticGIS](https://semanticgis.org) data network and adding its services as layers.

SemanticGIS (the SPHERE protocol) organises geospatial data as a network rather than a flat catalogue:

- **Spheres** are thematic hubs: Atmosphere, Biosphere, Hydrosphere, Geosphere and Anthroposphere, plus a non-thematic Reference Framework.
- **Twigs** are narrower hubs within a sphere, such as Planning or Groundwater.
- **Leaves** are the questions you can ask of the data, such as *"Which nature protection designations apply here?"*. A leaf links to every twig it is relevant to.
- **Datasets** realise a leaf, and their **services** (WFS, WMS, WMTS) are what this plugin loads.

## Features

- **Browse** from seven entry points, the same as on the website:
  - **Classical Classifications:** INSPIRE, ISO 19115 and UN-GGIM themes and the twigs they land in.
  - **Collection Methods:** register, field measurement, passive or active remote sensing, modelled, volunteered and cartographic, with the realisations of each.
  - **Datasets by Collection:** Datafordeleren's registers with their WMS, WMTS, WFS and WCS services (API key), and the Grunddatamodellen register documentation.
  - **Datasets by Owner:** every harvested dataset with services, by publishing organisation.
  - **SPHERE:** the thematic spheres, then twig, leaf, dataset and service. A ★ marks leaves whose primary lens is that twig.
  - **Reference Framework:** coordinate systems and the reference units that other data refers to by ID: administrative units, statistical units and addresses. Their geometries, such as NUTS and LAU, can be loaded at each scale.
  - **Basemaps:** topographic maps, imagery, historical maps and terrain. The Danish ones are Skærmkort, the orthophotos, the målebordsblade and the DHM shaded relief; the international ones are OpenStreetMap, OpenTopoMap, CARTO, Esri and EOX Sentinel-2 cloudless. Double-click adds a basemap at the bottom of the layer tree, with its attribution set; right-click opens its licence. Google tiles are not included, because Google's terms forbid direct tile use.
- **Search** leaves (by title or by the question they answer) and datasets (by title).
- **Add a layer** by double-clicking a service. WFS, WMS, WMTS, WCS and XYZ services are supported. A WCS layer carries real values; for example, the DHM WCS (*Elevation › Datafordeleren: Danmarks Højdemodel*) gives terrain heights for analysis. By default, WFS layers fetch only the features in the current map view.
- **Preferred services.** When a dataset is served by several providers, its services are listed in the order the knowledge base ranks them: Datafordeleren before Dataforsyningen, unless a dataset note says otherwise. The first verified service is marked ★, and double-clicking the dataset adds it.
- **Verified services only** (on by default) hides services that failed the last capabilities check. That check confirms each layer still exists on its server.
- **Provenance tags.** Every added layer is grouped under *SemanticGIS › <leaf>* (or the owner, when browsed by owner) and tagged with custom properties (`semanticgis/leaf`, `semanticgis/dataset`, `semanticgis/service`). A saved project therefore still knows where each layer came from.
- **Attribution:** every layer the plugin adds carries its credit line, e.g. *Indeholder data fra Klimadatastyrelsen, DHM WCS, WCS-tjeneste*. Right-click a dataset, service or basemap and choose *Copy attribution*; *Copy attributions for the map* (in the panel, and on the right-click menu of QGIS's Layers panel) copies the lines of all layers, ready to paste into a label in the print layout. A layout label with the expression `[% array_to_string(map_credits('Map 1'), '\n') %]` keeps itself up to date. Wording checked against the publisher's terms is marked verified; for other publishers a standard wording is used and the plugin says so.
- **Show web page:** every node in the tree, from the six top-level folders down to services and geometries, has *Show web page* on its right-click menu. It opens the matching page on semanticgis.org; a service opens its dataset's page. The same menu adds layers, opens download links, or copies an endpoint URL.
- **Works offline** from the last catalogue it loaded.

### Joining a table to reference units

Statistics are usually published per unit ID, without geometry: population per municipality, an indicator per NUTS region. **Join a table to reference units…** gives such a table its geometry.

1. **Load the table** into QGIS, for example a CSV export from Danmarks Statistik's Statbank or from Eurostat.
2. **Choose the table and press *Detect join*.** Every column is matched against the reference units in the catalogue (currently NUTS 2024 and LAU 2024 from Eurostat GISCO). The plugin recognises:
   - full IDs, such as `DK011` and `DK_671`;
   - national codes in any format, such as `101`, `0101` and `101 København`, read for the country you set;
   - names, as a last resort.

   The best matches are listed with their match rate and examples of unmatched values, such as national totals.
3. **Choose a scale and press *Join*.** The same unit ID has geometries at several scales: NUTS comes at 1:1M, 1:3M, 1:10M, 1:20M and 1:60M. Only the geometries of the matched units are fetched, by range requests on the remote GeoPackage. Denmark's 99 municipalities come out of the 78 MB European LAU file in a few seconds. Fetched units are cached in the QGIS profile.

The result is a new layer under *SemanticGIS › Joins*. It contains every table row that matched, its attributes, the unit's ID and name, and the geometry, tagged with the join's provenance (`semanticgis/join_*`).

The reference units, their ID schemes and their geometries per scale are part of the catalogue: they come from the `reference_units` field of the reference realisations in the SemanticGIS knowledge base.

## Installation

The plugin is not in the official QGIS plugin repository yet; it has its own update channels instead:

| Channel | For | Address |
| --- | --- | --- |
| stable | students and everyday use | `https://raw.githubusercontent.com/Esbern/semanticGIS-qgis/plugin-repository/stable.xml` |
| dev | trying prototypes (versions like 0.8.0-dev1) | `https://raw.githubusercontent.com/Esbern/semanticGIS-qgis/plugin-repository/dev.xml` |

1. In QGIS, open **Plugins › Manage and Install Plugins › Settings**, click **Add…**, give the channel a name (e.g. *SemanticGIS*) and paste its address.
2. Find **SemanticGIS** under **All** and click **Install Plugin**. QGIS offers new versions under **Upgradeable** from then on.
3. Open the panel from **Web › SemanticGIS**.

Alternatively, install the zip of a [release](https://github.com/Esbern/semanticGIS-qgis/releases) with **Install from ZIP**; the plugin then adds the stable channel (or, for a prototype, the dev channel) itself the first time it starts, so later versions also arrive as updates.

**Releasing** (maintainers): raise `version` in `semanticgis/metadata.txt`, add a changelog line, commit, then run `python3 scripts/release.py stable` (from `main`) or `python3 scripts/release.py dev` (for a version like `0.8.0-dev2`). The script builds `dist/semanticgis.<version>.zip`, publishes it as a GitHub release and lists it in the channel's `plugins.xml` on the `plugin-repository` branch.

The plugin requires QGIS 3.34 or later, and runs on both QGIS 3 (Qt5) and QGIS 4 (Qt6).

## Settings

The settings have three tabs (since 0.9.1-dev2):

| Tab | Setting | Purpose |
| --- | --- | --- |
| Keys | one row per provider | Datafordeleren API key, Dataforsyningen token, CARTO basemaps API key (from the site's [access paths](https://semanticgis.org/data/access-paths/)): status, expiry, *Add…* / *Change…* |
| Keys | Keep the keys encrypted | off: store the keys in the QGIS authentication database (master password) instead of the QGIS settings file |
| Keys | Export for scripts… | your keys as `.env` lines (`DATAFORDELER_API_KEY=…`) to copy into a project's `.env` for scripts and notebooks; the keys themselves stay in QGIS |
| Sources | RUC data share | the share's link and password, from your teacher |
| Sources | Your sources | *Add source ▾*: a Nextcloud share (link + password), a web folder (address of its `catalog.json`; user name and password if the server asks) or a local folder; see *Sources* below |
| Advanced | Catalogue source | `https://semanticgis.org/data/assets/`: base URL or local folder holding the catalogue files |
| Advanced | Documentation site | `https://semanticgis.org/data`: used to open leaf and dataset pages |
| Advanced | Test connections… | see SSL errors below |

*Add…* / *Change…* shows how to get a key and links to the provider's page, then **tests the key** when you click OK: *works*, *wrong key* (401) or *not allowed for this service* (403); CARTO, which answers a wrong key with a placeholder tile, is tested by comparing with the tile you get without a key. A key that fails can still be saved. A provider whose keys expire (Dataforsyningen: 14 days for a private user) fills in the expiry date, which you can change or clear; the plugin warns from two days before, and once per session when the provider refuses a stored key with 401.

### Sources

A source is a folder with data files and a STAC catalogue in the SemanticGIS profile (`catalog.json` → `datasets/catalog.json` → `datasets/<name>/collection.json` → `datasets/<name>/<date>/snapshot.json` and its files: GeoPackage, GeoParquet, FlatGeobuf, GeoJSON, CSV, GeoTIFF/COG). *Add source* reads the catalogue first and shows what it found ("*Name*, 14 datasets, 2 problems", and the problems); only a source that has been checked can be added.

- A dataset whose `semanticgis:sgis_id` is a catalogue dataset adds its snapshots to that dataset, as *📁/🔑 Source name, date*; the catalogue's title, leaves, licence and services stay as they are.
- Any other dataset appears under its `semanticgis:leaves`, with the id `<source id>/<dataset id>`. Unknown leaves are reported, and a dataset without a known leaf is listed under *Your sources › Source › Not placed*.
- The panel's *Your sources* branch lists each source with its datasets and its problems.
- **SemanticGIS folders.** A local folder becomes a SemanticGIS folder when it gets a `catalog.json` and an empty `datasets/catalog.json`: *Add source › Local folder* offers *Make it a SemanticGIS folder* for any folder without one (files already there are left alone), and *Save a snapshot* can make a new one. Tools that save SemanticGIS things save into such folders. A folder with snapshots but no `catalog.json` is still read from its `collection.json` and `snapshot.json` files.

### Describe this folder

Files you already have in a folder (downloaded, clipped, drawn) become datasets of a SemanticGIS folder with **Describe this folder…**: in *Add source › Local folder* (beside *Make it a SemanticGIS folder*), or right-click a local folder under *Your sources* in the panel › *Describe files in this folder…*.

- One row per layer found: each GeoPackage table, GeoParquet, FlatGeobuf, GeoJSON, Shapefile, CSV and GeoTIFF/COG, outside `datasets/` and hidden folders.
- Each row is filled in from the layer's metadata (title, leaf, licence, attribution, the catalogue dataset it is a copy of: what the plugin and its tools write into a layer and its GeoPackage); the *Missing* column says what is not, to fill in or leave. Type in the *Leaf* field to search the leaves.
- *Describe* saves each ticked row as a snapshot dated today, as *Save a snapshot* does; the working files are not changed. Each snapshot records the file it was made from, so describing again reuses that file's dataset and title and ticks only the files changed since.

### Save a snapshot

Select one or more layers in the Layers panel › right-click › **SemanticGIS › Save a snapshot…** (or *Save snapshots of N layers…*) saves a copy of each in a SemanticGIS folder, in the same layout as the RUC share:

```
datasets/<title>/collection.json            the dataset: title, description, licence, attribution, leaves, derived from
datasets/<title>/<date>/snapshot.json       this copy: date, extent, CRS, columns, rows, the layer's history
datasets/<title>/<date>/<title>.parquet     GeoParquet (vectors) or Cloud Optimized GeoTIFF (.tif, rasters)
datasets/<title>/<date>/workflow.html       how it was made, when Processing tools made it
```

- **What:** the whole layer, the map view (vectors: the features that touch it), or a study area (a polygon layer in the project; vectors are clipped to it, rasters cut to its box). National services such as a WCS or WFS start on *the map view*. Map pictures (WMS, WMTS, tiles) are refused: they hold no data to copy.
- **Rasters** are read through their provider at their own resolution, so a WCS (e.g. DHM terrain) works as well as a file.
- **One row per layer**, as in *Describe this folder*: title (the layer's name in the Layers panel), description, leaf, licence and attribution, filled in from the layer's metadata and from the panel that loaded it, with what is missing marked. A map picture is listed but cannot be ticked.
- **How it was made:** the Processing runs behind the layer, read from QGIS's Processing history as *Document the workflow of a layer* reads them, go into `snapshot.json` (`semanticgis:workflow`: the steps, their settings and a script that runs them again) and into `workflow.html` beside the data. A layer loaded as it is has none.
- **Described from the layer:** A layer loaded from the SemanticGIS catalogue is saved as *a copy of* that dataset (`semanticgis:derived_from`), never under its `sgis_id`, and the panel lists it under the original as *📁 Your copy in <folder>, <date>*.
- **Never changed afterwards:** a second copy the same day is a new snapshot (`<date>-2`), and a copy with the same title is a new snapshot of the same dataset.
- No key or password is written: the history is cleaned as in layer metadata.
- **Clipped copies of many layers:** select them, choose a study area under *What*. (*Clip project layers to one GeoPackage* makes a styled GeoPackage to work in; its layers keep their leaf and dataset, so they can be saved as snapshots afterwards.)

The Layers panel's **SemanticGIS** submenu holds *Save a snapshot…*, *Document the workflow…*, *Rename…* and *Copy attribution(s)*.

Safety: a source's password is given to GDAL for the source's own address only (a redirect elsewhere goes without it) and is kept with your keys (encrypted if you chose that); *Export for scripts* includes it as `SGIS_SOURCE_<ID>=…` and `SGIS_SOURCE_<ID>_SECRET=…`. Links and files must lie inside the source (relative, no `..`) or on HTTPS; local paths and `/vsi…` addresses in a catalogue are refused. Sources are read in the background when the catalogue loads; one that cannot be read is reported and its last copy (in the QGIS profile, deleted when you remove the source) is used. A saved project contains the path of a source's file (for Nextcloud the link's code) but never the password.

### SSL errors ("The root certificate of the certificate chain is self-signed, and untrusted")

Datafordeleren's certificates chain to *Sectigo Public Server Authentication Root R46* and Dataforsyningen's to *ISRG Root X2*, both fairly new roots. Windows fetches such roots only when a program asks Windows to check a certificate (browsers do, QGIS does not), so on some computers QGIS does not trust them. The plugin ships these roots (checked against their published SHA-256 fingerprints) and, when QGIS starts, adds those QGIS does not trust to QGIS's own authorities (*Settings › Options › Authentication › Certificate Manager › Authorities*). No dialog, no master password, and nothing else changes.

*Settings › Test connections…* checks the connections to Datafordeleren, Dataforsyningen and semanticgis.org the way QGIS makes them and says what is wrong: a root QGIS does not trust (*Add root certificates*), HTTPS inspection by antivirus or a network (the certificate comes from another issuer, which the report names), a wrong clock, or no connection. *Copy report* gives a text to send to a teacher.

### Keys

The catalogue never contains keys. Each *access profile* in it names the hosts that need a key and the query parameter the key travels as (`apikey`, `token`, `key`). The plugin adds your key to every request to those hosts **as the request is sent**: the key is not written into layer sources, so a project you save or share contains none, and whoever opens it uses their own key (they need the plugin installed). Layers added by plugin versions before 0.7 still have the key in their source.

In the panel, a service that needs a key you have not set is marked 🔒, and 🔑 once it is set; right-click it for *Set your … key…* (the key dialog for that provider) and *How to get a … key*. A service the nightly check could not verify for lack of a key counts as usable once you have that key.

Keys saved by earlier versions (Dataforsyningen token, Datafordeleren API key) are moved to the new settings automatically.

**QGIS 4 and Dataforsyningen.** Over HTTP/2, Dataforsyningen's API gateway answers Qt 6 with a repeated `Content-Encoding` header, and QGIS 4 then cannot read the reply, so every Dataforsyningen layer fails. While the plugin is loaded it sends requests to `dataforsyningen.dk` and `datafordeler.dk` over HTTP/1.1, which works. On first start it also clears QGIS's network cache once, to remove broken replies.

## Where the catalogue comes from

The plugin reads two published JSON files:

- `sphere-index.v1.json`: spheres, twigs, leaves and threads.
- `services.v1.json`: the datasets behind each leaf, with their WFS/WMS/WMTS and download endpoints. Each service carries the result of a live GetCapabilities check: its status, the layer name as the server knows it, its CRS and its tile matrix sets.

Both files are produced from the SemanticGIS knowledge base, which is maintained separately. The plugin contains no data of its own.

## Development

The catalogue and URI-building code (`catalogue.py`, `layers.py`) has no GUI dependencies. It can be tested with QGIS's Python, without starting QGIS:

```sh
# Matching core of the auto-join (plain Python, no QGIS needed)
python3 tests/test_join_core.py

# Detect and build joins for semicolon-separated CSVs (e.g. Statbank exports)
SEMANTICGIS_CATALOGUE=<folder or URL> python tests/join_live.py table.csv

# WCS requested in a supported CRS whatever the project CRS (needs a Datafordeleren key)
DATAFORDELER_API_KEY=… SEMANTICGIS_CATALOGUE=<folder or URL> python tests/wcs_crs.py

# Every node's web page exists on the site
QT_QPA_PLATFORM=offscreen SEMANTICGIS_CATALOGUE=<folder or URL> python tests/page_links.py

# Offscreen test of the join dialog
QT_QPA_PLATFORM=offscreen SEMANTICGIS_CATALOGUE=<folder or URL> python tests/join_dialog_smoke.py table.csv

# Build real layers from a sample of verified services (5 per type)
SEMANTICGIS_CATALOGUE=<folder or URL> python tests/live_layers.py 5

# The panel survives being tabbed with another dock
QT_QPA_PLATFORM=offscreen SEMANTICGIS_CATALOGUE=<folder or URL> python tests/dock_tabs.py

# Offscreen test of the dock panel
QT_QPA_PLATFORM=offscreen SEMANTICGIS_CATALOGUE=<folder or URL> python tests/dock_smoke.py
```

On macOS, QGIS's bundled Python needs the following environment:

```sh
export PYTHONHOME=/Applications/QGIS.app/Contents/Resources
R=$PYTHONHOME/python3.12; export PYTHONPATH=$R:$R/site-packages:$R/lib-dynload
export PROJ_DATA=$PYTHONHOME/qgis/proj GDAL_DATA=$PYTHONHOME/qgis/gdal QGIS_PLUGINPATH=/Applications/QGIS.app/Contents/PlugIns/qgis
/Applications/QGIS.app/Contents/MacOS/python3.12 tests/live_layers.py
```

## Roadmap

- Entity downloads: save a layer, optionally clipped to the map view, into a local GeoPackage.
- Full-resolution Danish units (DAGI) as a join target, once their geometry URLs are in the catalogue.
- Joining directly from catalogue realisations that declare `anchored_by`, such as Danmarks Statistik tables.
- A filter by collection method (register, in-situ, remote sensing and so on).
- Datafordeler GraphQL realisations, perhaps later.

## Licence

GPL-2.0-or-later, the same licence as QGIS.
