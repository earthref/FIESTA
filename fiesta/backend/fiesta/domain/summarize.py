"""Summarization: explode one contribution into denormalized search documents.

For a node with hierarchy [contribution, A, B, ...] this produces:

- one `contribution` doc: the contribution row, per-level `_n_results`
  counts, and a cross-level `summary._all` union of facetable values and
  every distinct `_geo_point` of its records (capped), so a geospatial filter
  matches it when any part of it is inside;
- one doc per named record of each hierarchy level below `contribution` (as
  the legacy docs): a level's rows sharing a name (its key column, "site" for
  sites) are one doc, with the shared `summary.contribution` block, the rows
  merged under `summary.<level>` (each column's first value) plus
  `_n_results` (how many rows, the level's `count_field`), the raw rows in
  `rows`, and per-doc `_all` values (with the geography, the node YAML's
  `search.geography` columns, of the records above it that it names),
  including its `_geo_point`: every
  distinct lat/lon of its rows and, for an area (a table with a box), of the
  rows below it that name it (a location's sites' and samples'), one point
  or a list (capped); without any, its box's centre or its nearest
  ancestor's position (a specimen's sample's, found by the `sample` column),
  so every level narrows under the same filter. A row without a name is a
  doc of its own.

Every doc also has `summary._num`: per data-model number column (Number,
Integer) the sorted distinct values of its rows as numbers (the
contribution's: every level's), capped at MAX_ALL_VALUES but always keeping
the least and greatest, for range filters and histograms (`summary.<level>`
and `_all` hold text). Columns a `search.unit_conversions` entry names are
in its base unit (ages in years BP by their age_unit); values that are not
numbers are left out.

A node whose unit conversion has an `interval` (MagIC's ages) also gives
every doc `summary._interval.<name>`: each row's interval in the base unit
(age_low..age_high, else age +/- 2 sigma, else the age; a side without either
open; a sigma window stops at the present; rows of `interval.tables` only,
when set) as a `double_range` list, merged and capped at MAX_INTERVALS, so a range
filter matches a doc when any row overlaps it; with `values` (every end and
best estimate) for its histogram, `min`/`max` (the span of best estimates and
stated bounds, without the sigma windows: what the tile shows; sigmas are
never combined across rows, which are not replicates), `mid` (the median best
estimate, to sort and color by), `n`, `open_low`/`open_high`, and with one
row its converted columns as `detail`. A record's are its own rows' and the
rows of tables outside the hierarchy that name it as their most specific
record (an ages row), else those of the records below it (a location's
sites'); the contribution's every row's.

Every doc also has `summary._has`: per table, the sorted names of its
data-model columns (those the with/without data filter lists, see
`NodeConfig.exists_columns`) with a value in any of the doc's rows, as
keywords. The contribution doc's covers every table of the contribution
(criteria, ages, images too); a record's its own table's and those of the
records below it that name it (a location's: its sites', samples', ...).
`summary._has._any` is the union of a doc's tables'.

Positions on another planetary body (a lunar location and the rows below
it, by the node's `search.bodies`) are `_body_point` ({lat, lon, body})
instead of `_geo_point`, on the contribution doc too.

This is a deliberate simplification of the legacy
`summarize_contribution.js` adopt/inherit/aggregate pipeline: enough for
search, facets, counts, geolocation, and downloads. Deeper rollups (age
ranges, poles, method-code inheritance across levels) can be layered on
without changing the document contract.
"""

import math
import statistics
from collections.abc import Iterator
from typing import Any

from fiesta.domain.data_model import column_values
from fiesta.domain.parse import ID_COLUMNS, ParsedContribution
from fiesta.nodeconfig import (
    ANY_TABLE,
    BOX_COLUMNS,
    LAT_COLUMNS,
    LON_COLUMNS,
    NodeConfig,
    RowInterval,
    number,
)


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _wrap(lon: float) -> float:
    return ((lon + 180) % 360) - 180


