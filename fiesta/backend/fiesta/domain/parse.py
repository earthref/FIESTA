"""Parse and export the FIESTA/MagIC tab-delimited contribution text format.

Format (one block per table, blocks separated by a line of `>`s):

    tab delimited\tcontribution
    id\tversion\tdata_model_version
    12345\t1\t3.0
    >>>>>>>>>>
    tab delimited\tsites
    site\tlocation\tlat\tlon
    ...

"tab" is accepted as a synonym for "tab delimited".
"""

from dataclasses import dataclass, field

TABLE_SEPARATOR = ">>>>>>>>>>"
# Download-only bookkeeping columns written by stamp_ids (not search values).
ID_COLUMNS = {"contribution_id", "row_id"}
DELIMITERS = {"tab": "\t", "tab delimited": "\t"}


@dataclass
class ParseError(Exception):
    line: int
    message: str

    def __str__(self) -> str:
        return f"line {self.line}: {self.message}"


@dataclass
class ParsedContribution:
    tables: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    # Each row's id, aligned with `tables`: every row outside the contribution
    # table numbered 1..N across the file in file order, whatever the data
    # model declares. It is the row's persistent identity within its
    # contribution (`/<Node>/<id>.<row_id>`), and what `stamp_ids` writes as
    # `row_id` where the data model has that column.
    row_ids: dict[str, list[int]] = field(default_factory=dict)

    def row_count(self, table: str) -> int:
        return len(self.tables.get(table, []))

    def row_id_of(self, table: str, index: int) -> int | None:
        """The id of a table's row by its 0-based place, or None. A
        contribution built from tables rather than parsed from text numbers
        its rows in table order (the order its exported text would have)."""
        if not self.row_ids and self.tables:
            row_id = 0
            for name, rows in self.tables.items():
                if name != "contribution":
                    self.row_ids[name] = list(range(row_id + 1, row_id + len(rows) + 1))
                    row_id += len(rows)
        ids = self.row_ids.get(table, [])
        return ids[index] if 0 <= index < len(ids) else None


def _lines(text: str):
    """TEXT's lines one at a time, as `text.replace("\\r\\n", "\\n").replace("\\r",
    "\\n").split("\\n")` lists them, without copying the whole text twice and
    holding every line at once (MagIC 16798's 200 MB file is 775k lines)."""
    start = 0
    find = text.find
    while True:
        end = find("\n", start)
        line = text[start:] if end < 0 else text[start:end]
        if "\r" in line:
            if end >= 0 and line.endswith("\r"):
                line = line[:-1]
            yield from line.split("\r")
        else:
            yield line
        if end < 0:
            return
        start = end + 1


# A column's values are shared (one string object per distinct value) while it
# has at most this many distinct values, or a quarter of its rows: method
# codes, citations, units and names repeat down a large table, and a string per
# cell took hundreds of MB there; a column of measured values, nearly all
# distinct, stops sharing at once.
SHARED_VALUES = 4096


