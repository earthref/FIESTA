"""A hierarchy filter drawn as a cross-section of the Earth (RD's reservoirs).

A node whose contributions sit in a tree of named places (the GERM Reservoir
Database's reservoir hierarchy: Earth > Solid Earth > Silicate Earth > Mantle
> ...) gets a sidebar filter that opens a textbook cross-section of the top
half of the Earth: the inner and outer core, the lower and upper mantle, the
oceanic and continental crust, the oceans, rivers, lakes, ice and the
atmosphere. Each drawn region is a node of the tree (the `regions` option);
clicking one shows that node and everything below it in a side list, where
any node is picked. Picking a node filters the search to the records of every
contribution at or below it.

The tree is a JSON file in the node's configuration folder (`hierarchy`):
`[{name, ids?: [key, ...], children?: [...]}]`, where `ids` are the values of
the contribution column `key_column` that sit at that node. At indexing
(`derive_doc_values`) each record doc gets the derived text column `column`:
the paths of its contribution's node and all of its ancestors
("Earth > Hydrosphere > Seawater"), so one `<column>:"<path>"` token selects
a node with its descendants and the search API counts the column as a facet
(`search_facets`). Changing the file therefore needs a `fiesta rebuild`.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import Field

from fiesta.apps.deps import NodeDep
from fiesta.nodeconfig import NodeConfig
from fiesta.plugins.base import FiestaPlugin, PluginOptions

#: Between the names of a path ("Earth > Solid Earth > Core").
SEPARATOR = " > "

#: The drawing's regions (index.tsx draws them; `regions` maps them to nodes).
REGIONS = (
    "inner_core",
    "outer_core",
    "lower_mantle",
    "upper_mantle",
    "mantle_plume",
    "oceanic_crust",
    "marine_sediments",
    "subducted_crust",
    "subducted_sediment",
    "mid_ocean_ridge",
    "ocean_island",
    "lower_crust",
    "middle_crust",
    "upper_crust",
    "continental_arc",
    "deep_water",
    "surface_water",
    "hydrothermal_vents",
    "rivers",
    "lakes",
    "glaciers",
    "aquifers",
    "precipitation",
    "marine_biosphere",
    "continental_biosphere",
    "troposphere",
    "stratosphere",
)


class EarthSectionOptions(PluginOptions):
    hierarchy: str = Field(
        default="hierarchy.json",
        pattern=r"^[\w.-]+\.json$",
        description="The tree file in the node's configuration folder: "
        "[{name, ids?: [key, ...], children?: [...]}]",
    )
    key_column: str = Field(
        default="id",
        description="The contribution column whose values the tree's `ids` are "
        "(id = the contribution ID)",
    )
    column: str = Field(
        default="hierarchy_path",
        pattern=r"^[a-z][a-z0-9_]*$",
        description="The derived text column holding a record's node path and its "
        'ancestors\' (a facet; `<column>:"<path>"` tokens)',
    )
    label: str = Field(default="Reservoir", description="The filter's name in the sidebar")
    levels: list[str] = Field(
        default=[], description="Search levels that show the filter (empty = every level)"
    )
    regions: dict[str, str] = Field(
        default={},
        description="Drawn region -> the tree node (its path) it stands for; "
        f"regions: {', '.join(REGIONS)}",
    )
    shortcuts: list[str] = Field(
        default=[],
        description="Tree nodes (paths) offered as buttons under the drawing, for the "
        "parts of the tree it cannot show (the Moon, meteorites, a rock classification)",
    )


def hierarchy_path(node: NodeConfig, options: EarthSectionOptions) -> Path:
    return node.base_dir / node.node.slug / options.hierarchy


@lru_cache(maxsize=16)
def _load(path: str, mtime_ns: int) -> tuple[list[dict], dict[str, tuple[str, ...]], frozenset]:
    """The tree, each key's paths (its nodes' and their ancestors'), and every
    node's path; ValueError when the file is not a tree."""
    try:
        tree = json.loads(Path(path).read_text())
    except ValueError as exc:
        raise ValueError(f"plugin 'earth-section': {Path(path).name}: {exc}") from None
    paths: dict[str, list[str]] = {}
    every: set[str] = set()

    def walk(nodes: Any, above: list[str]) -> None:
        if not isinstance(nodes, list):
            raise ValueError(f"plugin 'earth-section': {Path(path).name}: children must be a list")
        for item in nodes:
            name = item.get("name") if isinstance(item, dict) else None
            if not isinstance(name, str) or not name.strip():
                raise ValueError(
                    f"plugin 'earth-section': {Path(path).name}: a node under "
                    f"{SEPARATOR.join(above) or 'the root'} has no name"
                )
            if SEPARATOR.strip() in name or '"' in name:
                raise ValueError(
                    f"plugin 'earth-section': {Path(path).name}: {name!r} may not hold "
                    f"{SEPARATOR.strip()!r} or '\"'"
                )
            here = [*above, name]
            chain = [SEPARATOR.join(here[: i + 1]) for i in range(len(here))]
            every.add(chain[-1])
            for key in item.get("ids", []):
                held = paths.setdefault(_key(key), [])
                held.extend(p for p in chain if p not in held)
            walk(item.get("children", []), here)

    walk(tree, [])
    return tree, {k: tuple(v) for k, v in paths.items()}, frozenset(every)