def _point(lat: float | None, lon: float | None) -> dict | None:
    if lat is None or lon is None or not (-90 <= lat <= 90):
        return None
    return {"lat": lat, "lon": _wrap(lon)}


def _lat_lon(row: dict) -> dict | None:
    """A row's own lat/lon, or its box when the box is a single point."""
    if (point := _point(_to_float(row.get("lat")), _to_float(row.get("lon")))) is not None:
        return point
    west, south, east, north = (_to_float(row.get(c)) for c in BOX_COLUMNS)
    if None in (west, south, east, north) or south != north or _wrap(west) != _wrap(east):
        return None
    return _point(south, west)


def _box_centre(row: dict) -> dict | None:
    """The middle of a row's box (lat_s/lat_n, lon_w/lon_e): of the two boxes
    its longitudes bound, one each way round the globe, the narrower, so
    swapped corners don't put it on the far side of the world."""
    box = [_to_float(row.get(c)) for c in BOX_COLUMNS]
    if any(v is None for v in box):
        return None
    west, south, east, north = box
    if east - west < 360:
        west, east = _wrap(west), _wrap(east)
        if (east - west) % 360 > 180:
            west, east = east, west
        if west > east:
            east += 360
    return _point((south + north) / 2, (west + east) / 2)


def _geo_point(row: dict) -> dict | None:
    """A row's position: its lat/lon, or the middle of its box, or its first
    lat/lon-like column (lat_s, lon_w, ...)."""
    if (point := _lat_lon(row) or _box_centre(row)) is not None:
        return point
    lat = next((v for c in LAT_COLUMNS if (v := _to_float(row.get(c))) is not None), None)
    lon = next((v for c in LON_COLUMNS if (v := _to_float(row.get(c))) is not None), None)
    return _point(lat, lon)


# Distinct positions on the contribution doc (enough to match an area anywhere
# in a large study while keeping the doc bounded).
MAX_GEO_POINTS = 500


# Distinct-values cap per column in summary._all (keeps huge contributions'
# roll-up docs bounded; facets and free-text search degrade gracefully).
MAX_ALL_VALUES = 500


def _collect_all(columns_def: dict, rows: list[dict], into: dict[str, set]) -> None:
    """Union row values per column — the cross-level `summary._all` roll-up
    that powers free-text search and facets on parent-level docs. A list
    column (List, Matrix, Dictionary) contributes each of its values."""
    for row in rows:
        for column, value in row.items():
            if value in (None, "") or column in ID_COLUMNS:
                continue
            values = column_values(columns_def.get(column, {}), value)
            bucket = into.setdefault(column, set())
            if len(bucket) < MAX_ALL_VALUES:
                bucket.update(values)


class _Numbers:
    """A record's (or the contribution's) number columns' values, for
    `summary._num`: per column the distinct values, up to MAX_ALL_VALUES of
    them, and always its least and greatest, so a range filter and a
    histogram's extent see the ends of even a capped column."""

    def __init__(self) -> None:
        self.values: dict[str, set[float]] = {}
        self.ends: dict[str, list[float]] = {}

    def add(self, column: str, value: float) -> None:
        bucket = self.values.setdefault(column, set())
        if len(bucket) < MAX_ALL_VALUES:
            bucket.add(value)
        ends = self.ends.get(column)
        if ends is None:
            self.ends[column] = [value, value]
        else:
            ends[0], ends[1] = min(ends[0], value), max(ends[1], value)

    def add_rows(self, node: NodeConfig, columns: list[str], rows: list[dict]) -> None:
        """The rows' values of `columns`, in the base unit of those a unit
        conversion names (an age by its age_unit); text and blanks skipped."""
        conversions = node.search.unit_conversions
        converted = {c for conversion in conversions for c in conversion.all_columns}
        wanted = set(columns)
        plain = wanted - converted
        for row in rows:
            for column, cell in row.items():
                if column in plain and (value := number(cell)) is not None:
                    self.add(column, value)
            for conversion in conversions:
                for column, value in conversion.convert(row).items():
                    if column in wanted:
                        self.add(column, value)

    def update(self, other: "_Numbers") -> None:
        """Another's values too (a record's, into its contribution's)."""
        for column, values in other.finalize().items():
            for value in values:
                self.add(column, value)

    def finalize(self) -> dict[str, list[float]]:
        return {
            column: sorted(bucket | set(self.ends[column]))
            for column, bucket in self.values.items()
        }


