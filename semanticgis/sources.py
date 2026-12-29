"""Sources: places that hold files described by a STAC catalogue (Settings › Sources).

A source is a Nextcloud share (link + password), a web folder (address of its catalog.json; optionally a user name and
password) or a folder on this computer. Its catalogue follows the SemanticGIS profile:

  catalog.json                              name, source id
  datasets/catalog.json                     list of datasets
  datasets/<name>/collection.json           one dataset (title, description, licence, attribution, leaves, sgis_id)
  datasets/<name>/<date>/snapshot.json      one dated version and its files

Datasets with the `semanticgis:sgis_id` of a catalogue dataset add their snapshots to that dataset ("files in <source>");
the others become new datasets `<source id>/<dataset id>` under their leaves, or under *Not placed*.

Safety: a secret is given to GDAL for the source's own address only; links and files must lie inside the source (relative
addresses without `..`) or on HTTPS; text from a source is only ever shown. An unreachable source does not block: the last
copy read is used, marked with its date. Records are in the QGIS settings, secrets in the key store (access.py), the last
copies in the QGIS profile folder.
"""
import datetime
import json
import os
import posixpath
import re
from dataclasses import asdict, dataclass, field
from urllib.parse import quote, unquote, urlsplit

TYPES = {"nextcloud": "Nextcloud share", "web": "Web folder", "local": "Local folder"}
SETTING = "semanticgis/sources"
SECRET = "source:"                 # key store id of a source's secret: source:<id> (and source:<id>:user for web folders)
MAX_BYTES = 5_000_000              # a catalogue file larger than this is not read
MAX_FILES = 2000                   # catalogue files read per source
NOT_PLACED = "Not placed"
FILE_TYPES = {                     # asset media type or file ending -> kind
    "image/tiff": "raster", "image/tiff; application=geotiff": "raster", "image/tiff; application=geotiff; profile=cloud-optimized": "raster",
    "application/geopackage+sqlite3": "vector", "application/vnd.apache.parquet": "vector", "application/x-parquet": "vector",
    "application/vnd.flatgeobuf": "vector", "application/geo+json": "vector", "text/csv": "vector",
}
ENDINGS = {".tif": "raster", ".tiff": "raster", ".gpkg": "vector", ".parquet": "vector", ".fgb": "vector",
           ".geojson": "vector", ".csv": "vector"}


@dataclass
class Source:
    id: str
    type: str                      # nextcloud | web | local
    name: str
    address: str                   # share link, catalog.json URL or folder
    user: bool = False             # web folder with a user name and password

    @property
    def secret_id(self):
        return SECRET + self.id


@dataclass
class Content:
    """What was read from a source: its name, datasets (plain dicts) and the problems found."""
    name: str = ""
    datasets: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    read_on: str = ""              # ISO date of the reading
    from_copy: bool = False        # the source could not be read: this is the last copy


class SourceError(Exception):
    pass


# -- records ---------------------------------------------------------------------------------------------------------

def load_sources():
    from qgis.core import QgsSettings

    try:
        rows = json.loads(QgsSettings().value(SETTING, "") or "[]")
    except ValueError:
        return []
    return [Source(**{k: r[k] for k in ("id", "type", "name", "address", "user") if k in r}) for r in rows if r.get("type") in TYPES]


def save_sources(sources):
    from qgis.core import QgsSettings

    QgsSettings().setValue(SETTING, json.dumps([asdict(s) for s in sources]))
    kept = {s.id for s in sources}
    folder = copy_folder()
    if os.path.isdir(folder):                         # a removed source's copy goes with it
        for name in os.listdir(folder):
            if name.endswith(".json") and name[:-5] not in kept:
                os.remove(os.path.join(folder, name))


def new_id(name, taken):
    name = name.lower().translate(str.maketrans({"æ": "ae", "ø": "oe", "å": "aa", "é": "e", "ü": "u", "ö": "oe", "ä": "ae"}))
    base = re.sub(r"[^a-z0-9]+", "-", name).strip("-")[:40] or "source"
    found, n = base, 2
    while found in taken:
        found, n = f"{base}-{n}", n + 1
    return found


