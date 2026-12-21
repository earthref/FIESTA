"""The earth-section plugin: RD's options, its reservoir tree, the derived
path column on the search docs and the option checks."""

from pathlib import Path

import pytest

from fiesta.apps.routers.search import _facet_names
from fiesta.domain.parse import parse_text
from fiesta.domain.summarize import summarize
from fiesta.plugins import active_plugins, add_derived_values
from fiesta.plugins.earth_section import REGIONS, EarthSectionPlugin, load_hierarchy

SEEDS = Path(__file__).resolve().parents[2] / "rd" / "seeds"


def _with_options(node, options):
    merged = {**node.plugins["earth-section"], **options}
    return node.model_copy(update={"plugins": {**node.plugins, "earth-section": merged}})


def test_rd_activates_the_cross_section(rd_node):
    plugin = {p.name: p for p in active_plugins(rd_node)}["earth-section"]
    config = plugin.frontend_config(rd_node)
    assert config["label"] == "Reservoir"
    assert config["column"] == "reservoir_path"
    assert config["separator"] == " > "
    assert config["regions"]["inner_core"] == "Earth > Solid Earth > Core"
    assert set(config["regions"]) <= set(REGIONS)
    # The search API counts the derived column, for the modal's counts.
    assert "reservoir_path" in _facet_names(rd_node, "values", False, ["reservoir_path"])


def test_every_legacy_reservoir_sits_in_the_tree(rd_node):
    plugin = EarthSectionPlugin()
    tree, paths, every = load_hierarchy(rd_node, plugin.options(rd_node))
    assert [root["name"] for root in tree] == ["Earth", "Moon", "Solar System", "Universe"]
    # 735 legacy reservoirs (configurations/rd/README.md), each placed.
    assert len(paths) == 735
    assert paths["682"] == (
        "Earth",
        "Earth > Hydrosphere",
        "Earth > Hydrosphere > Seawater",
        "Earth > Hydrosphere > Seawater > Atlantic",
    )
    # A node's own reservoir: Seawater (6) sits at the node, not below it.
    assert paths["6"][-1] == "Earth > Hydrosphere > Seawater"
    assert "Solar System > Sun > Solar Wind" in every


def test_record_docs_carry_their_reservoir_paths(rd_node):
    text = (SEEDS / "rd_contribution_682.txt").read_text()
    docs = summarize(rd_node, parse_text(text), {"id": 682})
    add_derived_values(rd_node, docs)
    values = [d["summary"] for d in docs if d["type"] == "values"]
    atlantic = [
        "Earth",
        "Earth > Hydrosphere",
        "Earth > Hydrosphere > Seawater",
        "Earth > Hydrosphere > Seawater > Atlantic",
    ]
    assert values and all(v["_all"]["reservoir_path"] == atlantic for v in values)
    contribution = next(d["summary"] for d in docs if d["type"] == "contribution")
    assert "Earth > Hydrosphere" in contribution["_all"]["reservoir_path"]


def test_a_contribution_outside_the_tree_gets_no_path(rd_node):
    doc = {"type": "values", "summary": {"contribution": {"germrd_reservoir_id": 99999}}}
    assert EarthSectionPlugin().derive_doc_values(rd_node, doc) == {}
    whole = {"type": "values", "summary": {"contribution": {"germrd_reservoir_id": 30.0}}}
    paths = EarthSectionPlugin().derive_doc_values(rd_node, whole)["reservoir_path"]
    assert paths[-1] == "Earth > Solid Earth > Silicate Earth > Mantle > Primitive Mantle"


def test_options_are_checked_against_the_node(rd_node):
    with pytest.raises(ValueError, match="Extra inputs"):
        active_plugins(_with_options(rd_node, {"colour": "red"}))
    with pytest.raises(ValueError, match=r"\['crust'\] are not drawn regions"):
        active_plugins(_with_options(rd_node, {"regions": {"crust": "Earth"}}))
    with pytest.raises(ValueError, match="are not nodes of reservoirs.json"):
        active_plugins(_with_options(rd_node, {"regions": {"inner_core": "Earth > Core"}}))
    with pytest.raises(ValueError, match="'reservoir_code' is not a contribution column"):
        active_plugins(_with_options(rd_node, {"key_column": "reservoir_code"}))
    with pytest.raises(ValueError, match="derived 'element' is a data-model column"):
        active_plugins(_with_options(rd_node, {"column": "element"}))
    with pytest.raises(ValueError, match="rd/missing.json is missing"):
        active_plugins(_with_options(rd_node, {"hierarchy": "missing.json"}))
    with pytest.raises(ValueError, match="not search levels"):
        active_plugins(_with_options(rd_node, {"levels": ["Reservoirs"]}))