# Ranges kept per `summary._interval.<name>` (the nearest are merged past it).
MAX_INTERVALS = 100


def _merge_ranges(ranges: list[tuple[float, float]], cap: int) -> list[tuple[float, float]]:
    """Overlapping ranges merged, then the closest merged until at most `cap`
    remain (keeping the widest gaps between them)."""
    merged: list[list[float]] = []
    for low, high in sorted(ranges):
        if merged and low <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], high)
        else:
            merged.append([low, high])
    if len(merged) > cap:
        gaps = sorted(range(1, len(merged)), key=lambda i: merged[i][0] - merged[i - 1][1])
        splits = sorted(gaps[len(merged) - cap :])
        starts, ends = [0, *splits], [*splits, len(merged)]
        merged = [
            [merged[a][0], max(r[1] for r in merged[a:b])]
            for a, b in zip(starts, ends, strict=True)
        ]
    return [(low, high) for low, high in merged]


class _Interval:
    """A doc's rows' intervals of one `summary._interval.<name>`: their
    ranges (open ends infinite), best estimates and how many rows."""

    def __init__(self) -> None:
        self.ranges: list[tuple[float, float]] = []
        self.bests: list[float] = []
        self.values = _Numbers()
        # The span shown: best estimates and explicit bounds, not the sigma
        # windows (two sites at 10 ± 1 and 12 ± 1 Ma span 10 – 12 Ma).
        self.shown: list[float] = [math.inf, -math.inf]
        self.n = 0
        self.detail: dict[str, float | str] | None = None

    def add(self, interval: RowInterval) -> None:
        self.n += 1
        self.detail = interval.detail if self.n == 1 else None
        low = interval.low if interval.low is not None else -math.inf
        high = interval.high if interval.high is not None else math.inf
        self._extend([(low, high)], [interval.best])
        for value in (interval.low, interval.high, interval.best):
            if value is not None:
                self.values.add("v", value)
        stated = [
            v for k in ("value", "low", "high") if isinstance(v := interval.detail.get(k), float)
        ]
        for value in stated or [interval.best]:
            self.shown = [min(self.shown[0], value), max(self.shown[1], value)]

    def update(self, other: "_Interval") -> None:
        if not other.n:
            return
        self.detail = other.detail if not self.n else None
        self.n += other.n
        self._extend(other.ranges, other.bests)
        self.values.update(other.values)
        self.shown = [min(self.shown[0], other.shown[0]), max(self.shown[1], other.shown[1])]

    def _extend(self, ranges: list[tuple[float, float]], bests: list[float]) -> None:
        self.ranges.extend(ranges)
        self.bests.extend(bests)
        if len(self.ranges) > 4 * MAX_INTERVALS:
            self.ranges = _merge_ranges(self.ranges, MAX_INTERVALS)

    def finalize(self) -> dict:
        ranges = _merge_ranges(self.ranges, MAX_INTERVALS)
        values = self.values.finalize().get("v", [])
        block: dict[str, Any] = {
            # double_range: a range filter matches a doc any of whose rows'
            # intervals overlaps it.
            "range": [
                {
                    **({"gte": low} if low > -math.inf else {}),
                    **({"lte": high} if high < math.inf else {}),
                }
                for low, high in ranges
            ],
            # Every end (sigma windows too) and best estimate, for the
            # filter's histogram.
            "values": values,
            # The span the tile shows: best estimates and stated bounds.
            "min": self.shown[0],
            "max": self.shown[1],
            # The median best estimate: what the grid sorts and the map colors by.
            "mid": statistics.median(self.bests),
            "n": self.n,
            "open_low": ranges[0][0] == -math.inf,
            "open_high": any(high == math.inf for _, high in ranges),
        }
        if self.detail is not None:
            block["detail"] = self.detail
        return block


