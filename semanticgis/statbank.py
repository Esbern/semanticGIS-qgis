"""Statistics tables from Danmarks Statistik's StatBank API, as wide tables for QGIS.

The API (api.statbank.dk, no key) describes a table (its variables and their values, which variable is the map,
which can be left out to give the total, which is time) and delivers the selected data as JSON-stat, with codes,
labels and values together, in UTF-8. This module reads that, and turns the cube into a wide table: one row per
area, one column per combination of the other variables (e.g. Kvinder_2026K3, Maend_2026K3), ready for
calculations in the field calculator and for the join tool. JSON-stat is also what Eurostat and the PX-Web
offices deliver, so another source can be added with the same reader. No QGIS imports: testable without QGIS.
"""

import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

DST_API = "https://api.statbank.dk/v1"
MAX_CELLS = 200_000          # a larger selection is refused before it is fetched (the API and QGIS both slow down)


@dataclass
class Variable:
    id: str
    text: str
    values: list                     # [(code, label)]
    elimination: bool = False        # may be left out: the data are then the total over it
    time: bool = False
    map: str | None = None           # the API's map name: this variable is the geography


@dataclass
class TableInfo:
    id: str
    title: str
    unit: str
    updated: str
    variables: list
    source: str = "Danmarks Statistik"
    footnote: str = ""
    description: str = ""
    documentation: str = ""

    def area(self, join_codes=None):
        """The geographic variable: the one the API marks with a map; else the one whose codes are mostly codes of a
        join key (`join_codes`: sets of codes, e.g. municipalities, postcodes; compared as numbers); else one named
        like an area (OMRÅDE, KOMK, PNR20, SOGN, REGION, BOPOMR …). None when there is none."""
        m = next((v for v in self.variables if v.map), None)
        if m:
            return m
        num = lambda c: str(int(c)) if str(c).isdigit() else str(c)
        best = None
        for v in self.variables:
            if v.time or not v.values:
                continue
            codes = {num(c) for c, _ in v.values}
            for known in join_codes or []:
                share = len(codes & {num(c) for c in known}) / len(codes)
                if share >= 0.5 and (best is None or share > best[0]):
                    best = (share, v)
        if best:
            return best[1]
        named = [v for v in self.variables if not v.time and re.match(r"(?i)(omr|kom|pnr|post|sogn|region|bopomr|landsdel)", v.id)]
        return max(named, key=lambda v: len(v.values)) if named else None

    def levels(self, var, join_levels=None):
        """The levels hiding in one geographic column (PX tables put the country, the regions and the municipalities in
        one OMRÅDE): [(level, [codes])] largest first, each code in the level that holds most of the column, from the
        catalogue's join keys (`join_levels`: {level: codes}); 000 / Hele landet is the country, the rest 'other'.
        A level needs two codes, and a further level half of its units, so a coincidence is not a level."""
        v = var if isinstance(var, Variable) else next(x for x in self.variables if x.id == var)
        num = lambda c: str(int(c)) if str(c).isdigit() else str(c)
        country = [c for c, t in v.values if c in ("000", "0", "DK", "TOT") or re.match(r"(?i)^(hele landet|danmark|i alt|denmark|all denmark)$", str(t).strip())]
        rest = [c for c, _ in v.values if c not in country]
        known = {k: {num(c) for c in codes} for k, codes in (join_levels or {}).items()}
        ranked = sorted(known, key=lambda k: -sum(1 for c in rest if num(c) in known[k]))
        units = {k: getattr(codes, "units", 0) or len(codes) for k, codes in (join_levels or {}).items()}
        out, taken = [], set(country)
        for k in ranked:
            codes = [c for c in rest if c not in taken and num(c) in known[k]]
            # the main level as found; a further level only when the table holds at least half of its units (the 5
            # regions beside the municipalities), not a few codes that happen to be numbered alike (17 parishes = postcodes)
            if len(codes) >= 2 and (not out or len(codes) >= 0.5 * units[k]):
                out.append((k, codes)); taken.update(codes)
        other = [c for c in rest if c not in taken]
        return ([("country", country)] if country else []) + out + ([("other", other)] if other else [])

    def default_selection(self, join_codes=None):
        """Area: all values; time: the latest; a variable that can be left out: left out (total); others: the first."""
        sel, area = {}, self.area(join_codes)
        for v in self.variables:
            if v is area:
                sel[v.id] = [c for c, _ in v.values]
            elif v.time:
                sel[v.id] = [v.values[-1][0]]
            elif not v.elimination:
                sel[v.id] = [v.values[0][0]]
        return sel