def copy_folder():
    from qgis.core import QgsApplication

    return os.path.join(QgsApplication.qgisSettingsDirPath(), "semanticgis", "sources")


# -- SemanticGIS folders (local sources that tools can save to) --------------------------------------------------

def is_semanticgis_folder(folder):
    return bool(folder) and os.path.isfile(os.path.join(folder, "catalog.json"))


def init_folder(folder, name, source_id=None):
    """Make a folder a SemanticGIS folder: catalog.json (its name and source id) and an empty datasets/catalog.json.
    Files already in it are left as they are. Returns the catalog."""
    if is_semanticgis_folder(folder):
        with open(os.path.join(folder, "catalog.json"), encoding="utf-8") as f:
            return json.load(f)
    source_id = source_id or new_id(name, set())
    catalog = {"type": "Catalog", "stac_version": "1.0.0", "id": source_id, "title": name,
               "description": f"{name}: data saved with the SemanticGIS plugin.", "semanticgis:source_id": source_id,
               "links": [{"rel": "child", "href": "datasets/catalog.json", "type": "application/json", "title": "Datasets"}]}
    os.makedirs(os.path.join(folder, "datasets"), exist_ok=True)
    write_json(os.path.join(folder, "catalog.json"), catalog)
    if not os.path.isfile(os.path.join(folder, "datasets", "catalog.json")):
        write_json(os.path.join(folder, "datasets", "catalog.json"),
                   {"type": "Catalog", "stac_version": "1.0.0", "id": "datasets", "description": "The datasets of this folder", "links": []})
    return catalog


def write_json(path, doc):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def save_targets():
    """The user's local sources that are SemanticGIS folders: where tools can save."""
    return [s for s in load_sources() if s.type == "local" and is_semanticgis_folder(s.address)]


# -- addresses ---------------------------------------------------------------------------------------------------------

def check_address(kind, address):
    """A message when the address cannot be a source of this type, else None."""
    from .share import parse_link

    address = (address or "").strip()
    if kind == "nextcloud":
        return None if parse_link(address) else "A Nextcloud share link looks like https://server/s/<code>."
    if kind == "web":
        parts = urlsplit(address)
        if parts.scheme != "https" or not parts.hostname:
            return "A web folder is given by the https:// address of its catalog.json."
        return None
    if kind == "local":
        return None if os.path.isdir(address) else "Choose a folder on this computer."
    return f"Unknown type of source: {kind}"


def base_of(source):
    """The GDAL path of the source's top folder, ending in /."""
    from .share import base_path

    if source.type == "nextcloud":
        return base_path(source.address)
    if source.type == "web":
        url = source.address.strip()
        folder = url.rsplit("/", 1)[0] if url.lower().endswith(".json") else url.rstrip("/")
        return "/vsicurl/" + folder + "/"
    return os.path.abspath(source.address).replace("\\", "/").rstrip("/") + "/"


def catalog_name(source):
    url = source.address.strip()
    return url.rsplit("/", 1)[1] if source.type == "web" and url.lower().endswith(".json") else "catalog.json"


def configure(source, secret, user=""):
    """Give GDAL the source's login, for its own address only (a redirect to another server goes without it)."""
    from osgeo import gdal

    from .share import parse_link

    base = base_of(source)
    if source.type == "local" or not base:
        return
    if source.type == "nextcloud":
        user = parse_link(source.address)[1]
    if secret and (source.type == "nextcloud" or source.user):
        gdal.SetPathSpecificOption(base, "GDAL_HTTP_USERPWD", f"{user}:{secret}")
        gdal.SetPathSpecificOption(base, "GDAL_HTTP_AUTH", "BASIC")
    gdal.SetPathSpecificOption(base, "GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    gdal.VSICurlPartialClearCache(base)


def configure_all(sources, keys):
    for source in sources:
        configure(source, keys.key(source.secret_id), keys.key(source.secret_id + ":user"))


def inside(path, href):
    """The source-relative path of `href`, read from the source-relative file `path`; an https URL as it is; or None
    when it points outside the source or to a local path."""
    href = (href or "").strip()
    if not href:
        return None
    low = href.lower()
    if low.startswith("https://"):
        return href
    if ":" in href.split("/")[0] or low.startswith(("/", "\\", "/vsi", "file:")) or "\\" in href:
        return None
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(href)))
    return None if joined.startswith("..") or joined.startswith("/") else joined