class _Intervals:
    """A doc's `summary._interval` blocks, by the node's interval names."""

    def __init__(self) -> None:
        self.blocks: dict[str, _Interval] = {}

    def add_rows(self, node: NodeConfig, rows: list[dict], table: str | None = None) -> None:
        """The rows' intervals (of the conversions whose `interval.tables`
        take this table's rows, when it is named)."""
        for conversion in node.search.intervals:
            assert conversion.interval is not None
            if not conversion.gives_intervals(table):
                continue
            for row in rows:
                if (interval := conversion.interval_of(row)) is not None:
                    self.blocks.setdefault(conversion.interval.name, _Interval()).add(interval)

    def update(self, other: "_Intervals") -> None:
        for name, block in other.blocks.items():
            self.blocks.setdefault(name, _Interval()).update(block)

    def __bool__(self) -> bool:
        return any(block.n for block in self.blocks.values())

    def finalize(self) -> dict:
        """The doc's `summary._interval` entry, left out without any."""
        blocks = {name: block.finalize() for name, block in self.blocks.items() if block.n}
        return {"_interval": blocks} if blocks else {}


def interval_blocks(node: NodeConfig, rows: list[dict], names: list[str] | None = None) -> dict:
    """The `summary._interval` entry of these rows alone (of only the
    intervals `names`, when given), for a plugin's derived doc; {} without
    any."""
    intervals = _Intervals()
    intervals.add_rows(node, rows)
    if names is not None:
        intervals.blocks = {n: b for n, b in intervals.blocks.items() if n in names}
    return intervals.finalize()


def _num_block(numbers: _Numbers) -> dict:
    """A doc's `summary._num` entry, left out when it has no numbers."""
    values = numbers.finalize()
    return {"_num": values} if values else {}


def number_block(node: NodeConfig, table: str, rows: list[dict]) -> dict:
    """The `summary._num` entry of these rows of a hierarchy table alone, for
    a plugin's derived doc; {} without any."""
    numbers = _Numbers()
    numbers.add_rows(node, node.number_columns(table), rows)
    return _num_block(numbers)


def _has_value(value: Any) -> bool:
    """Whether a cell holds data (not blank, not an empty list)."""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, set, dict)):
        return bool(value)
    return True


def _columns_with_data(rows: list[dict], columns: set[str]) -> set[str]:
    """Which of `columns` have a value in any of the rows."""
    found: set[str] = set()
    for row in rows:
        for column, value in row.items():
            if column in columns and column not in found and _has_value(value):
                found.add(column)
        if len(found) == len(columns):
            break
    return found


def _has_block(has: dict[str, set[str]]) -> dict:
    """A doc's `summary._has` entry: each table's columns with data, sorted,
    and their union under ANY_TABLE; left out when it has none."""
    tables = {table: sorted(columns) for table, columns in has.items() if columns}
    if not tables:
        return {}
    union = sorted({column for columns in has.values() for column in columns})
    return {"_has": {**tables, ANY_TABLE: union}}


def _finalize_all(
    collected: dict[str, set], geo_point: dict | list | None, body_point: list | None = None
) -> dict:
    result: dict[str, Any] = {k: sorted(v) for k, v in collected.items() if v}
    if geo_point:
        result["_geo_point"] = geo_point
    if body_point:
        result["_body_point"] = body_point
    return result


