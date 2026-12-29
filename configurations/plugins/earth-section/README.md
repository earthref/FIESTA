# `earth-section` (RD)

A hierarchy filter drawn as a cross-section of the Earth. RD's contributions
are reservoirs that sit in the GERM reservoir hierarchy (Earth > Solid Earth >
Silicate Earth > Mantle > Depleted Mantle > ...). The sidebar entry (its
`label`, RD's **Reservoir**) opens a modal with a textbook cross-section of the
top half of the Earth, not to scale: the inner and outer core, the lower and
upper mantle with a plume, the oceanic crust with its sediments, a mid-ocean
ridge, hydrothermal vents, a hotspot island and a subducting slab, the
continental crust (lower, middle, upper) with an arc volcano, lakes, rivers,
an aquifer and an ice cap, the oceans (surface and deep water), life on land
and in the sea, and the troposphere and stratosphere.

Each drawn region is a node of the tree (the `regions` option). Hovering a
region names its node and counts it in the search; clicking it lists that node
and everything below it beside the drawing, as an expandable list with a
checkbox and a count per node, and a breadcrumb up to its ancestors. The first
levels of the tree are the drawing; the rest are that list. Buttons under the
drawing (`shortcuts`) open the parts the drawing cannot show (the Moon, the
planets, meteorites, a rock classification); **All** lists the whole tree.
Ticking a node picks it, with everything below it (its descendants show as
picked and cannot be ticked separately). Apply filters the search to the
records of every contribution at or below any picked node. Picks are chips
in the sidebar, counted.

## How it filters

At indexing (`derive_doc_values`, a core hook that hands a plugin the whole
record doc) each record doc gets the derived text column `column` (RD:
`reservoir_path`): the path of its contribution's node and of every ancestor
(`Earth`, `Earth > Hydrosphere`, `Earth > Hydrosphere > Seawater`, ...). A pick
is the core `<column>:"<path>"` query token, OR'd with the other picks, so one
token selects a node with all its descendants; the search API counts the
column as a facet (`search_facets`) for the modal's and chips' counts. Free
text matches it too (searching `Hydrosphere` finds every reservoir in it).

**Changing the tree file needs a `fiesta rebuild`** of the node's index (the
paths live in the search docs).

## The tree file

`<node folder>/<hierarchy>` (RD: `configurations/rd/reservoirs.json`):

```json
[
  {"name": "Earth", "ids": [42], "children": [
    {"name": "Atmosphere", "ids": [1], "children": [{"name": "Stratosphere"}]}
  ]}
]
```

`ids` are values of the contribution column `key_column` placed at that node
(RD: `germrd_reservoir_id`, the legacy reservoir ID); a node may have none (a
heading) or several, and an ID may sit at more than one node. Names may not
contain `>` or `"`. Same-named siblings would share a path, so the file merges
them. `GET /v2/{node}/plugins/earth-section` serves the tree to the modal.

RD's tree is the legacy GERMRD "Reservoir Data Model" page
(`earthref.org/GERMRD/datamodel/`, cached in `~/.cache/fiesta/sources/rd/datamodel.html`):
1,160 nodes under Earth, Moon, Solar System and Universe, 584 of them linked to
a reservoir. The 151 reservoirs added after that page was drawn were placed
at the unlinked node their name matches (`Bennett Co. Meteorite` at Iron
Meteorites > Bennett Co., `Depleted MORB Mantle Olivine` at DMM > Olivine,
`Lunar Mantle` at Moon > Mantle); every one of the 735 reservoirs sits in the
tree. Many nodes hold no reservoir (Biosphere, Aquifers, Cryosphere): they
are drawn and listed with a count of 0.

## Options (`plugins.earth-section` in the node YAML)

| Option | Default | What |
|---|---|---|
| `hierarchy` | `hierarchy.json` | the tree file in the node's configuration folder |
| `key_column` | `id` | the contribution column the tree's `ids` are values of (`id`: the contribution ID) |
| `column` | `hierarchy_path` | the derived text column (not a data-model column) |
| `label` | `Reservoir` | the sidebar filter's name (`search.pinned_filters` matches it) |
| `levels` | `[]` | search levels that show the filter (empty: every level) |
| `regions` | `{}` | drawn region → the path of the node it stands for (`Earth > Solid Earth > Core`); an unmapped region is drawn but inert. Regions: `inner_core`, `outer_core`, `lower_mantle`, `upper_mantle`, `mantle_plume`, `oceanic_crust`, `marine_sediments`, `subducted_crust`, `subducted_sediment`, `mid_ocean_ridge`, `ocean_island`, `lower_crust`, `middle_crust`, `upper_crust`, `continental_arc`, `deep_water`, `surface_water`, `hydrothermal_vents`, `rivers`, `lakes`, `glaciers`, `aquifers`, `precipitation`, `marine_biosphere`, `continental_biosphere`, `troposphere`, `stratosphere` |
| `shortcuts` | `[]` | node paths offered as buttons under the drawing |

The check (startup and every publication) loads the tree and refuses an
unknown region, a region or shortcut that is no node, a `key_column` that is
not a contribution column, a `column` that is a data-model column and an
unknown level. Two regions may stand for one node (RD: the inner and outer
core both for Core, the troposphere and stratosphere both for Atmosphere,
whose own nodes hold no reservoir); each keeps its textbook label.

| File | What |
|---|---|
| `plugin.py` | `EarthSectionPlugin`: options, the check, the tree's paths per key, the derived column, the tree route |
| `index.tsx` | the sidebar filter, its chips and the modal (drawing, status line, shortcuts, the node list) |
| `earth-section-drawing.tsx` | the SVG cross-section: regions, labels with leader lines, light and dark palettes |
| `earth-section-data.ts` | options, the tree from the route with each node's path |
| `test_earth_section.py` | RD's options, every reservoir placed, the paths on the search docs, the checks |