def gdal_path(base, rel):
    """Where GDAL reads a file of the source: a path inside it, or an https URL through /vsicurl/."""
    if rel.lower().startswith("https://"):
        return "/vsicurl/" + rel
    return base + (quote(rel) if base.startswith("/vsicurl/") else rel)


def read_text(path):
    """A small text file through GDAL (local path or /vsicurl/…)."""
    if not path.startswith("/vsi"):
        if os.path.getsize(path) > MAX_BYTES:
            raise SourceError(f"{path} is larger than {MAX_BYTES // 1_000_000} MB")
        with open(path, encoding="utf-8") as f:
            return f.read()
    from osgeo import gdal

    stat = gdal.VSIStatL(path)
    if stat is None:
        raise SourceError("not found or not allowed")
    if stat.size > MAX_BYTES:
        raise SourceError(f"larger than {MAX_BYTES // 1_000_000} MB")
    handle = gdal.VSIFOpenL(path, "rb")
    if handle is None:
        raise SourceError("could not be opened")
    try:
        return gdal.VSIFReadL(1, stat.size, handle).decode("utf-8")
    finally:
        gdal.VSIFCloseL(handle)


# -- reading ---------------------------------------------------------------------------------------------------------------

def text(value, limit=2000):
    """Text from a source: a plain, shortened string."""
    if isinstance(value, dict):
        value = value.get("text") or value.get("en") or next(iter(value.values()), "")
    return str(value or "").strip()[:limit]


def read_source(source, today=None, reader=read_text):
    """Read and check the source's catalogue. Raises SourceError when the catalogue itself cannot be read."""
    base = base_of(source)
    if not base:
        raise SourceError(check_address(source.type, source.address) or "No address")
    content = Content(read_on=(today or datetime.date.today()).isoformat())
    top = catalog_name(source)
    try:
        catalog = json.loads(reader(gdal_path(base, top)))
    except FileNotFoundError:
        catalog = None
    except SourceError as error:
        if source.type != "local":
            raise SourceError(f"No {top} could be read at {display(source)} ({error}). A source must hold a STAC catalogue.")
        catalog = None
    except ValueError as error:
        raise SourceError(f"{top} is not valid JSON: {error}")
    documents = {}
    if catalog is not None:
        content.name = text(catalog.get("title") or catalog.get("id"), 200)
        walk(base, top, catalog, documents, content.problems, reader)
    elif source.type == "local":                         # a folder without catalog.json: its snapshots, as found
        scan_folder(base, documents, content.problems, reader)
        if not documents:
            raise SourceError("The folder holds no catalog.json and no snapshot.json files.")
    content.name = content.name or source.name
    content.datasets = datasets_of(base, documents, content.problems)
    return content


