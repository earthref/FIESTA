"""The column-split plugin: RD's Isotope and Ratio columns and the option checks."""

from pathlib import Path

import pytest

from fiesta.domain.parse import parse_text
from fiesta.domain.summarize import summarize
from fiesta.plugins import active_plugins, add_derived_values
from fiesta.plugins.column_split import ColumnSplitPlugin

SEEDS = Path(__file__).resolve().parents[2] / "rd" / "seeds"


def _with_options(node, options):
    merged = {**node.plugins["column-split"], **options}
    return node.model_copy(update={"plugins": {**node.plugins, "column-split": merged}})


def test_rd_splits_isotopes_and_ratios(rd_node):
    plugin = {p.name: p for p in active_plugins(rd_node)}["column-split"]
    assert plugin.derived_columns(rd_node) == {"isotope": "text", "ratio": "text"}
    rows = [
        {"element": "La", "quantity": "Element"},
        {"element": "143Nd/144Nd", "quantity": "Isotope"},
        {"element": "87Sr/86Sr", "quantity": "isotope"},
        {"element": "La[n]/Yb[n]", "quantity": "Ratio"},
        {"element": "", "quantity": "Ratio"},
        {"element": "Eu/Eu*"},
    ]
    assert plugin.derive_values(rd_node, "values", rows) == {
        "isotope": ["143Nd/144Nd", "87Sr/86Sr"],
        "ratio": ["La[n]/Yb[n]"],
    }
    assert plugin.derive_values(rd_node, "contribution", rows) == {}


def test_the_search_docs_carry_them(rd_node):
    # 847 Extreme Depleted D-MORB basalts has isotope ratios (the seeds' manifest).
    text = (SEEDS / "rd_contribution_847.txt").read_text()
    docs = summarize(rd_node, parse_text(text), {"id": 847})
    add_derived_values(rd_node, docs)
    contribution = next(d["summary"] for d in docs if d["type"] == "contribution")
    assert "143Nd/144Nd" in contribution["_all"]["isotope"]
    assert "La" not in contribution["_all"].get("isotope", [])
    values = [d["summary"] for d in docs if d["type"] == "values"]
    for v in values:
        quantity = v["values"].get("quantity")
        assert ("isotope" in v["_all"]) == (quantity == "Isotope")


def test_options_are_checked_against_the_node(rd_node):
    with pytest.raises(ValueError, match="Extra inputs"):
        active_plugins(_with_options(rd_node, {"colour": "red"}))
    with pytest.raises(ValueError, match="'rocks' is not a data model table"):
        active_plugins(_with_options(rd_node, {"table": "rocks"}))
    with pytest.raises(ValueError, match="is not a hierarchy level below"):
        options = {"table": "contribution", "column": "reservoir", "by": "citations"}
        active_plugins(_with_options(rd_node, options))
    with pytest.raises(ValueError, match=r"\['kind'\] are not values columns"):
        active_plugins(_with_options(rd_node, {"by": "kind"}))
    with pytest.raises(ValueError, match=r"derived \['unit'\] are data-model columns"):
        active_plugins(_with_options(rd_node, {"split": {"unit": "Isotope"}}))
    with pytest.raises(ValueError, match="names no derived column"):
        active_plugins(_with_options(rd_node, {"split": {}}))
    assert ColumnSplitPlugin().description
