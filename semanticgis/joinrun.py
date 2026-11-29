"""Joining a table to reference units, without a dialog: what the Processing tool 'Join a table to reference units'
and its Detect… button run. Detection (join.py), the units' geometry (references.py) and the joined layer (joiner.py)
stay where they are; this module puts them in order and chooses the defaults the way the panel's dialog did.
"""
import datetime as dt
import os
import re

from qgis.core import QgsApplication

from . import references
from .join import detect, explain
from .joiner import build_dated_layer, build_joined_layer, matched_units, table_columns
from .timeslice import latest_period_start, period_start, time_field

WHEN = ("auto", "today", "date", "rows")


def cache_dir():
    return os.path.join(QgsApplication.qgisSettingsDirPath(), "semanticgis", "references")


def get_catalogue():
    """The panel's catalogue, else SEMANTICGIS_CATALOGUE (scripts, tests), else the copy the panel cached."""
    try:
        from qgis.utils import plugins
        cat = getattr(getattr(plugins.get("semanticgis"), "dock", None), "catalogue", None)
        if cat is not None:
            return cat
    except Exception:
        pass
    from .catalogue import load_catalogue
    for folder in (os.environ.get("SEMANTICGIS_CATALOGUE", ""), os.path.join(QgsApplication.qgisSettingsDirPath(), "semanticgis", "cache-v2")):
        if folder and os.path.exists(os.path.join(folder, "index.v2.json")):
            return load_catalogue(folder)[0]
    raise RuntimeError("No SemanticGIS catalogue: open the SemanticGIS panel once so it loads (and caches) the catalogue.")


def source_key(source):
    """How a reference source is named in the tool's Reference units field: the join key (parish-code) or the realisation."""
    return getattr(source, "join_key", None) or source.realisation


def find_source(catalogue, text):
    text = (text or "").strip()
    for s in catalogue.references:
        if text in (source_key(s), s.realisation, s.label, getattr(s, "unit", None)):
            return s
    raise ValueError(f"No reference units called '{text}'. Known: " + ", ".join(sorted(source_key(s) for s in catalogue.references)))


CODE_NAME = re.compile(r"(?i)(_kode|kode|code|_id|^id|nr|nummer|number|^omr|^sogn|^kom|^pnr|^post|^region|^nuts|^lau|^geo)")
COUNT_NAME = re.compile(r"(?i)^(indhold|value|values|antal|count|total|sum|n)$")


def code_like(name):
    return bool(CODE_NAME.search(name)) and not COUNT_NAME.match(name)


def needs_key(source):
    if not getattr(source, "wfs", None):
        return False
    from .access import KEYS
    return not KEYS.has_key(source.wfs.get("access", "datafordeler"))


def hints(layer, catalogue):
    """What the table says about its area column, before anything is guessed: the StatBank tool's layer properties
    (area_field, area_level_field, area_levels), else a column of levels (<area>_level with municipality, region, …
    — a table saved to a file keeps it). {"code_field", "level_field", "levels": {level: {"key", "rows"}}} or None."""
    import json
    from .layers import PROPERTY_PREFIX
    from .statbank import join_levels
    names = layer.fields().names()
    known = join_levels(getattr(catalogue, "join_keys", None))
    code_field, level_field = layer.customProperty(PROPERTY_PREFIX + "area_field"), layer.customProperty(PROPERTY_PREFIX + "area_level_field")
    if not (code_field in names and level_field in names):
        allowed = set(known) | {"country", "other"}
        level_field = next((n for n in names if n.lower().endswith("_level") and
                            {str(v) for v in layer.uniqueValues(names.index(n)) if v not in (None, "")} <= allowed), None)
        if level_field is None:
            return None
        base = level_field[: -len("_level")]
        code_field = next((n for n in (base + "_kode", base + "_code", base) if n in names and n != level_field), None)
        if code_field is None:
            return None
    counts = {}
    for f in layer.getFeatures():
        lv = f[level_field]
        if lv not in (None, ""):
            counts[str(lv)] = counts.get(str(lv), 0) + 1
    levels = {lv: {"key": getattr(known.get(lv), "key", None), "rows": n} for lv, n in sorted(counts.items(), key=lambda x: -x[1])}
    return {"code_field": code_field, "level_field": level_field, "levels": levels}


def level_rows(layer, level_field, level):
    """The rows of one level, as a table of their own (the same name)."""
    from qgis.core import QgsFeatureRequest
    expr = f'"{level_field}" = \'{level}\''
    sub = layer.materialize(QgsFeatureRequest().setFilterExpression(expr))
    sub.setName(layer.name())
    return sub


def from_hints(layer, catalogue, h, level=None, country="DK", task=None):
    """One candidate per level the table names (its rows only), the largest level first; [] when none joins."""
    from .join_dialog import load_indexes
    out = []
    for lv, x in h["levels"].items():
        if not x.get("key") or (level and lv != level):
            continue
        try:
            source = find_source(catalogue, x["key"])
        except ValueError:
            continue
        sub = level_rows(layer, h["level_field"], lv)
        indexes, _ = load_indexes([source], country, task)
        found = detect({h["code_field"]: table_columns(sub).get(h["code_field"], [])}, indexes, min_rate=0.01)
        if found:
            c = found[0]
            c.table, c.level_name, c.from_table = sub, lv, True
            out.append(c)
    return out