def placed(point: dict, body: str | None) -> dict:
    """A position's `summary._all` entry: `_geo_point` on Earth, or on another
    body `_body_point` with its name (kept out of the geo_point field, which
    Earth's area filters and map aggregations read)."""
    return {"_geo_point": point} if body is None else {"_body_point": {**point, "body": body}}


# A position by (body, lat, lon), with Earth's body None.
PointKey = tuple[str | None, float, float]


def _point_key(point: dict, body: str | None) -> PointKey:
    return (body, round(point["lat"], 4), round(point["lon"], 4))


def _placements(points: dict[PointKey, dict]) -> dict:
    """A record's positions as its `summary._all` entries: one point, or a
    list of them, under `_geo_point` on Earth and `_body_point` elsewhere."""
    earth = [p for (body, *_), p in points.items() if body is None]
    elsewhere = [{**p, "body": body} for (body, *_), p in points.items() if body is not None]
    result: dict[str, Any] = {}
    if earth:
        result["_geo_point"] = earth[0] if len(earth) == 1 else earth
    if elsewhere:
        result["_body_point"] = elsewhere[0] if len(elsewhere) == 1 else elsewhere
    return result


def _row_body(
    node: NodeConfig,
    row: dict,
    ancestors: list[tuple[str, str]],
    found: dict[str, dict[str, str]],
) -> str | None:
    config = node.search.bodies
    if config is None:
        return None
    return config.body_of(row) or next(
        (
            body
            for ancestor, key in ancestors
            if (body := found.get(ancestor, {}).get(str(row.get(key) or "")))
        ),
        None,
    )


def planetary_bodies(node: NodeConfig, parsed: ParsedContribution) -> dict[str, dict[str, str]]:
    """The named rows of each level that are on another planetary body
    ({"sites": {"S1": "moon"}}): those whose `search.bodies` column names one,
    and those below them (by their ancestors' key columns)."""
    found: dict[str, dict[str, str]] = {}
    if node.search.bodies is None:
        return found
    levels = node.hierarchy[1:]
    for index, level in enumerate(levels):
        ancestors = [(a, a.removesuffix("s")) for a in reversed(levels[:index])]
        for row in parsed.tables.get(level, []):
            name = row.get(level.removesuffix("s"))
            if name not in (None, "") and (body := _row_body(node, row, ancestors, found)):
                found.setdefault(level, {}).setdefault(str(name), body)
    return found


def group_rows(rows: list[dict], key: str) -> list[list[dict]]:
    """A level's rows as records: those sharing a `key` value together, in the
    order each name first appears; a row without one on its own."""
    groups: dict[str, list[dict]] = {}
    ordered: list[list[dict]] = []
    for row in rows:
        name = row.get(key)
        if name in (None, ""):
            ordered.append([row])
            continue
        group = groups.get(str(name))
        if group is None:
            group = groups[str(name)] = []
            ordered.append(group)
        group.append(row)
    return ordered


def merge_rows(rows: list[dict]) -> dict:
    """A record's rows as one: each column's first value."""
    merged: dict[str, Any] = {}
    for row in rows:
        for column, value in row.items():
            if value not in (None, "") and merged.get(column) in (None, ""):
                merged[column] = value
            else:
                merged.setdefault(column, value)
    return merged


def summarize(
    node: NodeConfig,
    parsed: ParsedContribution,
    contribution_meta: dict,
) -> list[dict]:
    """Build the search docs for one contribution: its contribution doc, then
    its hierarchy records' (`summarize_stream`, held in one list).

    `contribution_meta` carries the workflow fields (id, version, timestamps,
    _contributor, _contributor_id, _private_key, _is_activated, _is_latest,
    _reference, ...) merged into `summary.contribution` on every doc.
    """
    *records, contribution = summarize_stream(node, parsed, contribution_meta)
    return [contribution, *records]


