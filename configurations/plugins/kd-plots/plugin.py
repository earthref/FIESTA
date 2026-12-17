"""KdD: partition-coefficient plots — spider diagrams, Onuma diagrams, Kd by element.

The legacy KdD app had no plots. This plugin draws a search's (or one
contribution's) partition coefficients three ways: a spider diagram (log Kd
against the elements in incompatibility, REE or atomic-number order, one line
per pattern), an Onuma diagram (log Kd against the ionic radius, one curve per
valence) and the spread of Kd per element. A pattern is a contribution's rows
that share the `pattern_columns` (mineral, rock type, Kd definition and types).

No routes: the UI reads the rows through the core `GET /v2/{node}/search/{table}/values`,
which applies the search's filters and the visibility rules. The element data
(atomic numbers, assumed valences and Shannon radii) is static in the UI half.

The same plots serve a node of concentrations (RD, the GERM Reservoir
Database): the options rename the tab and the plotted quantity, pick the
views (the Onuma diagram is a Kd plot), keep only the rows that are elements
(`where`), convert each row from its unit column to one unit, and name
reference patterns (a contribution's rows) that values can be normalized to.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from fiesta.nodeconfig import NodeConfig
from fiesta.plugins.base import FiestaPlugin, PluginOptions

#: The units a plot converts to (kd-plots-units.ts `UNITS`).
UNITS = {
    "wt%", "g/kg", "mg/kg", "ppm", "µg/g", "ug/g", "µg/kg", "ppb", "ng/g", "ng/kg", "ppt",
    "pg/g", "pg/kg",
}  # fmt: skip


class Normalization(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(description="Its name in the Normalized to menu and on the axis")
    contribution: str = Field(description="The contribution whose rows are the reference")
    where: dict[str, str] = Field(
        default={}, description="Only its rows whose columns have these values (a reference)"
    )


class KdPlotsOptions(PluginOptions):
    table: str = Field(default="kds", description="Data model table that holds the Kd rows")
    levels: list[str] = Field(
        default=["Partition Coefficients"],
        description="Search levels (on `table`) that get the Kd Plots sub-tab",
    )
    element: str = Field(default="element", description="Column naming the element (a symbol)")
    kd: str = Field(default="kd", description="Column with the partition coefficient")
    kd_sigma: str = Field(default="kd_sigma", description="Column with Kd's one-sigma uncertainty")
    kd_low: str = Field(default="kd_low", description="Column with the low end of a Kd range")
    kd_high: str = Field(default="kd_high", description="Column with the high end of a Kd range")
    pattern_columns: list[str] = Field(
        default=["minerals", "rock_types", "kd_definition", "kd_types"],
        description="Columns that, with the contribution, make one pattern (one plotted line); "
        "each is also a Color by choice",
    )
    label: str = Field(default="Kd Plots", description="The sub-tab's and contribution tab's name")
    quantity: str = Field(
        default="Kd", description="What the values are, on the axes and in tooltips"
    )
    views: list[Literal["spider", "onuma", "distribution"]] = Field(
        default=["spider", "onuma", "distribution"],
        min_length=1,
        description="The plots offered, in order (onuma: Kd against ionic radius)",
    )
    unity_line: bool = Field(default=True, description="A dashed line at <quantity> = 1")
    where: dict[str, str] = Field(
        default={}, description="Only rows whose columns have these values are plotted"
    )
    unit: str | None = Field(
        default=None, description="Column with each row's unit; rows are converted to to_unit"
    )
    to_unit: str = Field(default="ppm", description=f"The plotted unit: {', '.join(sorted(UNITS))}")
    normalizations: list[Normalization] = Field(
        default=[], description="Reference patterns the spider and by-element plots divide by"
    )


class KdPlotsPlugin(FiestaPlugin):
    name = "kd-plots"
    description = (
        "Partition-coefficient plots: spider diagrams, Onuma (Kd against ionic radius) "
        "diagrams and Kd by element, as a search sub-tab and a contribution tab."
    )
    Options = KdPlotsOptions

    def check(self, node: NodeConfig, options: PluginOptions) -> None:
        assert isinstance(options, KdPlotsOptions)
        tables = node.load_data_model(node.data_model.latest)["tables"]
        if options.table not in tables:
            raise ValueError(f"plugin 'kd-plots': {options.table!r} is not a data model table")
        columns = tables[options.table].get("columns", {})
        wanted = [
            options.element,
            options.kd,
            options.kd_sigma,
            options.kd_low,
            options.kd_high,
            *options.pattern_columns,
            *options.where,
            *([options.unit] if options.unit else []),
            *(c for n in options.normalizations for c in n.where),
        ]
        if unknown := [c for c in wanted if c not in columns]:
            raise ValueError(f"plugin 'kd-plots': {unknown} are not {options.table} columns")
        if options.to_unit not in UNITS:
            raise ValueError(f"plugin 'kd-plots': to_unit {options.to_unit!r} is not a known unit")
        by_name = {lvl.name: lvl for lvl in node.search.levels}
        if unknown := [lvl for lvl in options.levels if lvl not in by_name]:
            raise ValueError(f"plugin 'kd-plots': levels {unknown} are not search levels")
        if other := [lvl for lvl in options.levels if by_name[lvl].table != options.table]:
            raise ValueError(
                f"plugin 'kd-plots': levels {other} do not search the {options.table!r} table"
            )

    def frontend_config(self, node: NodeConfig) -> dict:
        options = self.options(node)
        assert isinstance(options, KdPlotsOptions)
        tables = node.load_data_model(node.data_model.latest)["tables"]
        columns = tables[options.table].get("columns", {})
        return {
            **options.model_dump(),
            # The Color by menu's names for the pattern columns.
            "labels": {c: columns[c].get("label") or c for c in options.pattern_columns},
        }