def candidates(layer, catalogue, country="DK", field=None, reference=None, task=None, level=None):
    """(candidates best first, problems, columns). What the table says of its area column comes first (hints); else, or
    when it names nothing that joins, the join is guessed. `field` / `reference` / `level` restrict it."""
    from .join_dialog import load_indexes
    h = hints(layer, catalogue)
    if h and (not field or field == h["code_field"]):
        if reference and not level:                  # the reference units name a level: municipality-code -> municipality
            level = next((lv for lv, x in h["levels"].items() if x.get("key") == reference or lv == reference), None)
        found = from_hints(layer, catalogue, h, level, country, task)
        if found:
            return found, [], table_columns(layer)
    if level:
        raise ValueError(f"The table does not say which rows are {level}: leave Level empty, or give the Join column and Reference units.")
    columns = table_columns(layer)
    use = {field: columns.get(field, [])} if field else columns
    sources = [find_source(catalogue, reference)] if reference else list(catalogue.references)
    indexes, problems = load_indexes(sources, country, task)
    # reference units named by the user: any column that matches some of them (FOLK1A's 5 regions among 105 areas)
    found = detect(use, indexes, min_rate=0.01) if reference else detect(use, indexes)
    # equally good: a column named like a code before a count (INDHOLD 1, 2, 3 are also rode numbers), then sources without a key
    # the levels of a column that mixes them (municipalities, then regions) are listed together, under the best of them
    group = {}
    for c in found:
        if c.mixed:
            group[c.field] = max(group.get(c.field, 0), c.rate)
    found.sort(key=lambda c: (-round(group.get(c.field, c.rate) if c.mixed else c.rate, 2), not code_like(c.field), not c.mixed, -c.matched, needs_key(c.source)))
    return found, problems, columns


def default_when(candidate, layer, columns):
    """('today' | 'date' | 'rows', day, period field) as the panel's dialog chose: each row at its period when the table has a
    period column, the start of the latest period when its column names carry periods (a wide StatBank table), else today."""
    if not (getattr(candidate.source, "wfs", None) or {}).get("graphql"):
        return "today", None, None
    tf = time_field({k: v for k, v in columns.items() if k != candidate.field})
    if tf:
        return "rows", None, tf
    latest = latest_period_start([f.name() for f in layer.fields()])
    return ("date", latest, None) if latest else ("today", None, None)


def run(layer, candidate, columns, when="auto", day=None, period_field=None, detailed=True, progress=None, log=print):
    """The joined memory layer: (layer, matched rows, unmatched values, the time it used: (mode, label, period field))."""
    source = candidate.source
    for note in explain(candidate, columns.get(candidate.field, [])):
        log(note)
    if when == "auto":
        when, auto_day, auto_field = default_when(candidate, layer, columns)
        day, period_field = day or auto_day, period_field or auto_field
    has_history = bool((getattr(source, "wfs", None) or {}).get("graphql"))
    if when in ("date", "rows") and not has_history:
        raise RuntimeError(f"{source.label} has no history of its units: only today's units can be joined.")
    units = matched_units(layer, candidate)
    if when == "today":
        geometries = source.geometries_by_detail()
        geometry = geometries[0] if detailed else geometries[-1]
        path = references.fetch_geometries(source, geometry, list(units), cache_dir(), references.union_bbox(units.values()))
        joined, matched, unmatched = build_joined_layer(layer, candidate, path, geometry.scale)
        return joined, matched, unmatched, ("today", geometry.scale, None)
    if when == "rows":
        if not period_field:
            raise RuntimeError("Each row at its own period needs the column that holds the periods (e.g. Tid_kode).")
        row_day = {f.id(): period_start(f[period_field]) for f in layer.getFeatures()}
        row_day = {k: v for k, v in row_day.items() if v}
        days = sorted(set(row_day.values()))
        label = f"as at each {period_field}"
    else:
        day = day or dt.date.today()
        days, label = [day], f"as on {day.isoformat()}"
    log(f"Fetching the {source.unit} units valid on {len(days)} date{'s' if len(days) > 1 else ''} from Datafordeleren…")
    path, chosen, begins = references.units_on(source, list(units), days, cache_dir(), progress)
    if when == "rows":
        version_of_row = lambda row, unit: chosen.get(row_day.get(row.id()), {}).get(unit.id)
    else:
        version_of_row = lambda row, unit: chosen[days[0]].get(unit.id)
    joined, matched, unmatched = build_dated_layer(layer, candidate, path, version_of_row, label, period_field if when == "rows" else None)
    early = [d for d in days if begins and d < begins]
    if early:
        log(f"Before {begins.isoformat()} DAGI has no history: {len(early)} date{'s' if len(early) > 1 else ''} got the units of {begins.isoformat()} "
            "(municipalities and regions are unchanged since 2007; parishes and postcodes may differ).")
    return joined, matched, unmatched, (when, label, period_field if when == "rows" else None)