def walk(base, path, doc, documents, problems, reader):
    """Follow a catalogue's child and item links (inside the source only), level by level, reading each level's files in
    parallel (a share over a VPN answers slowly), and collect its STAC documents by path."""
    from concurrent.futures import ThreadPoolExecutor

    documents[path] = doc
    level = [path]
    for _ in range(6):
        wanted = []
        for parent in level:
            for link in documents[parent].get("links") or []:
                if link.get("rel") not in ("child", "item"):
                    continue
                rel = inside(parent, link.get("href"))
                if rel is None or rel.lower().startswith("https://"):
                    problems.append(f"{parent}: the link {text(link.get('href'), 200)!r} points outside the source; not read.")
                elif rel not in documents and rel not in wanted and len(documents) + len(wanted) < MAX_FILES:
                    wanted.append(rel)
        if not wanted:
            return

        def fetch(rel):
            try:
                return rel, json.loads(reader(gdal_path(base, rel))), None
            except (SourceError, OSError, ValueError) as error:
                return rel, None, error

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(fetch, wanted))
        level = []
        for rel, child, error in results:
            if error is not None or not isinstance(child, dict):
                problems.append(f"{rel}: could not be read ({text(error or 'not a JSON object', 200)}).")
                continue
            documents[rel] = child
            level.append(rel)


def scan_folder(base, documents, problems, reader):
    """A local folder without catalog.json: its collection.json and snapshot.json files, up to four levels down."""
    top = base.rstrip("/")
    for folder, subfolders, files in os.walk(top):
        rel_folder = os.path.relpath(folder, top).replace("\\", "/")
        if rel_folder.count("/") >= 4:
            subfolders[:] = []
        subfolders[:] = [s for s in subfolders if not s.startswith(".")]
        for name in files:
            if name in ("collection.json", "snapshot.json") or (name.endswith(".json") and name != "catalog.json" and rel_folder != "."):
                rel = posixpath.normpath(posixpath.join(rel_folder, name))
                try:
                    doc = json.loads(reader(gdal_path(base, rel)))
                except (SourceError, OSError, ValueError):
                    continue
                if isinstance(doc, dict) and doc.get("type") in ("Collection", "Feature"):
                    documents[rel] = doc
                if len(documents) >= MAX_FILES:
                    return


def kind_of(asset, rel):
    media = (asset.get("type") or "").lower().strip()
    if media in FILE_TYPES:
        return FILE_TYPES[media]
    return ENDINGS.get(os.path.splitext(rel.lower())[1])