def load_hierarchy(
    node: NodeConfig, options: EarthSectionOptions
) -> tuple[list[dict], dict[str, tuple[str, ...]], frozenset]:
    path = hierarchy_path(node, options)
    if not path.is_file():
        raise ValueError(f"plugin 'earth-section': {node.node.slug}/{options.hierarchy} is missing")
    return _load(str(path), path.stat().st_mtime_ns)


def _key(value: Any) -> str:
    """A key as text, whole numbers without a decimal point (847.0 is "847")."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


class EarthSectionPlugin(FiestaPlugin):
    name = "earth-section"
    description = (
        "A hierarchy filter drawn as a cross-section of the Earth: regions stand for "
        "nodes of the tree, deeper nodes are listed beside it, and a pick filters to "
        "the node and everything below it."
    )
    Options = EarthSectionOptions

    def _options(self, node: NodeConfig) -> EarthSectionOptions:
        options = self.options(node)
        assert isinstance(options, EarthSectionOptions)
        return options

    def check(self, node: NodeConfig, options: PluginOptions) -> None:
        assert isinstance(options, EarthSectionOptions)
        _, _, every = load_hierarchy(node, options)
        model = node.load_data_model(node.data_model.latest)["tables"]
        contribution = model.get(node.hierarchy[0], {}).get("columns", {})
        if options.key_column != "id" and options.key_column not in contribution:
            raise ValueError(
                f"plugin 'earth-section': {options.key_column!r} is not a "
                f"{node.hierarchy[0]} column"
            )
        if any(options.column in table.get("columns", {}) for table in model.values()):
            raise ValueError(
                f"plugin 'earth-section': derived {options.column!r} is a data-model column"
            )
        if unknown := sorted(set(options.regions) - set(REGIONS)):
            raise ValueError(f"plugin 'earth-section': {unknown} are not drawn regions")
        wanted = [*options.regions.values(), *options.shortcuts]
        if missing := [p for p in wanted if p not in every]:
            raise ValueError(
                f"plugin 'earth-section': {missing} are not nodes of {options.hierarchy}"
            )
        levels = {lvl.name for lvl in node.search.levels}
        if unknown := [lvl for lvl in options.levels if lvl not in levels]:
            raise ValueError(f"plugin 'earth-section': levels {unknown} are not search levels")

    def derived_columns(self, node: NodeConfig) -> dict[str, Literal["text", "number"]]:
        return {self._options(node).column: "text"}

    def derive_doc_values(self, node: NodeConfig, doc: dict) -> dict[str, list]:
        options = self._options(node)
        contribution = doc.get("summary", {}).get("contribution", {})
        key = contribution.get(options.key_column)
        if key is None or key == "":
            return {}
        _, paths, _ = load_hierarchy(node, options)
        found = paths.get(_key(key))
        return {options.column: list(found)} if found else {}

    def search_facets(self, node: NodeConfig) -> list[str]:
        return [self._options(node).column]

    def build_router(self) -> APIRouter:
        router = APIRouter()

        @router.get("", summary="Hierarchy Tree")
        async def hierarchy(node: NodeDep) -> dict:
            """The hierarchy the Earth cross-section filter draws, as a tree: `{separator, tree:
            [{name, ids?, children?}]}`."""
            tree, _, _ = load_hierarchy(node, self._options(node))
            return {"separator": SEPARATOR, "tree": tree}

        return router

    def frontend_config(self, node: NodeConfig) -> dict:
        return {**self._options(node).model_dump(), "separator": SEPARATOR}