def summarize_stream(
    node: NodeConfig,
    parsed: ParsedContribution,
    contribution_meta: dict,
) -> Iterator[dict]:
    """`summarize`'s docs one at a time: each hierarchy record's, in order,
    then the contribution's last (`fiesta.plugins.with_derived_values` gives it
    its records' derived values as they pass). A first pass reads every record
    for what its ancestors and the contribution take from it (points, columns
    with data, intervals, inherited geography); a record's doc (its merged
    row, `_all`, `_num` and rows) is built only when it is yielded, so a
    consumer that sends docs on as they come never holds them all."""
    model = node.load_data_model(node.data_model.latest)
    hierarchy = node.hierarchy

    contribution_rows = parsed.tables.get("contribution", [])
    contribution_summary: dict[str, Any] = dict(contribution_rows[0]) if contribution_rows else {}
    contribution_summary.update(contribution_meta)

    all_values: dict[str, set] = {}
    all_numbers = _Numbers()
    # The contribution's intervals: every table's rows' (the ages table's too).
    all_intervals = _Intervals()
    for table, table_rows in parsed.tables.items():
        all_intervals.add_rows(node, table_rows, table)
    level_counts: dict[str, dict] = {}
    # Every level's positions by row name ({"samples": {"S1-a": point}}), for
    # the rows below it that have none of their own.
    positions: dict[str, dict[str, dict]] = {}
    # Each record's points: its rows' lat/lon and, for an area (a location, a
    # box), those of the records below it once every level is read, so it is
    # mapped where its sites are. Its box's centre, or its ancestor's
    # position, only without any.
    placements: list[_Placement] = []
    named: dict[tuple[str, str], _Placement] = {}
    # Each named record's geography, own and inherited, for the levels below
    # it ({("sites", "S1"): (("location", {...}), ...)}).
    inherited: dict[tuple[str, str], tuple[tuple[str, frozenset], ...]] = {}
    # One frozen copy of each distinct value the first pass keeps per record
    # (geography, columns with data): a level's records mostly share them, and
    # a large contribution's 100k records' own copies took 300 MB.
    shared: dict = {}

    def share(value):
        return shared.setdefault(value, value)

    geography = node.search.geography.columns
    areas = node.area_tables
    bodies = planetary_bodies(node, parsed)
    levels = hierarchy[1:]
    # The columns summary._has records per table, and the contribution's.
    has_columns = {
        table: set(node.exists_columns(table))
        for table in node.exists_tables(hierarchy[0])
        if table != ANY_TABLE
    }
    contribution_has: dict[str, set[str]] = {
        table: _columns_with_data(parsed.tables.get(table, []), columns)
        for table, columns in has_columns.items()
        if table not in levels
    }

    # Each row's core id, by the row (the docs' rows are the parsed ones).
    row_ids = {
        id(row): parsed.row_id_of(table, index)
        for table in levels
        for index, row in enumerate(parsed.tables.get(table, []))
    }
    for index, level in enumerate(levels):
        rows = parsed.tables.get(level, [])
        level_counts[level] = {"_n_results": len(rows)}
        columns_def = model["tables"].get(level, {}).get("columns", {})
        _collect_all(columns_def, rows, all_values)
        number_columns = node.number_columns(level)
        # A row names its ancestors by their key columns ("sites" -> "site").
        ancestors = [(a, a.removesuffix("s")) for a in reversed(levels[:index])]

        for group in group_rows(rows, level.removesuffix("s")):
            merged = merge_rows(group)
            name = merged.get(level.removesuffix("s"))
            body = (
                bodies.get(level, {}).get(str(name))
                if name not in (None, "")
                else _row_body(node, merged, ancestors, bodies)
            )
            row_all: dict[str, set] = {}
            _collect_all(columns_def, group, row_all)
            # The nearest record above it that it names carries its own
            # ancestors' geography already (a sample's site has its location's).
            above = next(
                (
                    inherited[key]
                    for ancestor, column in ancestors
                    if (key := (ancestor, str(merged.get(column) or ""))) in inherited
                ),
                (),
            )
            for column, values in above:
                bucket = row_all.setdefault(column, set())
                if len(bucket) < MAX_ALL_VALUES:
                    bucket.update(values)
            if name not in (None, "") and index < len(levels) - 1:
                key = (level, str(name))
                if key not in inherited:
                    inherited[key] = share(
                        tuple(
                            (c, share(frozenset(row_all[c]))) for c in geography if row_all.get(c)
                        )
                    )
            own_has = share(frozenset(_columns_with_data(group, has_columns.get(level, set()))))
            contribution_has.setdefault(level, set()).update(own_has)
            row_numbers = _Numbers()
            row_numbers.add_rows(node, number_columns, group)
            all_numbers.update(row_numbers)
            points: dict[PointKey, dict] = {}
            for row in group:
                if (point := _lat_lon(row)) is not None and len(points) < MAX_GEO_POINTS:
                    points.setdefault(_point_key(point, body), point)
            own = geo = next((p for row in group if (p := _geo_point(row))), None)
            if geo is None:
                geo = next(
                    (
                        found
                        for ancestor, key in ancestors
                        if (found := positions.get(ancestor, {}).get(str(merged.get(key) or "")))
                    ),
                    None,
                )
            if geo is not None and name not in (None, ""):
                positions.setdefault(level, {}).setdefault(str(name), geo)
            # The nearest record above it that it names.
            parent = next(
                (
                    named[key]
                    for ancestor, column in ancestors
                    if (key := (ancestor, str(merged.get(column) or ""))) in named
                ),
                None,
            )
            own_intervals = _Intervals()
            own_intervals.add_rows(node, group, level)
            # Its doc is built when it is yielded, from this (`_record_doc`).
            placements.append(
                _Placement(
                    level=level,
                    group=group,
                    columns_def=columns_def,
                    number_columns=number_columns,
                    above=above,
                    body=body,
                    points=points or _NO_POINTS,
                    own=own,
                    geo=geo,
                    parent=parent,
                    area=level in areas,
                    own_has=own_has,
                    intervals=own_intervals if own_intervals.blocks else None,
                )
            )
            if name not in (None, ""):
                named.setdefault((level, str(name)), placements[-1])

    # A row of a table outside the hierarchy (an ages row) is one of the
    # intervals of the most specific record it names (its specimen, else its
    # sample, ...).
    if node.search.intervals:
        keys = [(level, level.removesuffix("s")) for level in reversed(levels)]
        for table, table_rows in parsed.tables.items():
            if table in hierarchy:
                continue
            for row in table_rows:
                target = next(
                    (
                        named[key]
                        for level, column in keys
                        if (key := (level, str(row.get(column) or ""))) in named
                    ),
                    None,
                )
                if target is not None:
                    target.intervals_to_write().add_rows(node, [row], table)

    # The deepest records first, so each passes its descendants' points on too
    # (a sample's through its site to its location).
    # Their columns with data too (a measurement's through its specimen, ...),
    # and their intervals (a location without an age of its own has its sites').
    for placement in reversed(placements):
        if (above := placement.parent) is not None:
            for intervals in (placement.intervals, placement.intervals_below):
                if intervals is not None and intervals.blocks:
                    if above.intervals_below is None:
                        above.intervals_below = _Intervals()
                    above.intervals_below.update(intervals)
            for table, columns in placement.has.items():
                held = above.has_below.get(table) if above.has_below else None
                if held is None or not columns <= held:
                    if above.has_below is None:
                        above.has_below = {}
                    above.has_below[table] = share(columns if held is None else held | columns)
            if placement.below:
                below = above.below_to_write()
                for key, point in placement.below.items():
                    if len(below) >= MAX_GEO_POINTS:
                        break
                    below.setdefault(key, point)
    # The contribution's: every record's points, or its own box's centre.
    points: dict[PointKey, dict] = {}
    for placement in placements:
        mapped = placement.below if placement.area else placement.points
        own, body = placement.own, placement.body
        for key, point in (mapped or ({_point_key(own, body): own} if own else {})).items():
            if len(points) < MAX_GEO_POINTS:
                points.setdefault(key, point)

    for placement in placements:
        yield _record_doc(node, contribution_summary, row_ids, placement)

    yield {
        "type": "contribution",
        "summary": {
            "contribution": contribution_summary,
            "_all": _finalize_all(
                all_values,
                [p for (body, *_), p in points.items() if body is None] or None,
                [{**p, "body": body} for (body, *_), p in points.items() if body is not None],
            ),
            **_num_block(all_numbers),
            **all_intervals.finalize(),
            **_has_block(contribution_has),
            **level_counts,
        },
    }


