"""A column's values split into facet columns by what another column says they are.

Some data models keep different kinds of thing in one column and say which
in another: RD's `values.element` holds elements (La), isotopes (143Nd/144Nd)
and ratios (La[n]/Yb[n]), and `values.quantity` says Element, Isotope or
Ratio. One facet over the mixed column lists all three kinds together; this
plugin derives one text column per kind (`split`: derived name -> the `by`
value it takes), holding the `column` values of the rows whose `by` column
has that value, so the node YAML can make each an ordinary facet filter
(`{type: facet, field: isotope, label: Isotope}`). The contribution doc gets
the union of its records', as for every derived column. Derived at indexing,
so a new or changed split needs a `fiesta rebuild`.
"""

from typing import Literal

from pydantic import Field

from fiesta.nodeconfig import NodeConfig
from fiesta.plugins.base import FiestaPlugin, PluginOptions


class ColumnSplitOptions(PluginOptions):
    table: str = Field(description="Data model table whose rows are split")
    column: str = Field(description="The mixed column whose values the derived columns take")
    by: str = Field(description="The column saying what each row's value is")
    split: dict[str, str] = Field(
        description="Derived column name -> the `by` value whose rows it takes "
        "(isotope: Isotope); a name must not be a data-model column",
    )
    ignore_case: bool = Field(default=True, description="Compare `by` values ignoring case")


class ColumnSplitPlugin(FiestaPlugin):
    name = "column-split"
    description = (
        "Splits a column's values into derived facet columns by what another column "
        "says each value is (elements, isotopes and ratios in one column)."
    )
    Options = ColumnSplitOptions

    def _options(self, node: NodeConfig) -> ColumnSplitOptions:
        options = self.options(node)
        assert isinstance(options, ColumnSplitOptions)
        return options

    def check(self, node: NodeConfig, options: PluginOptions) -> None:
        assert isinstance(options, ColumnSplitOptions)
        tables = node.load_data_model(node.data_model.latest)["tables"]
        if options.table not in tables:
            raise ValueError(f"plugin 'column-split': {options.table!r} is not a data model table")
        if options.table not in node.hierarchy[1:]:
            raise ValueError(
                f"plugin 'column-split': {options.table!r} is not a hierarchy level below "
                f"{node.hierarchy[0]!r} (derived columns are on its record docs)"
            )
        columns = tables[options.table].get("columns", {})
        if unknown := [c for c in (options.column, options.by) if c not in columns]:
            raise ValueError(f"plugin 'column-split': {unknown} are not {options.table} columns")
        if not options.split:
            raise ValueError("plugin 'column-split': split names no derived column")
        every = {c for table in tables.values() for c in table.get("columns", {})}
        if clash := sorted(set(options.split) & every):
            raise ValueError(f"plugin 'column-split': derived {clash} are data-model columns")
        if bad := [n for n in options.split if not n.isidentifier() or not n.islower()]:
            raise ValueError(f"plugin 'column-split': {bad} are not lower-case column names")

    def derived_columns(self, node: NodeConfig) -> dict[str, Literal["text", "number"]]:
        return dict.fromkeys(self._options(node).split, "text")

    def derive_values(self, node: NodeConfig, table: str, rows: list[dict]) -> dict[str, list]:
        options = self._options(node)
        if table != options.table or not rows:
            return {}

        def fold(value: object) -> str:
            text = str(value).strip()
            return text.lower() if options.ignore_case else text

        wanted = {fold(kind): name for name, kind in options.split.items()}
        out: dict[str, set[str]] = {}
        for row in rows:
            name = wanted.get(fold(row.get(options.by) or ""))
            value = row.get(options.column)
            if name is None or value is None or not str(value).strip():
                continue
            out.setdefault(name, set()).add(str(value).strip())
        return {name: sorted(values) for name, values in out.items()}
