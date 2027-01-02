"""Public search + contribution retrieval for the node frontend."""

import io
import json
import logging
import math
import re
import uuid as uuid_mod
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasicCredentials
from opensearchpy.exceptions import AuthorizationException, NotFoundError, TransportError
from sqlalchemy import select

from fiesta.apps.deps import (
    NodeDep,
    SessionDep,
    basic_scheme,
    get_optional_user,
    oauth2_scheme,
)
from fiesta.apps.public_urls import api_base, catalog_url
from fiesta.apps.schemas import (
    FilterCounts,
    HasColumns,
    HistogramBin,
    MapExtent,
    MapPoints,
    NumberColumns,
    SearchHistogram,
    SearchPage,
    SearchValues,
)
from fiesta.db.models import Contribution, User
from fiesta.domain.jsonld import contribution_jsonld
from fiesta.domain.parse import ParsedContribution, ParseError, export_text, parse_text
from fiesta.nodeconfig import ANY_TABLE, POSITION_COLUMNS, MapColor
from fiesta.plates import in_plates, parse_plates
from fiesta.search.cache import IndexCache
from fiesta.search.client import get_opensearch
from fiesta.search.grid import (
    ROW_SORT_PREFIX,
    filter_clause,
    level_columns,
    row_sort_clauses,
    sort_clauses,
)
from fiesta.search.queries import (
    DATE_FIELDS,
    HAS_FIELD,
    SORT_OPTIONS,
    build_search_body,
    facet_path,
)
from fiesta.services import downloads
from fiesta.services.access import constrain_search
from fiesta.services.history import (
    locate_row,
    locate_row_id,
    row_stats,
    table_page,
    versions,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Search"])


def _all_levels(node) -> list:
    from fiesta.plugins import active_plugins

    levels = list(node.search.levels)
    for plugin in active_plugins(node):
        levels.extend(plugin.search_levels(node))
    return levels


def _level_tables(node) -> set[str]:
    from fiesta.plugins import active_plugins

    tables = {lvl.table for lvl in _all_levels(node)} | set(node.search.extra_types)
    for plugin in active_plugins(node):
        tables.update(plugin.search_tables(node))
    return tables


def _records_table(node, table: str) -> str:
    """The hierarchy table whose columns a search table's docs carry: its
    own, or for a plugin's records-as-docs table (`record_tables`, the poles
    of the locations) that level's."""
    from fiesta.plugins import active_plugins

    for plugin in active_plugins(node):
        if records := plugin.record_tables(node).get(table):
            return records
    return table


def _grid_columns(node, table: str) -> dict:
    level = next((lvl for lvl in _all_levels(node) if lvl.table == table), None)
    return {c.key: c for c in level_columns(node, level)} if level else {}


def _grid_sort(node, table: str, sort: str | None) -> str | list | None:
    """A named SORT_OPTIONS key, `<column>:asc|desc` on a sortable grid
    column of the level (its header's sort), or `rows.<column>:asc|desc` on a
    raw row column (the Data grid's header sort)."""
    if sort is None or sort in SORT_OPTIONS:
        return sort
    key, _, order = sort.rpartition(":")
    if key.startswith(ROW_SORT_PREFIX) and order in ("asc", "desc"):
        clauses = row_sort_clauses(node, table, key.removeprefix(ROW_SORT_PREFIX), order)
        if clauses is not None:
            return clauses
    column = _grid_columns(node, table).get(key)
    if column is None or column.sort is None or order not in ("asc", "desc"):
        raise HTTPException(
            422,
            f"sort must be one of {sorted(SORT_OPTIONS)}, <sortable column>:asc|desc"
            " or rows.<column>:asc|desc",
        )
    return sort_clauses(column, order)


def _grid_filters(node, table: str, filters: list[str] | None) -> list[dict]:
    """`filter=<column>:<text>`: records matching the typed words in a
    filterable grid column's fields."""
    if not filters:
        return []
    columns = _grid_columns(node, table)
    clauses = []
    for spec in filters:
        key, sep, text = spec.partition(":")
        column = columns.get(key)
        if not sep or column is None or not column.filter_fields:
            raise HTTPException(422, f"filter must be <filterable column>:<text>, got {spec!r}")
        if clause := filter_clause(column, text):
            clauses.append(clause)
    return clauses


def _facet_names(node, table: str, facets: bool, facet: list[str] | None) -> list[str]:
    """The columns aggregated as facet buckets: `facet=<column>` (a sidebar
    facet, a text column of the level (the `text` filter's), a facet of a grid
    column's header menu on the level, or an active plugin's `search_facets`),
    else with `facets` the sidebar's."""
    from fiesta.plugins import active_plugins

    if not facet:
        return node.search.facets if facets else []
    allowed = set(node.search.facets) | set(node.text_columns(_records_table(node, table)))
    for column in _grid_columns(node, table).values():
        allowed.update(column.facets)
    for plugin in active_plugins(node):
        allowed.update(plugin.search_facets(node))
    if bad := [f for f in facet if f not in allowed]:
        raise HTTPException(422, f"facet must be a sidebar or grid column facet, got {bad}")
    return list(dict.fromkeys(facet))


def _parse_ranges(ranges: list[str] | None) -> list[dict] | None:
    """`range=summary.poles.age:0.5:120` -> {field, gte, lte} (blank = open)."""
    if not ranges:
        return None
    parsed = []
    for spec in ranges:
        parts = spec.split(":")
        if len(parts) != 3:
            raise HTTPException(422, f"range must be field:gte:lte, got {spec!r}")
        field, gte, lte = parts

        def _num(s: str, spec: str = spec) -> float | None:
            if not s:
                return None
            try:
                return float(s)
            except ValueError:
                raise HTTPException(422, f"invalid number in range {spec!r}") from None

        parsed.append({"field": field, "gte": _num(gte), "lte": _num(lte)})
    return parsed


def _parse_has(node, table: str, has: list[str] | None) -> list[dict] | None:
    """`has=<table>:<column>` (a value in that column of that table) or
    `has=!<table>:<column>` (has the table, not that column): the with/without
    data filter, on a table the search table's docs record. The column is
    any the filter lists (one kept from another level whose table lacks it
    matches no doc with data, every doc without)."""
    if not has:
        return None
    tables = node.exists_tables(_records_table(node, table))
    listed = set(node.exists_columns(ANY_TABLE, node.hierarchy[0]))
    parsed = []
    for spec in has:
        without = spec.startswith("!")
        tab, sep, column = spec.removeprefix("!").partition(":")
        if not sep or tab not in tables or column not in listed:
            raise HTTPException(
                422,
                f"has must be [!]<table>:<column> with a table of {tables} and a data-model "
                f"column, got {spec!r}",
            )
        parsed.append({"table": tab, "column": column, "without": without})
    return parsed


HasQuery = Annotated[list[str] | None, Query()]
# The Geospatial filter's plates and provinces: `plate=` codes (fiesta/plates.py), repeated.
PlateQuery = Annotated[list[str] | None, Query()]


def _parse_bbox(bbox: str | None) -> tuple[float, float, float, float] | None:
    """`bbox=minLon,minLat,maxLon,maxLat`"""
    if not bbox:
        return None
    try:
        min_lon, min_lat, max_lon, max_lat = (float(v) for v in bbox.split(","))
    except ValueError:
        raise HTTPException(422, "bbox must be minLon,minLat,maxLon,maxLat") from None
    return (min_lon, min_lat, max_lon, max_lat)


def _drop_workflow_filters(body: dict) -> None:
    """Remove the `_is_activated` / `_is_latest` filters build_search_body adds,
    for a contribution whose visibility was already checked."""
    body["query"]["bool"]["filter"] = [
        f
        for f in body["query"]["bool"]["filter"]
        if "summary.contribution._is_activated" not in str(f)
        and "summary.contribution._is_latest" not in str(f)
    ]


@dataclass
class SearchScope:
    """A search's `mine` / `versions` filters and the session user they need."""

    user: User | None = None
    mine: str | None = None
    all_versions: bool = False


async def search_scope(
    session: SessionDep,
    token: Annotated[str | None, Depends(oauth2_scheme)],
    credentials: Annotated[HTTPBasicCredentials | None, Depends(basic_scheme)],
    # Only the signed-in user's own contributions: unpublished or published.
    mine: Literal["in_prep", "published"] | None = None,
    # "all" also returns older versions of contributions.
    versions: Literal["latest", "all"] = "latest",
) -> SearchScope:
    # The user is looked up only for `mine` (constrain_search refuses it anonymously).
    user = await get_optional_user(session, token, credentials) if mine else None
    return SearchScope(user=user, mine=mine, all_versions=versions == "all")


ScopeDep = Annotated[SearchScope, Depends(search_scope)]


async def _constrain(
    session,
    node,
    body: dict,
    query: str | None,
    contribution: int | None,
    private_key: str | None,
    scope: SearchScope | None = None,
) -> None:
    """Scope a search to what the caller may see (constrain_search, with the
    `mine` / `versions` filters) or, with `contribution`, to that one
    contribution: any version, public or opened by its private key (the
    contribution modal's level tabs and map)."""
    if contribution is None:
        scope = scope or SearchScope()
        await constrain_search(
            session,
            node,
            body,
            user=scope.user,
            query=query,
            mine=scope.mine,
            all_versions=scope.all_versions,
        )
        return
    await _get_visible_contribution(session, node, contribution, private_key)
    _drop_workflow_filters(body)
    body["query"]["bool"]["filter"].append({"term": {"summary.contribution.id": contribution}})


def _facet_bucket(bucket: dict) -> dict:
    """A facet value's docs, its rows (levels with a count_field) and, with
    `totals`, its positioned docs: the sidebar counts follow the sub-tab."""
    # A number field's keys (a contribution ID) as text, as query tokens are.
    out = {"key": str(bucket["key"]), "doc_count": bucket["doc_count"]}
    if "count" in bucket:
        # An index that has never held the count field sums to 0: one row each.
        out["rows_count"] = int(bucket["count"]["value"] or 0) or bucket["doc_count"]
    if "mapped" in bucket:
        out["mapped_count"] = bucket["mapped"]["doc_count"]
    return out


@router.get("/search/{table}", response_model=SearchPage)
async def search(
    session: SessionDep,
    node: NodeDep,
    scope: ScopeDep,
    table: str,
    query: str | None = None,
    size: int = Query(10, ge=1, le=1000),
    from_: int = Query(0, ge=0, alias="from"),
    facets: bool = False,
    facet: Annotated[list[str] | None, Query()] = None,
    # Values per facet: the sidebar's 100, a filter modal's whole list.
    facet_size: int = Query(100, ge=1, le=2000),
    range_: Annotated[list[str] | None, Query(alias="range")] = None,
    bbox: str | None = None,
    plate: PlateQuery = None,
    sort: str | None = None,
    filter_: Annotated[list[str] | None, Query(alias="filter")] = None,
    has: HasQuery = None,
    contribution: int | None = None,
    private_key: str | None = None,
    totals: bool = False,
    # Only these summary fields of each doc (`summary.<block>.<name>`), for a
    # view that pages through thousands of matches (the poles map).
    source: Annotated[list[str] | None, Query(max_length=50)] = None,
) -> SearchPage:
    """Search one level of a node (`table`: `contribution` or one of the node's search levels).
    `query` is free text or `term:"value"` tokens; `size` and `from` page the results. Returns
    `total` and `results`, the matching documents as `{summary, rows}`, plus `aggregations` when
    `facets` is set.

    A search covers the latest published version of each contribution. `versions=all` adds the
    older versions, and `mine` (signed in) searches the caller's own contributions, in preparation
    or published. 404 for an unknown table."""
    if table not in _level_tables(node):
        raise HTTPException(404, f"unknown search table {table!r}")
    level = next((lvl for lvl in _all_levels(node) if lvl.table == table), None)
    facet_names = _facet_names(node, table, facets, facet)
    facets = bool(facet_names) or facets
    body = build_search_body(
        table=table,
        query=query,
        size=size,
        from_=from_,
        facets=facet_names or None,
        facet_size=facet_size,
        count_field=level.count_field if level else None,
        ranges=_parse_ranges(range_),
        bbox=_parse_bbox(bbox),
        plates=parse_plates(plate),
        sort=_grid_sort(node, table, sort),
        column_filters=_grid_filters(node, table, filter_),
        has=_parse_has(node, table, has),
    )
    await _constrain(session, node, body, query, contribution, private_key, scope)
    if source:
        body["_source"] = [_value_field(f) for f in source]
    if totals:
        # The result sub-tabs' counts: the matches' rows (a doc without a
        # count_field is one row) and those with a position.
        aggs = body.setdefault("aggs", {})
        if level and level.count_field:
            aggs["_n_rows"] = {"sum": {"field": level.count_field, "missing": 1}}
        if table in node.geo_tables:
            positioned = {"filter": POSITIONED}
            aggs["_n_mapped"] = positioned
            # And per facet value, so the sidebar counts follow the Map sub-tab.
            for name in facet_names:
                aggs[name].setdefault("aggs", {})["mapped"] = positioned
    try:
        response = await get_opensearch().search(index=node.search_index, body=body)
    except NotFoundError:
        return SearchPage(total=0, results=[], aggregations={} if facets else None)
    hits = response["hits"]
    total = hits["total"]["value"] if isinstance(hits["total"], dict) else hits["total"]
    found = dict(response.get("aggregations") or {})
    rows = found.pop("_n_rows", None)
    mapped = found.pop("_n_mapped", None)
    aggregations = None
    if facets:
        aggregations = {
            name: [_facet_bucket(b) for b in agg.get("buckets", [])] for name, agg in found.items()
        }
    return SearchPage(
        total=total,
        results=[h["_source"] for h in hits["hits"]],
        aggregations=aggregations,
        # An index that has never held the count field sums to 0: one row each.
        rows_total=(int(rows["value"] or 0) or total) if rows else None,
        mapped_total=mapped["doc_count"] if mapped else None,
    )


# The map plots every match up to this many; past it `truncated` is set.
MAX_MAP_POINTS = 50_000
MAP_PAGE_SIZE = 10_000
# Past this many matches, a level's map is its unique locations instead of its
# records: a composite aggregation of ~2.4 m geotiles (zoom 24) by
# contribution, each at its records' centroid with their count (on 300k sites
# at 30k locations, 3 s against 9 s to scroll the docs, and a tenth the size).
MAP_DOCS_LIMIT = 10_000
MAP_PRECISION = 24
# Composite buckets per page: all of them at once. Every `after` page re-scans
# every match (5 pages of 10k took 1.6 s on 375k docs, one page of 50k 0.8 s);
# 50k stays under OpenSearch's default search.max_buckets (65,535).
MAP_AGG_PAGE_SIZE = MAX_MAP_POINTS
# Finished map responses (JSON) per API process, until the index changes.
_points_cache = IndexCache(max_bytes=48 * 1024 * 1024)
GEO_FIELD = "summary._all._geo_point"
# Positions on another planetary body ({lat, lon, body}; see summarize.py).
BODY_FIELD = "summary._all._body_point"
# Docs with a position on any body.
POSITIONED = {
    "bool": {
        "should": [{"exists": {"field": GEO_FIELD}}, {"exists": {"field": BODY_FIELD}}],
        "minimum_should_match": 1,
    }
}


def _to_float(value: Any) -> float | None:
    if isinstance(value, list):
        value = value[0] if value else None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    # "nan" / "inf" parse, but are no position or color (and no JSON).
    return number if math.isfinite(number) else None


def _get_path(source: dict, path: str) -> Any:
    for key in path.split("."):
        source = source.get(key) if isinstance(source, dict) else None
    return source


def _color_value(source: dict, table: str, color: MapColor) -> float | None:
    """A doc's number to color its marker by (see MapColor), or None."""
    value = _to_float(_get_path(source, color.path(table)))
    if value is None or not math.isfinite(value):
        return None
    if color.unit_column:
        unit = _get_path(source, f"summary.{table}.{color.unit_column}")
        unit = str(unit[0] if isinstance(unit, list) else unit).strip()
        factor = color.unit_factors.get(unit)
        return None if factor is None else value * factor + color.unit_offsets.get(unit, 0.0)
    return value


# A MapColor's value from a doc's doc values, for the aggregated map: the
# first of `params.fields` the doc has (a keyword `.raw` or a numeric field),
# parsed as a number, in the base unit by the factor and offset of its unit
# (`params.unit`), if any.
VALUE_SCRIPT = """
def v = null;
for (String f : params.fields) {
  if (doc.containsKey(f) && doc[f].size() > 0) { v = doc[f].value; break; }
}
if (v == null) return null;
double x;
if (v instanceof Number) { x = ((Number) v).doubleValue(); }
else {
  try { x = Double.parseDouble(v.toString().trim()); }
  catch (NumberFormatException e) { return null; }
}
if (Double.isNaN(x) || Double.isInfinite(x)) return null;
if (params.unit != null) {
  if (!doc.containsKey(params.unit) || doc[params.unit].size() == 0) return null;
  String unit = doc[params.unit].value.trim();
  def factor = params.factors.get(unit);
  if (factor == null) return null;
  x = x * factor + params.offsets.getOrDefault(unit, 0.0);
}
return x;
"""


async def _color_doc_fields(
    client, index: str, table: str, color: MapColor
) -> tuple[str | None, str | None]:
    """A MapColor's value and unit fields with doc values: each path's `.raw`
    keyword when it is text, else the field itself (None: not mapped)."""
    paths = [color.path(table)]
    if color.unit_column:
        paths.append(f"summary.{table}.{color.unit_column}")
    try:
        found = await client.indices.get_field_mapping(
            index=index, fields=[f for p in paths for f in (p, f"{p}.raw")]
        )
    except NotFoundError:
        found = {}
    mapped: dict[str, str] = {}
    for mappings in found.values():
        for name, spec in (mappings.get("mappings") or {}).items():
            leaf = next(iter((spec.get("mapping") or {}).values()), {})
            mapped.setdefault(name, leaf.get("type", ""))

    def doc_field(path: str) -> str | None:
        if f"{path}.raw" in mapped:
            return f"{path}.raw"
        return path if mapped.get(path, "text") != "text" else None

    return doc_field(paths[0]), doc_field(paths[1]) if color.unit_column else None


async def _value_script(client, index: str, table: str, color: MapColor) -> dict:
    """The avg aggregation of a MapColor's values, read from doc values."""
    field, unit = await _color_doc_fields(client, index, table, color)
    return {
        "avg": {
            "script": {
                "source": VALUE_SCRIPT,
                "params": {
                    "fields": [field] if field else [],
                    "unit": unit,
                    "factors": color.unit_factors,
                    "offsets": color.unit_offsets,
                },
            }
        }
    }


def _inside(lat: float, lon: float, bbox: tuple[float, float, float, float] | None) -> bool:
    """Whether a point is in a `bbox` (whose min longitude is east of its max
    when it crosses the antimeridian)."""
    if bbox is None:
        return True
    min_lon, min_lat, max_lon, max_lat = bbox
    in_lon = min_lon <= lon <= max_lon if min_lon <= max_lon else lon >= min_lon or lon <= max_lon
    return min_lat <= lat <= max_lat and in_lon


def _first_text(value: Any) -> str | None:
    """A summary value as text (a list's first entry); None when empty."""
    if isinstance(value, list):
        value = value[0] if value else None
    return None if value in (None, "") else str(value)


def _row_name(summary: dict, table: str) -> str | None:
    """A level's row name in a doc: its key column ("sites" -> "site") in the
    level's summary block, else among the doc's `_all` values (a sites doc
    has no `locations` block, but its `_all.location` names the parent)."""
    key = table.removesuffix("s")
    return _first_text((summary.get(table) or {}).get(key)) or _first_text(
        (summary.get("_all") or {}).get(key)
    )


def _map_points(
    source: dict,
    table: str,
    bbox: tuple[float, float, float, float] | None = None,
    color: MapColor | None = None,
    parents: tuple[str, ...] = (),
    plates: tuple[str, ...] = (),
) -> list[dict]:
    """A doc's positions for the map: its `_geo_point` (a contribution's are
    all of its rows', and only those inside `bbox` and on one of the `plates`
    are drawn) and, without either (an area on Earth), its `_body_point`s with
    their `body`; what to
    call it, the names of the rows above it (at its `parents` levels, top
    first), and its `color` value."""
    summary = source.get("summary") or {}
    geo = (summary.get("_all") or {}).get("_geo_point") or []
    elsewhere = (summary.get("_all") or {}).get("_body_point") or []
    row = summary.get(table) or {}
    base: dict[str, Any] = {"id": (summary.get("contribution") or {}).get("id")}
    # A level row is named by its own key column ("sites" -> "site").
    name = _first_text(row.get(table.removesuffix("s"))) if table != "contribution" else None
    if name is not None:
        base["name"] = name
    ancestors = [
        {"table": parent, "name": found}
        for parent in parents
        if (found := _row_name(summary, parent)) is not None
    ]
    if ancestors:
        base["parents"] = ancestors
    if color is not None and (value := _color_value(source, table, color)) is not None:
        base["value"] = value
    points = []
    for entry in geo if isinstance(geo, list) else [geo]:
        lat, lon = _to_float(entry.get("lat")), _to_float(entry.get("lon"))
        if (
            lat is not None
            and lon is not None
            and (len(geo) < 2 or (_inside(lat, lon, bbox) and in_plates(lat, lon, plates)))
        ):
            points.append({**base, "lat": lat, "lon": lon})
    if bbox is None and not plates:
        for entry in elsewhere if isinstance(elsewhere, list) else [elsewhere]:
            lat, lon = _to_float(entry.get("lat")), _to_float(entry.get("lon"))
            if lat is not None and lon is not None and entry.get("body"):
                points.append({**base, "lat": lat, "lon": lon, "body": entry["body"]})
    return points


def _location_point(bucket: dict) -> dict | None:
    """One composite bucket (a location and a contribution) as a map point."""
    at = (bucket.get("at") or {}).get("location")
    if not at:
        return None
    point = {
        "id": bucket["key"]["contribution"],
        # ~1 m, which is all the map shows and a third of the payload.
        "lat": round(at["lat"], 5),
        "lon": round(at["lon"], 5),
        "count": bucket["doc_count"],
    }
    # The mean of its records' color values.
    if (value := (bucket.get("value") or {}).get("value")) is not None:
        point["value"] = value
    return point


async def _location_points(
    client, index: str, query: dict, value: dict | None = None
) -> tuple[list[dict], bool]:
    """The unique locations of a search's records, per contribution, paged
    through a composite aggregation (with the `value` aggregation of their
    color values); and whether MAX_MAP_POINTS cut it short."""
    points: list[dict] = []
    after = None
    size = MAP_AGG_PAGE_SIZE
    while len(points) < MAX_MAP_POINTS:
        composite: dict[str, Any] = {
            "size": size,
            "sources": [
                {"tile": {"geotile_grid": {"field": GEO_FIELD, "precision": MAP_PRECISION}}},
                {"contribution": {"terms": {"field": "summary.contribution.id"}}},
            ],
        }
        if after:
            composite["after"] = after
        body = {
            "size": 0,
            "query": query,
            "aggs": {
                "locations": {
                    "composite": composite,
                    # Exact, unlike the tile's centre (and not clamped to Web
                    # Mercator's ±85.05°).
                    "aggs": {
                        "at": {"geo_centroid": {"field": GEO_FIELD}},
                        **({"value": value} if value else {}),
                    },
                }
            },
        }
        try:
            response = await client.search(index=index, body=body)
        except TransportError as exc:
            # A cluster with a lower search.max_buckets: page as before.
            if "too_many_buckets" not in str(exc) or size <= MAP_PAGE_SIZE:
                raise
            size = MAP_PAGE_SIZE
            continue
        locations = response["aggregations"]["locations"]
        points += [p for b in locations["buckets"] if (p := _location_point(b))]
        after = locations.get("after_key")
        if len(locations["buckets"]) < size or not after:
            return points, False
    return points[:MAX_MAP_POINTS], True


@router.get(
    "/search/{table}/points",
    response_model=MapPoints,
    response_model_exclude_none=True,
    summary="Map Points",
)
async def search_points(
    request: Request,
    session: SessionDep,
    node: NodeDep,
    scope: ScopeDep,
    table: str,
    query: str | None = None,
    range_: Annotated[list[str] | None, Query(alias="range")] = None,
    bbox: str | None = None,
    plate: PlateQuery = None,
    filter_: Annotated[list[str] | None, Query(alias="filter")] = None,
    has: HasQuery = None,
    contribution: int | None = None,
    private_key: str | None = None,
    color_by: str | None = None,
) -> Response:
    """Every positioned doc matching a search, for the search page's map; past
    MAP_DOCS_LIMIT matches at a level of single points (not the contribution
    level, not areas; one contribution's modal too), their unique locations
    with a `count` each instead. `color_by` (a node `map_colors` field) adds
    each point's `value`: the doc's number, or a location's records' mean.

    A public search's response (no `mine`, no private key) is the same for
    every caller, so it is kept until the index changes (search.cache)."""
    if table not in node.geo_tables:
        raise HTTPException(404, f"search table {table!r} has no positions")
    color = node.map_color(table, color_by) if color_by else None
    if color_by and color is None:
        raise HTTPException(400, f"{color_by!r} is not a map color of {table!r}")
    cacheable = not scope.mine and private_key is None and "private_key" not in (query or "")
    if cacheable:
        key = (node.search_index, table, tuple(sorted(request.query_params.multi_items())))
        token = await _points_cache.token(get_opensearch(), node.search_index)
        if (cached := _points_cache.get(key, token)) is not None:
            return Response(cached, media_type="application/json")
    found = await _search_points(
        session,
        node,
        scope,
        table,
        query,
        range_,
        bbox,
        plate,
        filter_,
        has,
        contribution,
        private_key,
        color,
    )
    # Built as plain dicts and dumped once: validating 30k+ points through
    # MapPoints (the declared shape) cost more than the search on a big map.
    body = json.dumps(found, separators=(",", ":")).encode()
    if cacheable:
        _points_cache.put(key, token, body)
    return Response(body, media_type="application/json")


def _points_result(
    total: int, points: list[dict], truncated: bool, contributions: dict[str, dict]
) -> dict:
    """MapPoints as JSON-ready dicts, without the None fields it would exclude."""
    for point in points:
        if point.get("id", 0) is None:
            del point["id"]
    return {
        "total": total,
        "points": points,
        "truncated": truncated,
        "contributions": {
            cid: {k: v for k, v in label.items() if v is not None}
            for cid, label in contributions.items()
        },
    }


async def _search_points(
    session,
    node,
    scope,
    table,
    query,
    range_,
    bbox,
    plate,
    filter_,
    has,
    contribution,
    private_key,
    color,
) -> dict:
    """search_points' search, uncached, as _points_result."""
    area = _parse_bbox(bbox)
    plates = parse_plates(plate)
    body = build_search_body(
        table=table,
        query=query,
        size=MAP_PAGE_SIZE,
        ranges=_parse_ranges(range_),
        bbox=area,
        plates=plates,
        column_filters=_grid_filters(node, table, filter_),
        has=_parse_has(node, table, has),
    )
    await _constrain(session, node, body, query, contribution, private_key, scope)
    body["query"]["bool"]["filter"].append(POSITIONED)
    parents = _parent_levels(node, table)
    body["_source"] = [
        GEO_FIELD,
        BODY_FIELD,
        "summary.contribution.id",
        f"summary.{table}.{table.removesuffix('s')}",
        *(
            f"summary.{block}.{parent.removesuffix('s')}"
            for parent in parents
            for block in (parent, "_all")
        ),
    ]
    if color is not None:
        body["_source"].append(color.path(table))
        if color.unit_column:
            body["_source"].append(f"summary.{table}.{color.unit_column}")
    client = get_opensearch()
    try:
        # Also whether _scroll needs a scroll at all.
        count = (await client.count(index=node.search_index, body={"query": body["query"]}))[
            "count"
        ]
    except NotFoundError:
        return _points_result(0, [], False, {})
    if count > MAP_DOCS_LIMIT and table != "contribution" and table not in node.area_tables:
        value = color and await _value_script(client, node.search_index, table, color)
        points, truncated = await _location_points(client, node.search_index, body["query"], value)
        # The locations are Earth's (a geotile grid); the few records on
        # other bodies are plotted one by one.
        elsewhere = {
            **body,
            "query": {"bool": {"filter": [body["query"], {"exists": {"field": BODY_FIELD}}]}},
        }
        await _scroll(
            node,
            elsewhere,
            lambda source: points.extend(_map_points(source, table, area, color, parents, plates)),
            lambda: len(points) >= MAX_MAP_POINTS,
        )
        points = points[:MAX_MAP_POINTS]
        return _points_result(count, points, truncated, await _contribution_labels(node, points))
    points: list[dict] = []
    # A contribution doc is its own tooltip: its labels come with its points
    # rather than from a second search of the same docs.
    labels: dict[str, dict] | None = {} if table == "contribution" else None
    if labels is not None:
        body["_source"] += LABEL_FIELDS

    def collect(source: dict) -> None:
        found = _map_points(source, table, area, color, parents, plates)
        points.extend(found)
        if found and labels is not None:
            summary = (source.get("summary") or {}).get("contribution") or {}
            if summary.get("id") is not None:
                labels[str(summary["id"])] = _contribution_label(summary)

    def full() -> bool:
        return len(points) >= MAX_MAP_POINTS

    # Docs only on Earth are read from doc values: loading each one's
    # _source (summary._all's unions) was most of a big map's search (sites,
    # 8.5k docs: 1.2-2.2 s against 0.3-0.5 s). Docs on other bodies keep
    # _source, which pairs each `_body_point`'s lat, lon and body.
    text = [
        *([f"summary.{table}.{table.removesuffix('s')}"] if table != "contribution" else []),
        *(
            f"summary.{block}.{parent.removesuffix('s')}"
            for parent in parents
            for block in (parent, "_all")
        ),
    ]
    color_fields = await _color_doc_fields(client, node.search_index, table, color) if color else ()
    on_earth = {
        **body,
        "_source": False,
        "docvalue_fields": [
            GEO_FIELD,
            "summary.contribution.id",
            *(f"{path}.raw" for path in text),
            *(f for f in color_fields if f),
            *(LABEL_DOC_FIELDS if labels is not None else []),
        ],
        "query": {
            "bool": {"filter": [body["query"]], "must_not": [{"exists": {"field": BODY_FIELD}}]}
        },
    }
    elsewhere = {
        **body,
        "query": {"bool": {"filter": [body["query"], {"exists": {"field": BODY_FIELD}}]}},
    }
    total = await _scroll(node, on_earth, collect, full, count)
    total += await _scroll(node, elsewhere, collect, full, count)
    points = points[:MAX_MAP_POINTS]
    if labels is None:
        labels = await _contribution_labels(node, points)
    return _points_result(total, points, total > MAX_MAP_POINTS, labels)


# The extent's `center`: the centroid of the busiest geotile at this zoom
# (about 22.5° across, near the Geospatial filter's 20° default area).
EXTENT_PRECISION = 4


@router.get(
    "/search/{table}/extent",
    response_model=MapExtent,
    response_model_exclude_none=True,
    summary="Map Extent",
)
async def search_extent(
    session: SessionDep,
    node: NodeDep,
    scope: ScopeDep,
    table: str,
    query: str | None = None,
    range_: Annotated[list[str] | None, Query(alias="range")] = None,
    filter_: Annotated[list[str] | None, Query(alias="filter")] = None,
    has: HasQuery = None,
    contribution: int | None = None,
    private_key: str | None = None,
) -> MapExtent:
    """Where a search's positioned docs are on Earth, for the Geospatial
    filter's default area before any of them are fetched: how many there are,
    the `bounds` around them (a geo_bounds aggregation) and the `center` of
    the busiest ~22.5° cell (a geotile grid's top bucket's centroid). One
    request, no hits."""
    if table not in node.geo_tables:
        raise HTTPException(404, f"search table {table!r} has no positions")
    body = build_search_body(
        table=table,
        query=query,
        size=0,
        ranges=_parse_ranges(range_),
        column_filters=_grid_filters(node, table, filter_),
        has=_parse_has(node, table, has),
    )
    await _constrain(session, node, body, query, contribution, private_key, scope)
    body.pop("sort", None)
    body["query"]["bool"]["filter"].append({"exists": {"field": GEO_FIELD}})
    body["aggs"] = {
        "bounds": {"geo_bounds": {"field": GEO_FIELD, "wrap_longitude": True}},
        "busiest": {
            "geotile_grid": {"field": GEO_FIELD, "precision": EXTENT_PRECISION, "size": 1},
            "aggs": {"at": {"geo_centroid": {"field": GEO_FIELD}}},
        },
    }
    try:
        response = await get_opensearch().search(index=node.search_index, body=body)
    except NotFoundError:
        return MapExtent(total=0)
    hits = response["hits"]
    total = hits["total"]["value"] if isinstance(hits["total"], dict) else hits["total"]
    aggs = response.get("aggregations") or {}
    box = (aggs.get("bounds") or {}).get("bounds")
    buckets = (aggs.get("busiest") or {}).get("buckets") or []
    at = (buckets[0].get("at") or {}).get("location") if buckets else None
    return MapExtent(
        total=total,
        bounds=[
            box["top_left"]["lon"],
            box["bottom_right"]["lat"],
            box["bottom_right"]["lon"],
            box["top_left"]["lat"],
        ]
        if box
        else None,
        center=[at["lon"], at["lat"]] if at else None,
    )


def _parent_levels(node, table: str) -> tuple[str, ...]:
    """The hierarchy levels above a table's, below the contribution, top first
    (a MagIC sample's: locations, sites); none for a table off the hierarchy."""
    if table not in node.hierarchy:
        return ()
    above = node.hierarchy[: node.hierarchy.index(table)]
    return tuple(t for t in above if t != "contribution")


def _citation(reference: Any) -> str | None:
    """A contribution's `_reference` as its short citation (as the search
    results label it): its citation, long citation or title, or the text."""
    if isinstance(reference, dict):
        return next((str(reference[k]) for k in CITATION_KEYS if reference.get(k)), None)
    return _first_text(reference)


CITATION_KEYS = ("citation", "long_citation", "title")


def _contribution_label(summary: dict) -> dict:
    """A doc's `summary.contribution` as its map tooltip's lines."""
    return {
        "citation": _citation(summary.get("_reference")),
        "contributor": _first_text(summary.get("_contributor")),
        "timestamp": _first_text(summary.get("timestamp")),
    }


async def _contribution_labels(node, points: list[dict]) -> dict[str, dict]:
    """The map's contributions by id (citation, contributor, date) for their
    points' tooltips. The ids come from a search already constrained to what
    the caller may see, so looking them up by id reveals nothing more."""
    ids = sorted({str(p["id"]) for p in points if p.get("id") is not None})
    if not ids:
        return {}
    labels: dict[str, dict] = {}

    def collect(source: dict) -> None:
        summary = (source.get("summary") or {}).get("contribution") or {}
        if summary.get("id") is not None:
            labels[str(summary["id"])] = _contribution_label(summary)

    await _scroll(
        node,
        {
            "query": {
                "bool": {
                    "filter": [
                        {"term": {"type": "contribution"}},
                        {"terms": {"summary.contribution.id": ids}},
                    ]
                }
            },
            # Doc values: a contribution doc's _source is the biggest of all.
            "_source": False,
            "docvalue_fields": ["summary.contribution.id", *LABEL_DOC_FIELDS],
        },
        collect,
        lambda: False,
        len(ids),
    )
    return labels


# What _contribution_label reads, from _source and from doc values (the
# `_reference` keys _citation tries; a timestamp's doc value is the same
# instant in another format, ...Z for ...+00:00).
LABEL_FIELDS = [
    "summary.contribution._reference",
    "summary.contribution._contributor",
    "summary.contribution.timestamp",
]
LABEL_DOC_FIELDS = [
    *(f"summary.contribution._reference.{key}.raw" for key in CITATION_KEYS),
    "summary.contribution._contributor.raw",
    "summary.contribution.timestamp",
]
# Set once the cluster refuses indices:data/read/scroll/clear (the production
# `fiesta` role): every later clear would be one more refused round trip.
_clear_scroll_refused = False


def _geo_value(value: Any) -> dict | None:
    """A geo_point doc value ("lat, lon", or {lat, lon}) as {lat, lon}. Doc
    values are quantized (~5 mm); 6 decimals give back any position stored
    to 6 places or fewer."""
    if isinstance(value, str):
        lat, _, lon = value.partition(",")
    elif isinstance(value, dict):
        lat, lon = value.get("lat"), value.get("lon")
    else:
        return None
    lat, lon = _to_float(lat), _to_float(lon)
    return None if lat is None or lon is None else {"lat": round(lat, 6), "lon": round(lon, 6)}


def _hit_source(hit: dict) -> dict:
    """A hit's `_source`, or (a search with `_source: false`) its doc values
    shaped as the _source paths they stand for: `.raw` dropped, a single
    value unwrapped, `_geo_point` a list of {lat, lon}."""
    if "_source" in hit:
        return hit["_source"]
    source: dict = {}
    for name, values in (hit.get("fields") or {}).items():
        path = name.removesuffix(".raw")
        value: Any = values[0] if len(values) == 1 else values
        if path == GEO_FIELD:
            value = [point for v in values if (point := _geo_value(v))]
        *parents, leaf = path.split(".")
        at = source
        for key in parents:
            at = at.setdefault(key, {})
        at[leaf] = value
    return source


async def _scroll(node, body: dict, collect, full, total: int | None = None) -> int:
    """Pass every hit's `_source` (_hit_source) of a search to `collect`, a page of
    MAP_PAGE_SIZE at a time, until there are none left or `full()`; returns
    the search's total. One the caller counted (`total`) to fit one page is
    a plain search, with no scroll context to open and clear."""
    global _clear_scroll_refused
    body["size"] = MAP_PAGE_SIZE
    body["sort"] = ["_doc"]
    body.pop("from", None)
    client = get_opensearch()
    if total is not None and total <= MAP_PAGE_SIZE:
        try:
            response = await client.search(
                index=node.search_index, body={**body, "track_total_hits": True}
            )
        except NotFoundError:
            return 0
        hits = response["hits"]
        found = hits["total"]["value"] if isinstance(hits["total"], dict) else hits["total"]
        if found <= MAP_PAGE_SIZE:
            if not full():
                for hit in hits["hits"]:
                    collect(_hit_source(hit))
            return found
        # Grew past one page since it was counted: scroll it from the start.
    try:
        response = await client.search(index=node.search_index, body=body, scroll="1m")
    except NotFoundError:
        return 0
    hits = response["hits"]
    total = hits["total"]["value"] if isinstance(hits["total"], dict) else hits["total"]
    scroll_id = response.get("_scroll_id")
    try:
        while hits["hits"] and not full():
            for hit in hits["hits"]:
                collect(_hit_source(hit))
            if len(hits["hits"]) < MAP_PAGE_SIZE:
                break
            response = await client.scroll(scroll_id=scroll_id, scroll="1m")
            scroll_id = response.get("_scroll_id", scroll_id)
            hits = response["hits"]
    finally:
        # Best effort: the production `fiesta` role may not clear scrolls
        # (indices:data/read/scroll/clear), and the context expires in 1m anyway.
        if scroll_id and not _clear_scroll_refused:
            try:
                await client.clear_scroll(scroll_id=scroll_id, ignore=(404,))
            except AuthorizationException:
                _clear_scroll_refused = True
                logger.warning("scroll clear refused; scrolls now expire on their own (1m)")
            except TransportError as exc:
                logger.warning("could not clear the search scroll: %s", exc)
    return total


# Rows of values a plot fetches at most; past it `truncated` is set.
MAX_VALUE_ROWS = 50_000


def _value_field(field: str) -> str:
    """A `values` field: a path in a doc's summary, never a private one."""
    parts = field.split(".")
    if len(parts) < 3 or parts[0] != "summary" or any(p.startswith("_private") for p in parts):
        raise HTTPException(422, f"field must be summary.<block>.<name>, got {field!r}")
    return field


def _get_path(source: dict, field: str) -> Any:
    value: Any = source
    for part in field.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    if isinstance(value, list):
        value = value[0] if value else None
    return value if isinstance(value, (int, float, str)) else None


@router.get("/search/{table}/values", response_model=SearchValues, summary="Field Values")
async def search_values(
    session: SessionDep,
    node: NodeDep,
    scope: ScopeDep,
    table: str,
    field: Annotated[list[str], Query(min_length=1, max_length=50)],
    query: str | None = None,
    range_: Annotated[list[str] | None, Query(alias="range")] = None,
    bbox: str | None = None,
    plate: PlateQuery = None,
    filter_: Annotated[list[str] | None, Query(alias="filter")] = None,
    has: HasQuery = None,
    contribution: int | None = None,
    private_key: str | None = None,
) -> SearchValues:
    """Some summary fields of every doc matching a search, as rows of values
    (one per doc, in `field` order), for plots of many docs; `filter` and
    `has` as the search's, so a view of a level's records plots its matches."""
    if table not in _level_tables(node):
        raise HTTPException(404, f"unknown search table {table!r}")
    fields = [_value_field(f) for f in field]
    body = build_search_body(
        table=table,
        query=query,
        size=MAP_PAGE_SIZE,
        ranges=_parse_ranges(range_),
        bbox=_parse_bbox(bbox),
        plates=parse_plates(plate),
        column_filters=_grid_filters(node, table, filter_),
        has=_parse_has(node, table, has),
    )
    await _constrain(session, node, body, query, contribution, private_key, scope)
    body["_source"] = fields
    rows: list[list] = []
    total = await _scroll(
        node,
        body,
        lambda source: rows.append([_get_path(source, f) for f in fields]),
        lambda: len(rows) >= MAX_VALUE_ROWS,
    )
    return SearchValues(
        total=total, fields=fields, rows=rows[:MAX_VALUE_ROWS], truncated=total > MAX_VALUE_ROWS
    )


# A doc's least value above zero (+infinity without one, which `min` ignores
# beside any finite value).
POSITIVE_MIN_SCRIPT = (
    "double m = Double.POSITIVE_INFINITY;"
    " for (def v : doc[params.field]) { if (v > 0 && v < m) { m = v; } }"
    " return m;"
)


def histogram_edges(lo: float, hi: float, bins: int, log: bool) -> list[float]:
    """`bins` + 1 equal-width bin edges from `lo` to `hi` (equal in log10
    space with `log`; `lo` must then be above zero). One value is one bin."""
    if hi <= lo:
        return [lo, hi]
    a, b = (math.log10(lo), math.log10(hi)) if log else (lo, hi)
    width = (b - a) / bins
    edges = [a + i * width for i in range(bins + 1)]
    if log:
        edges = [10**e for e in edges]
    # Exact ends, so float rounding never drops the min or the max.
    edges[0], edges[-1] = lo, hi
    return edges


def auto_bins(values: int) -> int:
    """A histogram's bin count for `values` values when the caller names none:
    the Rice rule (2·n^⅓), between 10 and 100."""
    return min(100, max(10, math.ceil(2 * max(values, 1) ** (1 / 3))))


@router.get("/search/{table}/histogram", response_model=SearchHistogram, summary="Field Histogram")
async def search_histogram(
    session: SessionDep,
    node: NodeDep,
    scope: ScopeDep,
    table: str,
    field: str,
    bins: int | None = Query(None, ge=1, le=200),
    log: bool = False,
    query: str | None = None,
    range_: Annotated[list[str] | None, Query(alias="range")] = None,
    bbox: str | None = None,
    plate: PlateQuery = None,
    filter_: Annotated[list[str] | None, Query(alias="filter")] = None,
    has: HasQuery = None,
    contribution: int | None = None,
    private_key: str | None = None,
) -> SearchHistogram:
    """A numeric summary field's distribution over the docs matching a search
    (the filter modal's range histogram; the caller leaves the field's own
    range out of `range`). `log` bins in log10 space over the values above
    zero, and falls back to linear bins when there are none. Without `bins`
    the count follows how many values there are (auto_bins). A bin counts
    the docs with a value in it; an interval's (summary._interval.<name>.range)
    the docs any of whose intervals overlaps it, as its range filter matches
    them (a 10 ± 5 Ma age in every bin from 0 to 20 Ma, not only at its ends
    and best estimate). `counted` is how many docs have a value, each once."""
    if table not in _level_tables(node):
        raise HTTPException(404, f"unknown search table {table!r}")
    path = _value_field(field)
    interval_range: str | None = None
    if path.startswith("summary._interval.") and path.endswith(".range"):
        # An interval's ranges have no stats: its ends' and best estimates'
        # give the extent; the bins count the ranges that overlap them.
        interval_range = path
        path = path.removesuffix(".range") + ".values"
    body = build_search_body(
        table=table,
        query=query,
        size=0,
        ranges=_parse_ranges(range_),
        bbox=_parse_bbox(bbox),
        plates=parse_plates(plate),
        column_filters=_grid_filters(node, table, filter_),
        has=_parse_has(node, table, has),
    )
    await _constrain(session, node, body, query, contribution, private_key, scope)
    body.pop("sort", None)
    date = path in DATE_FIELDS
    body["aggs"] = {
        "all": {"stats": {"field": path}},
        # Docs with a value, each once (a doc counts in every bin it has a
        # value in, so the bins' sum can pass the docs').
        "has": {"filter": {"exists": {"field": path}}},
    }
    if not date:
        # The least value above zero of the docs with one: of each doc's
        # values only those above zero (a multi-valued field, summary._num,
        # can hold negatives beside them). A date has no log scale.
        body["aggs"]["positive"] = {
            "filter": {"range": {path: {"gt": 0}}},
            "aggs": {
                "s": {
                    "min": {
                        "script": {
                            "source": POSITIVE_MIN_SCRIPT,
                            "params": {"field": path},
                        }
                    }
                }
            },
        }
    client = get_opensearch()
    try:
        response = await client.search(index=node.search_index, body=body)
    except NotFoundError:
        return SearchHistogram(
            total=0, counted=0, min=None, max=None, positive_min=None, log=False, bins=[]
        )
    except TransportError as exc:
        # A text field (row values are strings): stats need a numeric mapping.
        raise HTTPException(422, f"{field!r} is not a numeric field") from exc
    hits = response["hits"]
    total = hits["total"]["value"] if isinstance(hits["total"], dict) else hits["total"]
    stats = response["aggregations"]["all"]
    lo, hi = stats.get("min"), stats.get("max")
    counted = int((response["aggregations"].get("has") or {}).get("doc_count") or 0)
    positive = response["aggregations"].get("positive")
    positive_min = positive["s"].get("value") if positive else None
    if positive_min is not None and not (0 < positive_min < math.inf):
        positive_min = None
    if lo is None or hi is None:
        return SearchHistogram(
            total=total, counted=0, min=None, max=None, positive_min=None, log=False, bins=[]
        )
    use_log = log and positive_min is not None and hi > 0
    if bins is None:
        bins = auto_bins(int(stats.get("count") or total))
    edges = histogram_edges(positive_min if use_log else lo, hi, bins, use_log)
    # Each bin holds [from, to); the last is open above so it keeps the max.
    ranges = [
        {"from": edges[i], "to": edges[i + 1]} if i < len(edges) - 2 else {"from": edges[i]}
        for i in range(len(edges) - 1)
    ]
    if interval_range:
        # A range field has no range aggregation: a filter per bin, the
        # range query its filter uses (intersects), in bin order.
        bounds = [{"gte": r["from"], **({"lt": r["to"]} if "to" in r else {})} for r in ranges]
        overlaps = [{"range": {interval_range: b}} for b in bounds]
        body["aggs"] = {"bins": {"filters": {"filters": overlaps}}}
    else:
        body["aggs"] = {"bins": {"range": {"field": path, "ranges": ranges}}}
    response = await client.search(index=node.search_index, body=body)
    buckets = response["aggregations"]["bins"]["buckets"]
    out = [
        HistogramBin(lo=edges[i], hi=edges[i + 1], count=b["doc_count"])
        for i, b in enumerate(buckets)
    ]
    return SearchHistogram(
        total=total,
        counted=counted,
        min=lo,
        max=hi,
        positive_min=positive_min,
        log=use_log,
        bins=out,
    )


@router.get("/search/{table}/numbers", response_model=NumberColumns, summary="Number Columns")
async def search_numbers(
    session: SessionDep,
    node: NodeDep,
    scope: ScopeDep,
    table: str,
    query: str | None = None,
    range_: Annotated[list[str] | None, Query(alias="range")] = None,
    bbox: str | None = None,
    plate: PlateQuery = None,
    filter_: Annotated[list[str] | None, Query(alias="filter")] = None,
    has: HasQuery = None,
    contribution: int | None = None,
    private_key: str | None = None,
) -> NumberColumns:
    """A level's number columns (`summary._num.<column>`) with how many of
    the docs matching a search have a value of each: the numeric filter's
    column picker. One request, an `exists` filter per column."""
    if table not in _level_tables(node):
        raise HTTPException(404, f"unknown search table {table!r}")
    columns = node.number_columns(_records_table(node, table))
    body = build_search_body(
        table=table,
        query=query,
        size=0,
        ranges=_parse_ranges(range_),
        bbox=_parse_bbox(bbox),
        plates=parse_plates(plate),
        column_filters=_grid_filters(node, table, filter_),
        has=_parse_has(node, table, has),
    )
    await _constrain(session, node, body, query, contribution, private_key, scope)
    body.pop("sort", None)
    if not columns:
        return NumberColumns(total=0, columns={})
    body["aggs"] = {
        "columns": {
            "filters": {"filters": {c: {"exists": {"field": f"summary._num.{c}"}} for c in columns}}
        }
    }
    try:
        response = await get_opensearch().search(index=node.search_index, body=body)
    except NotFoundError:
        return NumberColumns(total=0, columns=dict.fromkeys(columns, 0))
    hits = response["hits"]
    total = hits["total"]["value"] if isinstance(hits["total"], dict) else hits["total"]
    buckets = response["aggregations"]["columns"]["buckets"]
    return NumberColumns(
        total=total, columns={c: buckets.get(c, {}).get("doc_count", 0) for c in columns}
    )


@router.get("/search/{table}/has", response_model=HasColumns, summary="Data Availability Counts")
async def search_has(
    session: SessionDep,
    node: NodeDep,
    table: str,
    of: str,
    query: str | None = None,
    range_: Annotated[list[str] | None, Query(alias="range")] = None,
    bbox: str | None = None,
    plate: PlateQuery = None,
    filter_: Annotated[list[str] | None, Query(alias="filter")] = None,
    has: HasQuery = None,
    contribution: int | None = None,
    private_key: str | None = None,
) -> HasColumns:
    """The with/without data filter's counts for one of a level's tables
    (`of`, see NodeConfig.exists_tables): how many of the docs matching a
    search have that table (`with_table`) and how many have a value in each
    of its columns (`columns`, data-model order, zero included); those
    without a column are `with_table` less its count. The caller leaves the
    table's own `has` entries out. One request: a filter and a terms
    aggregation on `summary._has.<of>`."""
    if table not in _level_tables(node):
        raise HTTPException(404, f"unknown search table {table!r}")
    records = _records_table(node, table)
    if of not in node.exists_tables(records):
        raise HTTPException(
            422, f"of must be one of {node.exists_tables(records)} for {table!r}, got {of!r}"
        )
    columns = node.exists_columns(of, records)
    body = build_search_body(
        table=table,
        query=query,
        size=0,
        ranges=_parse_ranges(range_),
        bbox=_parse_bbox(bbox),
        plates=parse_plates(plate),
        column_filters=_grid_filters(node, table, filter_),
        has=_parse_has(node, table, has),
    )
    await _constrain(session, node, body, query, contribution, private_key)
    body.pop("sort", None)
    field = f"{HAS_FIELD}.{of}"
    body["aggs"] = {
        "with_table": {"filter": {"exists": {"field": field}}},
        "columns": {"terms": {"field": field, "size": max(len(columns), 1), "include": columns}},
    }
    try:
        response = await get_opensearch().search(index=node.search_index, body=body)
    except NotFoundError:
        return HasColumns(total=0, with_table=0, columns=dict.fromkeys(columns, 0))
    hits = response["hits"]
    total = hits["total"]["value"] if isinstance(hits["total"], dict) else hits["total"]
    aggs = response["aggregations"]
    counts = {b["key"]: b["doc_count"] for b in aggs["columns"]["buckets"]}
    return HasColumns(
        total=total,
        with_table=aggs["with_table"]["doc_count"],
        columns={c: counts.get(c, 0) for c in columns},
    )


def _filter_count_clause(node, table: str, key: str) -> dict:
    """The docs a sidebar filter can match, as an OpenSearch filter: `geo`
    (positioned, the Geospatial area), `bbox` (on summary._all._geo_point),
    `numeric` (any number column), `exists` (any table the docs record),
    `facet:<column>` (a facet's column) or `range:<path>` (a range filter's
    field, or a number column's `summary._num.<column>`). 422 otherwise."""
    kind, _, field = key.partition(":")
    if kind == "geo" and not field:
        return POSITIONED
    if kind == "bbox" and not field:
        return {"exists": {"field": GEO_FIELD}}
    if kind == "numeric" and not field:
        paths = [f"summary._num.{c}" for c in node.number_columns(_records_table(node, table))]
    elif kind == "exists" and not field:
        paths = [f"{HAS_FIELD}.{t}" for t in node.exists_tables(_records_table(node, table))]
    elif kind == "facet" and field:
        _facet_names(node, table, False, [field])
        paths = [facet_path(field)]
    elif kind == "range" and field:
        configured = {f.field for f in node.search.filters if f.type == "range"}
        numbers = {f"summary._num.{c}" for c in node.number_columns(_records_table(node, table))}
        if field not in configured | numbers:
            raise HTTPException(
                422, f"range must be a range filter or number column, got {field!r}"
            )
        paths = [field]
    else:
        raise HTTPException(
            422,
            "count must be geo, bbox, numeric, exists, facet:<column> or range:<path>,"
            f" got {key!r}",
        )
    if not paths:
        return {"match_none": {}}
    return {
        "bool": {"should": [{"exists": {"field": p}} for p in paths], "minimum_should_match": 1}
    }


@router.get("/search/{table}/filters", response_model=FilterCounts, summary="Filter Counts")
async def search_filter_counts(
    session: SessionDep,
    node: NodeDep,
    scope: ScopeDep,
    table: str,
    count: Annotated[list[str], Query()],
    query: str | None = None,
    range_: Annotated[list[str] | None, Query(alias="range")] = None,
    bbox: str | None = None,
    plate: PlateQuery = None,
    filter_: Annotated[list[str] | None, Query(alias="filter")] = None,
    has: HasQuery = None,
    contribution: int | None = None,
    private_key: str | None = None,
) -> FilterCounts:
    """The sidebar filters' counts: of the docs matching a search, how many
    have a value for each filter (`count=<key>`, see _filter_count_clause),
    so a filter shows the most records it can match and is hidden at zero.
    `text:*` counts each of the level's text columns (`facet:<column>`) and
    `numeric:*` each number column (`range:summary._num.<column>`): the
    `text` and `numeric` filters' entries, one per column, whose list this
    gives too. One request, a `filters` aggregation."""
    if table not in _level_tables(node):
        raise HTTPException(404, f"unknown search table {table!r}")
    expanded: list[str] = []
    for key in count:
        if key == "text:*":
            expanded += [f"facet:{c}" for c in node.text_columns(_records_table(node, table))]
        elif key == "numeric:*":
            # Not the position columns: the Geospatial filter is theirs.
            expanded += [
                f"range:summary._num.{c}"
                for c in node.number_columns(_records_table(node, table))
                if c not in POSITION_COLUMNS
            ]
        else:
            expanded.append(key)
    keys = list(dict.fromkeys(expanded))
    clauses = {key: _filter_count_clause(node, table, key) for key in keys}
    body = build_search_body(
        table=table,
        query=query,
        size=0,
        ranges=_parse_ranges(range_),
        bbox=_parse_bbox(bbox),
        plates=parse_plates(plate),
        column_filters=_grid_filters(node, table, filter_),
        has=_parse_has(node, table, has),
    )
    await _constrain(session, node, body, query, contribution, private_key, scope)
    body.pop("sort", None)
    body["aggs"] = {"filters": {"filters": {"filters": clauses}}}
    try:
        response = await get_opensearch().search(index=node.search_index, body=body)
    except NotFoundError:
        return FilterCounts(total=0, counts=dict.fromkeys(keys, 0))
    hits = response["hits"]
    total = hits["total"]["value"] if isinstance(hits["total"], dict) else hits["total"]
    buckets = response["aggregations"]["filters"]["buckets"]
    return FilterCounts(
        total=total, counts={key: buckets.get(key, {}).get("doc_count", 0) for key in keys}
    )


async def _get_visible_contribution(
    session, node, contribution_id: int, private_key: str | None
) -> Contribution:
    contribution = await session.get(Contribution, contribution_id)
    if (
        contribution is None
        or contribution.deleted_at is not None
        or contribution.node != node.node.slug
    ):
        raise HTTPException(404, f"contribution {contribution_id} not found")
    if not contribution.is_activated:
        try:
            supplied = uuid_mod.UUID(private_key) if private_key else None
        except ValueError:
            supplied = None
        if supplied != contribution.private_key:
            raise HTTPException(404, f"contribution {contribution_id} not found")
    return contribution


@router.get("/contributions/{contribution_id}")
async def get_contribution(
    session: SessionDep, node: NodeDep, contribution_id: int, private_key: str | None = None
) -> dict:
    """The summary document of one contribution: its contribution block (version, contributor,
    reference, timestamps) and the summary of each level. A private contribution needs its
    `private_key`."""
    contribution = await _get_visible_contribution(session, node, contribution_id, private_key)
    doc = await _contribution_doc(node, contribution)
    # The stored canonical file and its archival checksum. What /download
    # serves differs (fiesta.domain.download); /download/info has its checksum.
    try:
        stored = await downloads.locate(session, node, contribution)
    except HTTPException:
        return doc
    return {**doc, "file": {"name": stored.name, "size": stored.size, "sha256": stored.sha256}}


@router.get("/contributions/{contribution_id}/jsonld", summary="Get Contribution JSON-LD")
async def get_contribution_jsonld(
    request: Request,
    session: SessionDep,
    node: NodeDep,
    contribution_id: int,
    private_key: str | None = None,
) -> JSONResponse:
    """The contribution as a schema.org Dataset (JSON-LD, Science-on-Schema.org),
    as its landing page publishes it (fiesta.domain.jsonld)."""
    contribution = await _get_visible_contribution(session, node, contribution_id, private_key)
    doc = await _contribution_doc(node, contribution)
    return JSONResponse(
        contribution_dataset(request, node, contribution, doc), media_type="application/ld+json"
    )


def contribution_dataset(request: Request, node, contribution: Contribution, doc: dict) -> dict:
    """The contribution's schema.org Dataset with its public URLs: the
    landing page on the canonical site, the download on the public API."""
    catalog = catalog_url(node)
    download = None
    if contribution.filename and contribution.is_activated:
        download = f"{api_base(request)}/{node.node.slug}/contributions/{contribution.id}/download"
    return contribution_jsonld(
        node,
        doc,
        landing_url=f"{catalog}/{contribution.id}",
        catalog_url=catalog,
        download_url=download,
    )


async def _contribution_doc(node, contribution: Contribution) -> dict:
    """The contribution's search document (its visibility already checked)."""
    body = build_search_body(table="contribution", query=f'id:"{contribution.id}"', size=1)
    # Bypass the activation filter — visibility was already checked above.
    _drop_workflow_filters(body)
    try:
        response = await get_opensearch().search(index=node.search_index, body=body)
        hits = response["hits"]["hits"]
    except NotFoundError:
        hits = []
    if hits:
        return hits[0]["_source"]
    raise HTTPException(404, f"contribution {contribution.id} is not indexed yet")


@router.get("/contributions/{contribution_id}/versions", summary="List Versions")
async def get_versions(
    session: SessionDep, node: NodeDep, contribution_id: int, private_key: str | None = None
) -> list[dict]:
    """The contribution's versions, oldest first: every published version, plus this one."""
    contribution = await _get_visible_contribution(session, node, contribution_id, private_key)
    return await versions(session, contribution)


@router.get("/contributions/{contribution_id}/rows", summary="Row Statistics")
async def get_row_stats(
    session: SessionDep, node: NodeDep, contribution_id: int, private_key: str | None = None
) -> dict:
    """Per table, the rows the current revision's validation flagged and the
    rows that differ from the previous published version."""
    contribution = await _get_visible_contribution(session, node, contribution_id, private_key)
    return await row_stats(session, node, contribution)


@router.get("/contributions/{contribution_id}/tables/{table}")
async def get_table_page(
    session: SessionDep,
    node: NodeDep,
    contribution_id: int,
    table: str,
    private_key: str | None = None,
    sort: str | None = None,
    size: int = Query(100, ge=1, le=1000),
    from_: int = Query(0, ge=0, alias="from"),
) -> dict:
    """One page of a data-model table of the contribution's file, in file
    order or sorted (`sort=<column>:asc|desc`) over the whole table, each row
    with its validation issues per cell (the modal's level tabs)."""
    contribution = await _get_visible_contribution(session, node, contribution_id, private_key)
    if not contribution.filename:
        raise HTTPException(404, "this contribution has no file")
    # A file without the table (an older data model's names) has no rows.
    if table not in node.load_data_model(node.data_model.latest)["tables"]:
        raise HTTPException(404, f"{table!r} is not a table of the data model")
    parsed_sort = None
    if sort:
        column, _, order = sort.rpartition(":")
        if not column or order not in ("asc", "desc"):
            raise HTTPException(422, "sort must be <column>:asc|desc")
        parsed_sort = (column, order)
    return await table_page(
        session, node, contribution, table, sort=parsed_sort, offset=from_, size=size
    )


@router.get("/contributions/{contribution_id}/tables/{table}/locate", summary="Locate Row In Table")
async def locate_table_row(
    session: SessionDep,
    node: NodeDep,
    contribution_id: int,
    table: str,
    values: str,
    private_key: str | None = None,
) -> dict:
    """Where a search doc's row sits in the contribution's file's table:
    `values` is the row as a JSON object; `row` is the first matching row's
    1-based position (as the table pages number it), or null."""
    contribution = await _get_visible_contribution(session, node, contribution_id, private_key)
    if not contribution.filename:
        raise HTTPException(404, "this contribution has no file")
    if table not in node.load_data_model(node.data_model.latest)["tables"]:
        raise HTTPException(404, f"{table!r} is not a table of the data model")
    try:
        parsed = json.loads(values)
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        raise HTTPException(422, "values must be a JSON object")
    return {"row": await locate_row(node, contribution, table, parsed)}


@router.get("/contributions/{contribution_id}/rows/{row_id}", summary="Resolve Row Link")
async def locate_contribution_row(
    session: SessionDep,
    node: NodeDep,
    contribution_id: int,
    row_id: int,
    private_key: str | None = None,
) -> dict:
    """Where a persistent row link (`/<node>/<contribution>.<row_id>`) points:
    the table holding the file's row with that `row_id`, and the row's 1-based
    position in it (as the table pages number it)."""
    contribution = await _get_visible_contribution(session, node, contribution_id, private_key)
    if not contribution.filename:
        raise HTTPException(404, "this contribution has no file")
    found = await locate_row_id(node, contribution, row_id)
    if found is None:
        raise HTTPException(404, f"no row {row_id} in contribution {contribution_id}")
    table, row = found
    return {"table": table, "row": row}


@router.get("/contributions/{contribution_id}/download")
async def download_contribution(
    session: SessionDep,
    node: NodeDep,
    contribution_id: int,
    private_key: str | None = None,
    compress: downloads.Compression | None = None,
    original: bool = False,
) -> Response:
    """The contribution's file as a `text/plain` attachment, prepared for download, or byte for
    byte as stored with `original`. `compress` gzips or zips it. A private contribution needs
    its `private_key`."""
    contribution = await _get_visible_contribution(session, node, contribution_id, private_key)
    if not contribution.filename:
        raise HTTPException(404, "this contribution has no file")
    served = await downloads.served_file(session, node, contribution, original=original)
    return downloads.file_response(served, compress)


@router.get("/contributions/{contribution_id}/download/info", summary="Download Details")
async def download_info(
    session: SessionDep, node: NodeDep, contribution_id: int, private_key: str | None = None
) -> dict:
    """What the download serves, without the bytes: its name, size and SHA-256, and those of the
    file as stored."""
    contribution = await _get_visible_contribution(session, node, contribution_id, private_key)
    if not contribution.filename:
        raise HTTPException(404, "this contribution has no file")
    stored = await downloads.locate(session, node, contribution)
    served = downloads.serve(node, stored, await downloads.read(node, stored))
    return downloads.file_info(served, stored)


# ---- Download Results ------------------------------------------------------------

# Rows a rows download holds at most (every table together); past it the file
# stops after a whole record and X-Download-Truncated says so.
MAX_DOWNLOAD_ROWS = 200_000
# Contribution files a files download zips at most, in the search's order, and
# their total size (uncompressed text) past which it stops.
MAX_DOWNLOAD_FILES = 100
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024
THIS_STUDY = re.compile(r"this study", re.IGNORECASE)


def _this_study(row: dict[str, str], source: dict) -> dict[str, str]:
    """A row's `citations` with "This study" replaced by its contribution's
    reference, as legacy Download Rows did: the rows leave their contribution."""
    citations = row.get("citations", "")
    if "this study" not in citations.lower():
        return row
    block = (source.get("summary") or {}).get("contribution") or {}
    reference = block.get("reference") or (block.get("_reference") or {}).get("citation")
    if not reference:
        return row
    return {**row, "citations": THIS_STUDY.sub(str(reference), citations)}


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return ":".join(str(v) for v in value)
    return str(value)


@router.get("/search/{table}/download", summary="Download Search Results")
async def download_results(
    session: SessionDep,
    node: NodeDep,
    scope: ScopeDep,
    table: str,
    # The levels whose rows the file holds (a table each); not with `files`.
    tables: Annotated[list[str] | None, Query()] = None,
    format_: Literal["txt", "json"] = Query("txt", alias="format"),
    # The matching contributions' files, zipped, instead of rows.
    files: bool = False,
    query: str | None = None,
    range_: Annotated[list[str] | None, Query(alias="range")] = None,
    bbox: str | None = None,
    plate: PlateQuery = None,
    sort: str | None = None,
    filter_: Annotated[list[str] | None, Query(alias="filter")] = None,
    has: HasQuery = None,
) -> Response:
    """The search page's Download Results: the rows of the chosen levels that
    match the search, a table each, in the node's text format or as JSON; or,
    with `files`, the matching contributions' files in a zip. Each level is
    searched as its level tab counts it (the query, the area where it has
    positions, the with/without data entries on its tables); `table`, the open
    level, also takes the ranges, column filters and sort."""
    levels = {lvl.table for lvl in node.search.levels}
    if table not in levels:
        raise HTTPException(404, f"unknown search table {table!r}")

    def level_body(target: str, size: int) -> dict:
        own = target == table
        exists = set(node.exists_tables(target))
        return build_search_body(
            table=target,
            query=query,
            size=size,
            from_=0,
            ranges=_parse_ranges(range_) if own else None,
            bbox=_parse_bbox(bbox) if target in node.geo_tables else None,
            plates=parse_plates(plate) if target in node.geo_tables else (),
            sort=_grid_sort(node, target, sort) if own else None,
            column_filters=_grid_filters(node, target, filter_) if own else [],
            has=_parse_has(
                node,
                target,
                [h for h in has or [] if h.removeprefix("!").partition(":")[0] in exists],
            ),
        )

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    if files:
        return await _download_files(session, node, scope, query, level_body, format_, stamp)

    wanted = list(dict.fromkeys(t for t in tables or [] if t != "contribution"))
    if not wanted or any(t not in levels for t in wanted):
        raise HTTPException(
            422, f"tables must name search levels below the contribution, got {tables!r}"
        )
    out: dict[str, list[dict[str, str]]] = {
        "contribution": [
            {
                "data_model_version": node.data_model.latest,
                "description": f"Downloaded from {node.node.key} at {stamp}.",
            }
        ]
    }
    n_rows = 0
    for target in wanted:
        body = level_body(target, MAP_PAGE_SIZE)
        await _constrain(session, node, body, query, None, None, scope)
        body["_source"] = [
            "rows",
            "summary.contribution.reference",
            "summary.contribution._reference.citation",
        ]
        rows = out.setdefault(target, [])

        def collect(source: dict, rows=rows) -> None:
            nonlocal n_rows
            for row in source.get("rows") or []:
                rows.append(_this_study({k: _cell(v) for k, v in row.items()}, source))
                n_rows += 1

        await _scroll(node, body, collect, lambda: n_rows >= MAX_DOWNLOAD_ROWS)
        if n_rows >= MAX_DOWNLOAD_ROWS:
            break
    if not any(out.get(t) for t in wanted):
        raise HTTPException(404, "no rows match this search")
    name = f"{node.node.key} Download - {stamp}.{format_}"
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    if n_rows >= MAX_DOWNLOAD_ROWS:
        headers["X-Download-Truncated"] = f"the first {n_rows} rows"
    if format_ == "json":
        return Response(json.dumps(out), media_type="application/json", headers=headers)
    model = node.load_data_model(node.data_model.latest)
    text = export_text(ParsedContribution(tables=out), model)
    return Response(text, media_type="text/plain; charset=utf-8", headers=headers)


async def _download_files(session, node, scope, query, level_body, format_, stamp) -> Response:
    """Download Results' contribution files: the first MAX_DOWNLOAD_FILES
    matches in the search's order, each `<id>/<slug>_contribution_<id>.<txt|json>`
    in one zip, laid out as the v1 API's archives are, and SHA256SUMS of the
    members last. Each file is prepared as a single download is
    (fiesta.domain.download: BOM, separators, the contribution's metadata)."""
    body = level_body("contribution", MAX_DOWNLOAD_FILES)
    await _constrain(session, node, body, query, None, None, scope)
    body["_source"] = ["summary.contribution.id"]
    try:
        response = await get_opensearch().search(index=node.search_index, body=body)
    except NotFoundError:
        response = {"hits": {"total": {"value": 0}, "hits": []}}
    hits = response["hits"]
    total = hits["total"]["value"] if isinstance(hits["total"], dict) else hits["total"]
    ids = [h["_source"]["summary"]["contribution"]["id"] for h in hits["hits"]]
    # The search was constrained to what the caller may see; these only drop
    # a contribution deleted since it was indexed.
    found = {
        c.id: c
        for c in (await session.scalars(select(Contribution).where(Contribution.id.in_(ids))))
        if c.node == node.node.slug and c.deleted_at is None
    }
    buffer = io.BytesIO()
    added = size = 0
    sums: list[tuple[str, str]] = []
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for contribution_id in ids:
            contribution = found.get(contribution_id)
            if contribution is None:
                continue
            try:
                served = await downloads.served_file(session, node, contribution)
            except HTTPException:
                continue
            if not served.data:
                continue
            size += len(served.data)
            if added and size > MAX_DOWNLOAD_BYTES:
                break
            stem = f"{contribution.id}/{node.node.slug}_contribution_{contribution.id}"
            if format_ == "json":
                try:
                    tables = parse_text(served.data.decode("utf-8", errors="replace")).tables
                except ParseError:
                    continue
                path, content = f"{stem}.json", json.dumps(tables, indent=2).encode()
            else:
                path, content = f"{stem}.txt", served.data
            zf.writestr(path, content)
            sums.append((path, downloads.sha256(content)))
            added += 1
        if sums:
            zf.writestr(downloads.SUMS_NAME, downloads.sums(sums))
    if not added:
        raise HTTPException(404, "no matching contribution has a file")
    name = f"{node.node.key} Download - {stamp}.zip"
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    if added < total:
        headers["X-Download-Truncated"] = f"{added} of {total} contributions"
    return Response(buffer.getvalue(), media_type="application/zip", headers=headers)