def table_id(text):
    """'FOLK1A', 'folk1a' or a statbank.dk / statistikbanken.dk link -> 'FOLK1A'."""
    text = (text or "").strip()
    m = re.search(r"(?:statbank\.dk|statistikbanken\.dk)/(?:[^/?#]*/)*?([A-Za-z][A-Za-z0-9]{2,15})(?:[/?#]|$)", text)
    if m:
        return m.group(1).upper()
    m = re.fullmatch(r"[A-Za-z][A-Za-z0-9]{2,15}", text)
    return text.upper() if m else None


def tableinfo_url(table, lang="da"):
    return f"{DST_API}/tableinfo/{urllib.parse.quote(table)}?format=JSON&lang={lang}"


def data_url(table, selection, lang="da"):
    params = [("lang", lang)] + [(var, ",".join(codes)) for var, codes in selection.items() if codes]
    return f"{DST_API}/data/{urllib.parse.quote(table)}/JSONSTAT?" + urllib.parse.urlencode(params, safe=",*()")


def fetch_data(table, selection, lang="da", info=None, timeout=120):
    """The selected cells as JSON-stat, asked for with POST: a selection of a thousand postcodes is too long for a URL
    (the API answers 404 to a long GET). A variable with all its values selected is sent as "*"."""
    variables = []
    for var, codes in selection.items():
        allv = info and next((v for v in info.variables if v.id == var), None)
        variables.append({"code": var, "values": ["*"] if allv and len(codes) == len(allv.values) else list(codes)})
    body = json.dumps({"table": table, "format": "JSONSTAT", "lang": lang, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(f"{DST_API}/data", data=body, headers={"Content-Type": "application/json", "User-Agent": "SemanticGIS QGIS plugin"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8-sig"))


def parse_selection(text, info, join_levels=None):
    """'KØN=1,2; Tid=2025K4,2026K4; ALDER=*; OMRÅDE=@region' -> {variable: [codes]} on top of the defaults; '*' = all
    values, '@level' = all codes of a level of a geographic column (@municipality, @region, @country, … see TableInfo.levels),
    an empty value list = left out (the total). Variable ids are matched without regard to case."""
    sel = info.default_selection()
    by = {v.id.casefold(): v for v in info.variables}
    for part in re.split(r"[;\n]+", text or ""):
        if not part.strip():
            continue
        if "=" not in part:
            raise ValueError(f"'{part.strip()}': write VARIABLE=code,code")
        name, codes = (x.strip() for x in part.split("=", 1))
        v = by.get(name.casefold())
        if v is None:
            raise ValueError(f"{name} is not a variable of {info.id} ({', '.join(x.id for x in info.variables)})")
        known = {c for c, _ in v.values}
        wanted = []
        for part in ([codes] if codes == "*" else [c.strip() for c in codes.split(",") if c.strip()]):
            if part == "*":
                wanted += [c for c, _ in v.values]
            elif part.startswith("@"):
                levels = dict(info.levels(v, join_levels))
                if part[1:] not in levels:
                    raise ValueError(f"{v.id} has no level {part[1:]} (it has: {', '.join('@' + k for k in levels) or 'none known'})")
                wanted += levels[part[1:]]
            else:
                wanted.append(part)
        bad = [c for c in wanted if c not in known]
        if bad:
            raise ValueError(f"{v.id} has no value {', '.join(bad[:5])}")
        if wanted:
            sel[v.id] = wanted
        else:
            sel.pop(v.id, None)
    return sel


def join_levels(join_keys):
    """{level: codes} from the catalogue's join keys (municipality, parish, postcode area, region), aliases included
    (Danmarks Statistik's region 084 = DAGI's 1084)."""
    out = {}
    for key, k in (join_keys or {}).items():
        level = str(k.get("unit", "")).split(" (")[0].strip().replace(" ", "-") or "units"
        codes = k.get("codes", [])
        out[level] = Level({c["code"] for c in codes} | {a for c in codes for a in c.get("aliases") or []}
                           | {h["code"] for h in k.get("history", []) if h.get("source") == "dagi"})   # ended parishes are parishes
        out[level].units = len(codes)
        out[level].key = key
    return out


class Level(set):
    """The codes of a level, with the number of its units today (aliases and ended codes are extra codes, not units) and
    the join key whose codes they are (municipality-code, region-code …)."""
    units = 0
    key = None


def fetch(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "SemanticGIS QGIS plugin"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8-sig"))


def parse_tableinfo(d):
    variables = [Variable(id=v["id"], text=v.get("text", v["id"]), values=[(x["id"], x.get("text", x["id"])) for x in v.get("values", [])],
                          elimination=bool(v.get("elimination")), time=bool(v.get("time")), map=v.get("map")) for v in d["variables"]]
    return TableInfo(id=d["id"], title=d.get("text", d["id"]), unit=d.get("unit", ""), updated=d.get("updated", ""), variables=variables,
                     footnote=(d.get("footnote") or {}).get("text", "") if isinstance(d.get("footnote"), dict) else "",
                     description=d.get("description", "") or "",
                     documentation=(d.get("documentation") or {}).get("url", "") if isinstance(d.get("documentation"), dict) else "")


def cells(selection, info):
    n = 1
    for v in info.variables:
        if v.id in selection:
            n *= max(len(selection[v.id]), 1)
    return n


# -- JSON-stat --------------------------------------------------------------------------------------

@dataclass
class Dim:
    id: str
    label: str
    codes: list
    labels: dict = field(default_factory=dict)


@dataclass
class Cube:
    label: str
    dims: list
    values: list                      # dense, row-major over dims (last dimension fastest); None where missing
    note: str = ""


def read_jsonstat(obj):
    """A JSON-stat 1.0 ({"dataset": …}, Danmarks Statistik) or 2.0 (Eurostat, PX-Web) dataset -> Cube."""
    ds = obj.get("dataset", obj) if isinstance(obj, dict) else obj
    if "dataset" not in obj and obj.get("class") != "dataset" and "dimension" not in obj:
        ds = next(iter(obj.values()))                  # a JSON-stat 1.0 bundle with another name
    dim = ds["dimension"]
    ids = ds.get("id") or dim.get("id")
    size = ds.get("size") or dim.get("size")
    dims = []
    for i, n in zip(ids, size):
        cat = dim[i].get("category", {})
        index = cat.get("index")
        if isinstance(index, dict):
            codes = [c for c, _ in sorted(index.items(), key=lambda x: x[1])]
        elif isinstance(index, list):
            codes = index
        else:
            codes = list((cat.get("label") or {}).keys())
        labels = cat.get("label") or {c: c for c in codes}
        assert len(codes) == n, (i, len(codes), n)
        dims.append(Dim(id=i, label=dim[i].get("label", i), codes=codes, labels=labels))
    total = 1
    for n in size:
        total *= n
    raw = ds.get("value", [])
    if isinstance(raw, dict):
        values = [None] * total
        for k, v in raw.items():
            values[int(k)] = v
    else:
        values = list(raw) + [None] * (total - len(raw))
    values = [None if v in ("..", ".", "") else v for v in values]
    return Cube(label=ds.get("label", ""), dims=dims, values=values)


def area_description(info, wide, area, join_levels):
    """What the table holds in its area column, for the layer's metadata and the join tool: (code field, level field,
    {level: {"key": join key or None, "rows": n}}, {area code: level}); None without an area column."""
    if area is None:
        return None
    code_field = next((n for n, _, d, what in wide.row_fields if d == area.id and what == "code"), None)
    if code_field is None:
        return None
    of = {c: name for name, codes in info.levels(area, join_levels) for c in codes}
    i = [n for n, _, _, _ in wide.row_fields].index(code_field)
    counts = {}
    for row in wide.rows:
        lv = of.get(row[i], "other")
        counts[lv] = counts.get(lv, 0) + 1
    levels = {lv: {"key": getattr((join_levels or {}).get(lv), "key", None), "rows": n} for lv, n in sorted(counts.items(), key=lambda x: -x[1])}
    return code_field, code_field[: -len("_kode")] + "_level" if code_field.endswith("_kode") else code_field + "_level", levels, of


# -- the wide table ---------------------------------------------------------------------------------

FOLD = str.maketrans({"æ": "ae", "ø": "oe", "å": "aa", "Æ": "Ae", "Ø": "Oe", "Å": "Aa", "é": "e", "ü": "u", "ö": "o", "ä": "a"})


def fold(text):
    """Æ, Ø, Å to AE, OE, AA in a word in capitals (OMRÅDE -> OMRAADE), else Ae, Oe, Aa (Århus -> Aarhus)."""
    return re.sub(r"\w+", lambda m: m[0].translate(FOLD).upper() if m[0].isupper() and len(m[0]) > 1 else m[0].translate(FOLD), str(text))


def safe(text, width=24):
    """A field-name part: ASCII letters, digits and _ only."""
    t = re.sub(r"[^A-Za-z0-9]+", "_", fold(text)).strip("_")
    return t[:width] or "x"


@dataclass
class Column:
    name: str
    alias: str
    key: dict                      # {dim id: code} of the column's cell


@dataclass
class WideTable:
    row_fields: list               # [(field name, alias, dim id, "code" | "label")]
    columns: list                  # [Column]
    rows: list                     # [[row field values …, column values …]]
    title: str = ""
    fixed: list = field(default_factory=list)   # labels of the variables with one chosen value (e.g. the one period)


def pivot(cube, row_dims, time_as_rows=False):
    """Rows: the combinations of `row_dims` (plus time when `time_as_rows`); columns: the combinations of the other
    dimensions that have more than one value. A dimension with one value is not repeated in every column name
    (it is in the title). Column names come from the labels, folded to ASCII (Kvinder_2026K3); the alias keeps
    the labels as written."""
    by_id = {d.id: d for d in cube.dims}
    rows_ = [d for d in cube.dims if d.id in row_dims]
    if time_as_rows:
        rows_ += [d for d in cube.dims if d.id not in row_dims and re.fullmatch(r"(?i)tid|time|year|aar|år", d.id)]
    cols_ = [d for d in cube.dims if d not in rows_ and len(d.codes) > 1]
    single = [d for d in cube.dims if d not in rows_ and len(d.codes) == 1]
    strides, s = {}, 1
    for d in reversed(cube.dims):
        strides[d.id] = s
        s *= len(d.codes)
    base = sum(strides[d.id] * 0 for d in single)

    def combos(dims):
        out = [{}]
        for d in dims:
            out = [{**o, d.id: c} for o in out for c in d.codes]
        return out

    columns, taken = [], set()
    for key in combos(cols_):
        parts = [safe(by_id[i].labels.get(c, c)) for i, c in key.items()] or ["INDHOLD"]      # one number per row: StatBank's own name
        name = "_".join(parts)
        if not re.match(r"[A-Za-z]", name):
            name = "v" + name
        while name in taken:
            name = name + "_"
        taken.add(name)
        alias = ", ".join(str(by_id[i].labels.get(c, c)) for i, c in key.items()) or (cube.label or "value")
        columns.append(Column(name=name[:63], alias=alias, key=key))
    row_fields = []
    for d in rows_:
        n = safe(d.id, 30)
        row_fields += [(n + "_kode", f"{d.label} (code)", d.id, "code"), (n, d.label, d.id, "label")]
    rows = []
    for rk in combos(rows_):
        offset = base + sum(strides[i] * by_id[i].codes.index(c) for i, c in rk.items())
        vals = [cube.values[offset + sum(strides[i] * by_id[i].codes.index(c) for i, c in col.key.items())] for col in columns]
        rows.append([rk[d] if what == "code" else by_id[d].labels.get(rk[d], rk[d]) for _, _, d, what in row_fields] + vals)
    fixed = [str(d.labels.get(d.codes[0], d.codes[0])) for d in single if str(d.labels.get(d.codes[0], d.codes[0])) not in (cube.label or "")]
    return WideTable(row_fields=row_fields, columns=columns, rows=rows, title=cube.label, fixed=fixed)