class _Block:
    """One table block as its lines arrive: its header line, its column line,
    then its rows, each parsed as it is read."""

    def __init__(self, line_number: int, header_line: str, parsed: ParsedContribution):
        header = header_line.split("\t")
        if len(header) < 2:
            raise ParseError(
                line_number, f'expected "tab delimited\\t<table>", got {header_line!r}'
            )
        delimiter_word, self.table = header[0].strip().lower(), header[1].strip()
        self.delimiter = DELIMITERS.get(delimiter_word)
        if self.delimiter is None:
            raise ParseError(line_number, f'unknown delimiter {header[0]!r}; expected "tab"')
        self.line_number = line_number
        self.parsed = parsed
        self.columns: list[str] | None = None
        # A blank line right after the header: the column line, should a row
        # follow it (a block's trailing blank lines are not its lines).
        self.blank_after_header: str | None = None
        self.rows: list[dict[str, str]] = []

    def add(self, line: str, line_number: int) -> None:
        if self.columns is None:
            if not line.strip():
                if self.blank_after_header is None:
                    self.blank_after_header = line
                return
            if self.blank_after_header is None:
                self._set_columns(line)
                return
            self._set_columns(self.blank_after_header)
        if not line.strip():
            return
        cells = line.split(self.delimiter)
        columns = self.columns
        if len(cells) > len(columns):
            raise ParseError(line_number, f"row has {len(cells)} cells but {len(columns)} columns")
        # A plain dict, but an instance's __dict__: CPython shares one key table
        # among a class's instances, so a block's rows keep only their values
        # (a third less memory per row than a dict of their own).
        row = self.row_type().__dict__
        caches, seen = self.caches, self.seen
        for i, cell in enumerate(cells):
            value = cell.strip()
            if value != "":
                cache = caches[i]
                if cache is not None:
                    value = cache.setdefault(value, value)
                    if len(cache) > SHARED_VALUES and len(cache) * 4 > seen:
                        caches[i] = None
                row[columns[i]] = value
        self.seen += 1
        if row:
            self.rows.append(row)

    def _set_columns(self, line: str) -> None:
        # Legacy files carry empty column names (a trailing tab, or a blank header
        # cell over real values). "" is not a usable key (the search mapping rejects
        # it), so an unnamed column becomes `_unnamed_<n>`: it only surfaces when a
        # row has a value there, and validation then reports it as unrecognized.
        self.columns = [
            c.strip() or f"_unnamed_{i + 1}" for i, c in enumerate(line.split(self.delimiter))
        ]
        self.caches: list[dict | None] = [{} for _ in self.columns]
        self.seen = 0
        self.row_type = type("_Row", (), {})

    def close(self, row_id: int) -> int:
        """Add the block's rows to the contribution; the last row id given."""
        if self.columns is None:
            raise ParseError(self.line_number, f"table {self.table!r} has no column header row")
        parsed, rows = self.parsed, self.rows
        parsed.tables.setdefault(self.table, []).extend(rows)
        if self.table != "contribution":
            parsed.row_ids.setdefault(self.table, []).extend(
                range(row_id + 1, row_id + len(rows) + 1)
            )
            row_id += len(rows)
        return row_id


def parse_text(text: str) -> ParsedContribution:
    """A contribution's tables from its text, read a line at a time: only the
    rows are held, never a copy of the text or its list of lines."""
    parsed = ParsedContribution()
    # Strip a leading UTF-8 BOM (real exports sometimes include one, which
    # would otherwise make the first "tab delimited" header unrecognizable).
    text = text.lstrip("\ufeff")
    block: _Block | None = None
    row_id = 0
    for line_number, line in enumerate(_lines(text), start=1):
        if line.startswith(">>>"):
            if block is not None:
                row_id = block.close(row_id)
            block = None
        elif block is not None:
            block.add(line, line_number)
        elif line.strip():
            # A block's first non-blank line is its header.
            block = _Block(line_number, line, parsed)
    if block is not None:
        block.close(row_id)
    return parsed


def table_row_counts(text: str) -> dict[str, int]:
    """Rows per table, as `parse_text` counts them but without building the
    rows (a file it rejects is counted as far as its blocks read)."""
    counts: dict[str, int] = {}
    table: str | None = None
    state = 0  # 0: the block's "tab<TAB>table" line is next, 1: its columns, 2: rows
    for line in text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line.startswith(">>>"):
            state = 0
        elif not line.strip():
            continue
        elif state == 0:
            header = line.split("\t")
            table = header[1].strip() if len(header) > 1 else None
            state = 1
        elif state == 1:
            if table is not None:
                counts.setdefault(table, 0)
            state = 2
        elif table is not None:
            counts[table] += 1
    return counts


def block_tables(text: str) -> list[str]:
    """The table name of every block in the text, in file order (a table
    split over several blocks is listed once per block). Call it only on text
    that `parse_text` accepts."""
    names, expect_header = [], True
    for line in text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line.startswith(">>>"):
            expect_header = True
        elif line.strip() and expect_header:
            names.append(line.split("\t")[1].strip())
            expect_header = False
    return names


