"""The kd-plots plugin: options, the KdD activation and the option checks."""

import pytest

from fiesta.plugins import active_plugins
from fiesta.plugins.kd_plots import KdPlotsOptions


def _with_options(node, options):
    return node.model_copy(update={"plugins": {**node.plugins, "kd-plots": options}})


def test_kdd_activates_kd_plots(kdd_node):
    plugins = {p.name: p for p in active_plugins(kdd_node)}
    assert "kd-plots" in plugins
    plugin = plugins["kd-plots"]
    assert plugin.options(kdd_node) == KdPlotsOptions()
    config = plugin.frontend_config(kdd_node)
    assert config["levels"] == ["Partition Coefficients"]
    assert config["kd_low"] == "kd_low"
    assert config["labels"]["minerals"] == "Minerals"


def test_options_are_checked_against_the_node(kdd_node):
    with pytest.raises(ValueError, match="Extra inputs"):
        active_plugins(_with_options(kdd_node, {"colour": "red"}))
    with pytest.raises(ValueError, match="'rocks' is not a data model table"):
        active_plugins(_with_options(kdd_node, {"table": "rocks"}))
    with pytest.raises(ValueError, match=r"\['phase'\] are not kds columns"):
        active_plugins(_with_options(kdd_node, {"pattern_columns": ["minerals", "phase"]}))
    with pytest.raises(ValueError, match="not search levels"):
        active_plugins(_with_options(kdd_node, {"levels": ["Elements"]}))
    with pytest.raises(ValueError, match="do not search the 'kds' table"):
        active_plugins(_with_options(kdd_node, {"levels": ["Contributions"]}))


def test_rd_plots_concentrations(rd_node):
    plugin = {p.name: p for p in active_plugins(rd_node)}["kd-plots"]
    options = plugin.options(rd_node)
    assert options.quantity == "Concentration" and options.label == "Plots"
    assert options.views == ["spider", "distribution"]
    assert options.unit == "unit" and options.to_unit == "ppm"
    config = plugin.frontend_config(rd_node)
    assert config["where"] == {"quantity": "Element"}
    assert config["normalizations"][0] == {
        "label": "CI chondrite (McDonough & Sun 1995)",
        "contribution": "49",
        "where": {"citation": "McDonough & Sun 1995"},
    }
    assert config["labels"] == {"reservoir": "Reservoir", "citation": "Citation"}


def test_concentration_options_are_checked(rd_node):
    def rd(options):
        return _with_options(rd_node, {**rd_node.plugins["kd-plots"], **options})

    with pytest.raises(ValueError, match="to_unit 'mol/kg' is not a known unit"):
        active_plugins(rd({"to_unit": "mol/kg"}))
    with pytest.raises(ValueError, match=r"\['kind'\] are not values columns"):
        active_plugins(rd({"where": {"kind": "Element"}}))
    with pytest.raises(ValueError, match=r"\['units'\] are not values columns"):
        active_plugins(rd({"unit": "units"}))
    with pytest.raises(ValueError, match="views"):
        active_plugins(rd({"views": []}))
    with pytest.raises(ValueError, match="views"):
        active_plugins(rd({"views": ["ternary"]}))