def datasets_of(base, documents, problems):
    """The source's datasets: one per collection, or, for snapshots outside any collection, per folder above the snapshot."""
    owner = {}                                             # item path -> collection path
    for path, doc in documents.items():
        if doc.get("type") == "Collection":
            for link in doc.get("links") or []:
                rel = inside(path, link.get("href")) if link.get("rel") == "item" else None
                if rel in documents:
                    owner[rel] = path
    groups = {}
    for path, doc in documents.items():
        if doc.get("type") == "Feature":
            key = owner.get(path) or posixpath.dirname(posixpath.dirname(path)) or posixpath.dirname(path) or path
            groups.setdefault(key, []).append(path)
        elif doc.get("type") == "Collection":
            groups.setdefault(path, [])
    out = []
    for key, items in sorted(groups.items()):
        collection = documents.get(key) if documents.get(key, {}).get("type") == "Collection" else {}
        items = sorted(items, key=lambda p: text((documents[p].get("properties") or {}).get("datetime") or p))
        latest = (documents[items[-1]].get("properties") or {}) if items else {}

        def first(*names):
            for name in names:
                for where in (collection, collection.get("properties") or {} if collection else {}, latest):
                    if where.get(name):
                        return where[name]
            return None

        dataset_id = text(collection.get("id") if collection else None, 120) or posixpath.basename(key.rstrip("/")).replace(".json", "") or "dataset"
        dataset_id = re.sub(r"[^A-Za-z0-9_.-]+", "-", dataset_id)
        title = text(first("title"), 300)
        where = key if collection else (items[-1] if items else key)
        missing = [name for name, value in (("title", title), ("description", first("description")),
                                            ("licence", first("license")), ("attribution", first("semanticgis:attribution", "attribution")))
                   if not value]
        if missing:
            problems.append(f"{where}: no {', '.join(missing)}.")
        leaves = first("semanticgis:leaves") or []
        leaves = [text(l, 120) for l in (leaves if isinstance(leaves, list) else [leaves]) if l]
        snapshots = []
        for path in items:
            props = documents[path].get("properties") or {}
            files = []
            for name, asset in sorted((documents[path].get("assets") or {}).items()):
                if "data" not in (asset.get("roles") or ["data"]):
                    continue
                rel = inside(path, asset.get("href"))
                if rel is None:
                    problems.append(f"{path}: the file {text(asset.get('href'), 200)!r} points outside the source or to a local path; left out.")
                    continue
                kind = kind_of(asset, rel)
                if kind is None:
                    problems.append(f"{path}: {text(name, 200)} is a file type QGIS is not given from here; left out.")
                    continue
                layers = asset.get("semanticgis:layers") or [{}]
                for layer in layers:
                    files.append({"path": gdal_path(base, rel), "href": rel, "kind": kind,
                                  "name": text(layer.get("name") or asset.get("title") or posixpath.basename(rel), 200),
                                  "layer": text(layer.get("name"), 200) if len(layers) > 1 else "",
                                  "rows": layer.get("table:row_count") if isinstance(layer.get("table:row_count"), int) else None,
                                  "description": text(asset.get("description"), 500)})
            snapshots.append({"snapshot": text(props.get("datetime"), 40)[:10] or posixpath.basename(posixpath.dirname(path)),
                              "licence": text(props.get("license") or first("license"), 200) or "not stated", "files": files})
        sgis = first("semanticgis:sgis_id")
        derived = first("semanticgis:derived_from")
        derived = text(derived.get("sgis_id") if isinstance(derived, dict) else derived, 60) or None
        out.append({"id": dataset_id, "title": title or dataset_id, "description": text(first("description")),
                    "licence": text(first("license"), 200), "attribution": text(first("semanticgis:attribution", "attribution"), 500),
                    "leaves": leaves, "sgis_id": text(sgis, 60) or None, "derived_from": derived, "snapshots": [s for s in snapshots if s["files"]]})
    return out


def display(source):
    """The address as it may be shown (a Nextcloud link without its code)."""
    if source.type == "nextcloud":
        parts = urlsplit(source.address)
        return f"{parts.scheme}://{parts.netloc}/s/…"
    return source.address


# -- last copies -----------------------------------------------------------------------------------------------------

def write_copy(source, content):
    os.makedirs(copy_folder(), exist_ok=True)
    with open(os.path.join(copy_folder(), source.id + ".json"), "w", encoding="utf-8") as f:
        json.dump(asdict(content), f)


def read_copy(source):
    try:
        with open(os.path.join(copy_folder(), source.id + ".json"), encoding="utf-8") as f:
            content = Content(**json.load(f))
    except (OSError, ValueError, TypeError):
        return None
    content.from_copy = True
    return content


def read_all(sources):
    """{source id: (Content or None, error or None)}, each read now or else from its last copy. Runs in a background task."""
    out = {}
    for source in sources:
        try:
            content = read_source(source)
            write_copy(source, content)
            out[source.id] = (content, None)
        except (SourceError, OSError) as error:
            out[source.id] = (read_copy(source), str(error))
    return out


def summary(content):
    """'Name, 14 datasets, 2 problems'."""
    n, p = len(content.datasets), len(content.problems)
    return (f"{content.name}, {n} dataset{'s' if n != 1 else ''}, "
            f"{'no problems' if not p else str(p) + ' problem' + ('s' if p != 1 else '')}")


# -- into the catalogue ------------------------------------------------------------------------------------------------

def leaf_problems(content, known, datasets=()):
    """Report datasets whose leaves the catalogue does not know (they are listed under Not placed). A dataset with the
    sgis_id of a catalogue dataset (in `datasets`) takes the catalogue's leaves and is not checked."""
    for d in content.datasets:
        if d["sgis_id"] and d["sgis_id"] in datasets or d.get("derived_from") in datasets and not d["leaves"]:
            continue
        unknown = [l for l in d["leaves"] if l not in known]
        if unknown:
            placed = len(unknown) < len(d["leaves"])
            content.problems.append(f"{d['id']}: unknown leaves {', '.join(unknown)}" + ("." if placed else "; listed under Not placed."))
        elif not d["leaves"]:
            content.problems.append(f"{d['id']}: no semanticgis:leaves; listed under Not placed.")