class _Placement:
    """One hierarchy record, as `summarize_stream`'s first pass keeps it until
    its doc is built: slots, not dicts, and the parts most records never fill
    (their descendants' points, columns with data and intervals) made only
    when written. A large contribution has one per row (MagIC 16798: 775k),
    and their dicts took over 1 GB."""

    __slots__ = (
        "level",
        "group",
        "columns_def",
        "number_columns",
        "above",
        "body",
        "points",
        "own",
        "geo",
        "parent",
        "area",
        "own_has",
        "has_below",
        "intervals",
        "intervals_below",
        "_below",
    )

    def __init__(self, **values):
        self.has_below = self.intervals_below = self._below = None
        for name, value in values.items():
            setattr(self, name, value)

    @property
    def below(self) -> dict:
        """Its own points and its descendants' (read only)."""
        return self.points if self._below is None else self._below

    def below_to_write(self) -> dict:
        if self._below is None:
            self._below = dict(self.points)
        return self._below

    @property
    def has(self) -> dict:
        """Its columns with data, by table: its level's, then its descendants'."""
        return {self.level: self.own_has, **(self.has_below or {})}

    def intervals_to_write(self) -> "_Intervals":
        if self.intervals is None:
            self.intervals = _Intervals()
        return self.intervals


_NO_POINTS: dict = {}  # a record's points when it has none (never written)