def stamp_ids(text: str, contribution_id: int, model: dict) -> str:
    """Write the download-only identifiers into a contribution's text: the
    `contribution` table's `id`, and in every other table `contribution_id`
    plus a `row_id` numbered 1..N across all of the contribution's rows in
    file order (`ParsedContribution.row_ids`: every table's rows count, so a
    table's `row_id` is its rows' core ids even where another table lacks the
    column). A column is written only where the data model declares it for
    that table, added at the front of the block when the file lacks it, and
    overwritten when present (a re-uploaded download renumbers). Nothing else
    in the text changes. Call it only on text that `parse_text` accepts."""
    tables = model.get("tables", {})
    lines = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    row_id = 0
    counted = False
    state, missing, index = "table", [], {}
    for n, line in enumerate(lines):
        if line.startswith(">>>"):
            state = "table"
        elif not line.strip():
            continue
        elif state == "table":
            header = line.split("\t")
            table = header[1].strip() if len(header) > 1 else ""
            declared = tables.get(table, {}).get("columns", {})
            targets = ["id"] if table == "contribution" else ["contribution_id", "row_id"]
            targets = [c for c in targets if c in declared]
            counted = table != "contribution"
            state = "columns"
        elif state == "columns":
            columns = [c.strip() for c in line.split("\t")]
            missing = [c for c in targets if c not in columns]
            columns = missing + columns
            index = {c: columns.index(c) for c in targets}
            lines[n] = "\t".join([*missing, line])
            state = "rows"
        else:
            # Every row outside the contribution table takes the next id,
            # written or not (parse_text numbers the same rows).
            if counted:
                row_id += 1
            if not index:
                continue
            cells = [""] * len(missing) + line.split("\t")
            for column, i in index.items():
                cells += [""] * (i + 1 - len(cells))
                cells[i] = str(row_id) if column == "row_id" else str(contribution_id)
            lines[n] = "\t".join(cells)
    return "\n".join(lines)


def set_table_values(text: str, table: str, values: dict[str, str]) -> str:
    """Set `values` (column -> cell) on every row of one table in a
    contribution's text, in place: a column the block lacks is appended to its
    header, a block without rows gains one, and a file without the table gains
    the block at its front. Tabs and line breaks in a value become spaces.
    Nothing else in the text changes. Call it only on text that `parse_text`
    accepts."""
    clean = {c: " ".join(v.replace("\t", " ").splitlines()).strip() for c, v in values.items()}
    lines = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    state, index, rows_seen, found = "table", {}, 0, False

    def close_block() -> None:
        if index and not rows_seen:
            cells = [""] * (max(index.values()) + 1)
            for column, i in index.items():
                cells[i] = clean[column]
            # Before the block's trailing blank lines.
            at = len(out)
            while at > 0 and not out[at - 1].strip():
                at -= 1
            out.insert(at, "\t".join(cells))

    for line in lines:
        if line.startswith(">>>"):
            close_block()
            state, index, rows_seen = "table", {}, 0
            out.append(line)
            continue
        if not line.strip():
            out.append(line)
            continue
        if state == "table":
            header = line.split("\t")
            matched = len(header) > 1 and header[1].strip() == table
            found = found or matched
            state = "columns" if matched else "other"
            out.append(line)
        elif state == "columns":
            columns = [c.strip() for c in line.split("\t")]
            missing = [c for c in clean if c not in columns]
            columns += missing
            index = {c: columns.index(c) for c in clean}
            out.append("\t".join([line, *missing]) if missing else line)
            state = "rows"
        elif state == "rows":
            cells = line.split("\t")
            cells += [""] * (max(index.values()) + 1 - len(cells))
            for column, i in index.items():
                cells[i] = clean[column]
            rows_seen += 1
            out.append("\t".join(cells))
        else:
            out.append(line)
    close_block()
    if not found:
        block = [f"tab delimited\t{table}", "\t".join(clean), "\t".join(clean.values())]
        out = [*block, TABLE_SEPARATOR, *out]
    return "\n".join(out)


def export_text(parsed: ParsedContribution, model: dict) -> str:
    """Serialize tables back to canonical text, ordered by the data model."""
    from fiesta.domain.data_model import tables_in_order

    order = [t for t in tables_in_order(model) if t in parsed.tables]
    order += [t for t in parsed.tables if t not in order]

    chunks: list[str] = []
    for table in order:
        rows = parsed.tables[table]
        if not rows:
            continue
        model_columns = list(model["tables"].get(table, {}).get("columns", {}))
        present: set[str] = set()
        for row in rows:
            present.update(row)
        column_names = [c for c in model_columns if c in present]
        column_names += sorted(present - set(column_names))
        lines = [f"tab delimited\t{table}", "\t".join(column_names)]
        lines.extend("\t".join(row.get(c, "") for c in column_names) for row in rows)
        chunks.append("\n".join(lines))
    return ("\n" + TABLE_SEPARATOR + "\n").join(chunks) + "\n"