def attach(catalogue, source, content):
    """Hang a source's datasets on the catalogue. Returns the datasets that are the source's (new or with its files).

    A dataset with a catalogue sgis_id gains snapshots marked with the source; it keeps the catalogue's title, leaves,
    licence and services. Any other dataset is new, with id <source id>/<dataset id>, under its known leaves; unknown
    leaves are reported in content.problems and a dataset without known leaves is listed under *Not placed*."""
    from .catalogue import Attribution, Dataset
    from .catalogue import make_service

    mine = []
    leaf_problems(content, catalogue.leaves, catalogue.datasets)
    for d in content.datasets:
        snapshots = []
        for s in d["snapshots"]:
            files = []
            for f in s["files"]:
                service = make_service({"id": f"file|{source.id}|{f['href']}|{f['layer']}", "type": "file", "url": f["path"],
                                        "layer": f["name"], "title": f["name"], "check": {"status": "ok"}, "priority": 8})
                service.kind, service.description, service.unit, service.rows = f["kind"], f["description"], None, f["rows"]
                service.sublayer = f["layer"]
                files.append(service)
            snapshots.append({"snapshot": s["snapshot"], "licence": s["licence"], "files": files,
                              "source": source.id, "source_name": source.name, "source_type": source.type})
        known = catalogue.datasets.get(d["sgis_id"]) if d["sgis_id"] else None
        if known is not None and not getattr(known, "source", None):
            listed = {s["snapshot"] for s in known.share if not s.get("source")}     # e.g. the RUC share, from the catalogue
            known.share = [s for s in known.share if s.get("source") != source.id] + [s for s in snapshots if s["snapshot"] not in listed]
            mine.append(known)
            continue
        original = catalogue.datasets.get(d.get("derived_from") or "")
        if original is not None and getattr(original, "source", None):
            original = None
        leaves = [l for l in d["leaves"] if l in catalogue.leaves] or (list(original.leaves) if original else [])
        dataset = Dataset(id=f"{source.id}/{d['id']}", title=d["title"], page="", leaves=leaves, services=[],
                          attribution=Attribution(text=d["attribution"], status="default" if d["attribution"] else "unknown",
                                                  licence=d["licence"] or None),
                          share=snapshots)
        dataset.source, dataset.source_name, dataset.description = source.id, source.name, d["description"]
        dataset.link_status, dataset.versions, dataset.tools = {}, [], []
        catalogue.datasets[dataset.id] = dataset
        dataset.derived_from = original.id if original else None
        for leaf_id in leaves:
            if original is None or original not in catalogue.leaves[leaf_id].datasets:   # beside the original: once
                catalogue.leaves[leaf_id].datasets.append(dataset)
        if original is not None:                                  # "your copy", under the dataset it was made from
            original.share = [s for s in original.share if s.get("copy_of") != dataset.id] + [
                {**s, "copy_of": dataset.id} for s in snapshots]
        mine.append(dataset)
    return mine


def env_lines(sources, keys):
    """The sources as .env lines for scripts: SGIS_SOURCE_<ID>=<address> and its secret."""
    lines = []
    for source in sources:
        name = "SGIS_SOURCE_" + re.sub(r"[^A-Z0-9]+", "_", source.id.upper()).strip("_")
        lines.append(f"{name}={source.address}")
        if keys.get(source.secret_id + ":user"):
            lines.append(f"{name}_USER={keys[source.secret_id + ':user']}")
        if keys.get(source.secret_id):
            lines.append(f"{name}_SECRET={keys[source.secret_id]}")
    return lines