def _record_doc(
    node: NodeConfig, contribution_summary: dict, row_ids: dict[int, int], placement: _Placement
) -> dict:
    """A hierarchy record's doc from what `summarize_stream`'s first pass kept
    of it (its rows, the geography it inherits, and its and its descendants'
    points, columns with data and intervals)."""
    level, group = placement.level, placement.group
    merged = merge_rows(group)
    row_all: dict[str, set] = {}
    _collect_all(placement.columns_def, group, row_all)
    for column, values in placement.above:
        bucket = row_all.setdefault(column, set())
        if len(bucket) < MAX_ALL_VALUES:
            bucket.update(values)
    row_numbers = _Numbers()
    row_numbers.add_rows(node, placement.number_columns, group)
    summary = {
        "contribution": contribution_summary,
        level: {**merged, "_n_results": len(group)},
        "_all": _finalize_all(row_all, None),
        **_num_block(row_numbers),
    }
    summary.update(_has_block(placement.has))
    intervals = placement.intervals if placement.intervals else placement.intervals_below
    summary.update(intervals.finalize() if intervals is not None else {})
    mapped = placement.below if placement.area else placement.points
    geo, body = placement.geo, placement.body
    summary["_all"].update(_placements(mapped) if mapped else placed(geo, body) if geo else {})
    return {
        "type": level,
        "summary": summary,
        # Each row with its core id (/<Node>/<id>.<row_id>), whatever the
        # file stamps or the data model declares.
        "rows": [
            {**row, "row_id": str(rid)} if (rid := row_ids.get(id(row))) else row for row in group
        ],
    }


def doc_id(contribution_id: int, doc_type: str, ordinal: int) -> str:
    return f"{contribution_id}-{doc_type}-{ordinal}"
