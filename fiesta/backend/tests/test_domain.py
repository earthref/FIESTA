import pytest
from _paths import CONFIG_DIR

from fiesta.domain.compare import changed_rows, issue_rows
from fiesta.domain.parse import (
    ParsedContribution,
    ParseError,
    export_text,
    parse_text,
    set_table_values,
    stamp_ids,
)
from fiesta.domain.summarize import summarize
from fiesta.domain.validate import guess_data_model_version, validate_contribution
from fiesta.nodeconfig import load_deployment
from fiesta.search.queries import CONTRIBUTION_FACETS

# Longitudes are 0-360 per the MagIC data model (min 0.0).
MAGIC_TEXT = """tab delimited\tcontribution
id\tversion\tdata_model_version\treference\tlab_names
12345\t1\t3.0\t10.1029/93JB00024\tPaleomagnetic Laboratory (AGICO Inc., Czech Republic)
>>>>>>>>>>
tab delimited\tlocations
location\tlocation_type\tgeologic_classes\tlithologies\tage\tage_unit\tlat_s\tlat_n\tlon_w\tlon_e
Hawaii\tOutcrop\tIgneous\tBasalt\t0.5\tMa\t19.0\t20.3\t203.9\t205.2
>>>>>>>>>>
tab delimited\tsites
site\tlocation\tcitations\tgeologic_types\tgeologic_classes\tlithologies\tage\tage_unit\tlat\tlon\tmethod_codes
HW01\tHawaii\tThis study\tLava Flow\tIgneous\tBasalt\t0.5\tMa\t19.5\t204.5\tLP-DC3:LP-HYS
HW02\tHawaii\tThis study\tLava Flow\tIgneous\tBasalt\t0.5\tMa\t19.7\t204.6\tLP-DC3
"""


def test_parse_roundtrip(magic_node):
    parsed = parse_text(MAGIC_TEXT)
    assert set(parsed.tables) == {"contribution", "locations", "sites"}
    assert parsed.row_count("sites") == 2
    assert parsed.tables["sites"][0]["site"] == "HW01"

    model = magic_node.load_data_model("3.0")
    text = export_text(parsed, model)
    reparsed = parse_text(text)
    assert reparsed.tables == parsed.tables


def test_parse_rejects_garbage():
    with pytest.raises(ParseError):
        parse_text("not a valid header\nfoo\tbar\n")


def test_parse_empty_column_name():
    # A trailing tab in the header is not a column; a blank header cell over real
    # values (legacy MagIC 11881) keeps them under a placeholder that validation
    # reports as unrecognized, rather than losing the row or the contribution.
    parsed = parse_text("tab delimited\tsites\nsite\tlat\t\nHW01\t1.5\t\n")
    assert parsed.tables["sites"] == [{"site": "HW01", "lat": "1.5"}]
    parsed = parse_text("tab delimited\tsites\nsite\t\tlat\nHW01\tx\t1.5\n")
    assert parsed.tables["sites"] == [{"site": "HW01", "_unnamed_2": "x", "lat": "1.5"}]


def test_stamp_ids(magic_node):
    model = magic_node.load_data_model("3.0")
    text = stamp_ids(MAGIC_TEXT + ">>>>>>>>>>\ntab delimited\tnot_a_table\na\nb\n", 777, model)
    parsed = parse_text(text)
    assert parsed.tables["contribution"][0]["id"] == "777"
    assert [(r["contribution_id"], r["row_id"]) for r in parsed.tables["locations"]] == [
        ("777", "1")
    ]
    assert [(r["contribution_id"], r["row_id"]) for r in parsed.tables["sites"]] == [
        ("777", "2"),
        ("777", "3"),
    ]
    assert text.split("\n")[5] == "contribution_id\trow_id\tlocation\tlocation_type" + (
        MAGIC_TEXT.split("\n")[5].removeprefix("location\tlocation_type")
    )
    assert parsed.tables["not_a_table"] == [{"a": "b"}]
    stamped = parse_text(stamp_ids(MAGIC_TEXT, 777, model))
    assert validate_contribution(magic_node, stamped).errors == []
    # Stamping a download again (e.g. as a new version) overwrites, never adds.
    restamped = parse_text(stamp_ids(text, 778, model))
    assert restamped.tables["sites"][1] == {**parsed.tables["sites"][1], "contribution_id": "778"}
    docs = summarize(magic_node, parsed, {"id": 777})
    assert all("row_id" not in d["summary"]["_all"] for d in docs if "_all" in d["summary"])
    # A model that does not declare the columns (MagIC 2.5 sites) is left alone.
    legacy = "tab delimited\ter_sites\ner_site_name\nHW01\n"
    assert stamp_ids(legacy, 777, magic_node.load_data_model("2.5")) == legacy


def test_guess_version(magic_node):
    assert guess_data_model_version(magic_node, parse_text(MAGIC_TEXT)) == "3.0"


def test_validate_accepts_good_contribution(magic_node):
    report = validate_contribution(magic_node, parse_text(MAGIC_TEXT))
    assert report.errors == []


def test_validate_flags_bad_column_value_and_table(magic_node):
    bad = (
        MAGIC_TEXT
        + """>>>>>>>>>>
tab delimited\tsites
site\tlocation\tlat\tnot_a_real_column
HW03\tHawaii\tnot-a-number\tx
>>>>>>>>>>
tab delimited\tnot_a_table
foo
bar
"""
    )
    report = validate_contribution(magic_node, parse_text(bad))
    messages = " | ".join(e.message for e in report.errors)
    assert "not_a_real_column" in messages
    assert "not-a-number" in messages
    assert "not_a_table" in messages


def test_validate_controlled_vocabulary(magic_node):
    bad = MAGIC_TEXT.replace("Igneous", "NotARealGeologicClass")
    report = validate_contribution(magic_node, parse_text(bad))
    assert any("NotARealGeologicClass" in e.message for e in report.errors)


def test_summarize_docs(magic_node):
    parsed = parse_text(MAGIC_TEXT)
    meta = {
        "id": 12345,
        "version": 1,
        "_contributor": "Test User",
        "_contributor_id": 1,
        "_private_key": "k",
        "_is_activated": True,
        "_is_latest": True,
    }
    docs = summarize(magic_node, parsed, meta)
    by_type = {}
    for doc in docs:
        by_type.setdefault(doc["type"], []).append(doc)
    assert len(by_type["contribution"]) == 1
    assert len(by_type["locations"]) == 1
    assert len(by_type["sites"]) == 2

    contribution = by_type["contribution"][0]
    assert contribution["summary"]["sites"]["_n_results"] == 2
    assert contribution["summary"]["contribution"]["_is_latest"] is True
    # method_codes from site rows roll up into the contribution-level _all
    assert "LP-DC3" in contribution["summary"]["_all"]["method_codes"]
    site_doc = by_type["sites"][0]
    assert site_doc["summary"]["_all"]["_geo_point"] == {"lat": 19.5, "lon": -155.5}


def test_contribution_jsonld(magic_node):
    from fiesta.domain.jsonld import contribution_jsonld

    meta = {
        "id": 12345,
        "version": 2,
        "timestamp": "2026-01-02T03:04:05+00:00",
        "_contributor": "Test User",
        "_private_key": "secret-key",
        "_is_activated": True,
        "_is_latest": True,
        "_reference": {
            "title": "Paleomagnetism of <i>Hawaiian</i> lavas",
            "doi": "10.1029/93JB00024",
            "year": 1993,
            "authors": [{"given": "Ann", "family": "Smith", "_orcid": "0000-0002-1825-0097"}],
        },
    }
    docs = summarize(magic_node, parse_text(MAGIC_TEXT), meta)
    doc = next(d for d in docs if d["type"] == "contribution")
    data = contribution_jsonld(
        magic_node,
        doc,
        landing_url="https://earthref.org/MagIC/12345",
        catalog_url="https://earthref.org/MagIC",
        download_url="https://api.example/v2/magic/contributions/12345/download",
    )
    assert data["@type"] == "Dataset"
    assert data["@id"] == data["url"] == "https://earthref.org/MagIC/12345"
    assert data["identifier"]["value"] == "doi:10.7288/V4/MAGIC/12345"
    assert data["name"] == "Paleomagnetism of Hawaiian lavas (MagIC contribution 12345)"
    assert data["provider"]["identifier"].endswith("r3d100011910")
    assert data["creator"][0]["@id"] == "https://orcid.org/0000-0002-1825-0097"
    assert data["citation"]["@id"] == "https://doi.org/10.1029/93JB00024"
    assert "1 location and 2 sites" in data["description"]
    assert {"Basalt", "Lava Flow"} <= set(data["keywords"])
    assert "Ma" not in data["keywords"]  # a unit column's value
    assert data["spatialCoverage"]["geo"][0]["@type"] == "GeoShape"
    # Workflow fields never leak, and a private contribution gets no DOI.
    assert "secret-key" not in str(data)
    private = {**doc, "summary": {**doc["summary"]}}
    private["summary"]["contribution"] = {**meta, "_is_activated": False}
    assert "identifier" not in contribution_jsonld(
        magic_node, private, landing_url="x", catalog_url="y"
    )


def test_jsonld_funding_grants():
    from fiesta.domain.jsonld import _funding

    cell = 'NSF EAR-1[https://nsf.gov/a?b=1]:"Plan: B"[https://x.org/2]:Unlinked grant'
    assert _funding(cell) == [
        {
            "@type": "MonetaryGrant",
            "name": "NSF EAR-1",
            "@id": "https://nsf.gov/a?b=1",
            "url": "https://nsf.gov/a?b=1",
        },
        {
            "@type": "MonetaryGrant",
            "name": "Plan: B",
            "@id": "https://x.org/2",
            "url": "https://x.org/2",
        },
        {"@type": "MonetaryGrant", "name": "Unlinked grant"},
    ]


def test_summarize_places_other_bodies(magic_node):
    # A lunar location's sites (and a sample below one, by its site) are on
    # the Moon: _body_point, never _geo_point, so Earth's filters skip them.
    text = "\n>>>>>>>>>>\n".join(
        [
            _tab_block("contribution", ["id"], [{"id": 1}]),
            _tab_block(
                "locations",
                ["location", "location_type", "lat", "lon"],
                [
                    {"location": "Hawaii", "location_type": "Outcrop", "lat": 19.5, "lon": 204.5},
                    {"location": "Apollo 11", "location_type": "Lunar", "lat": 0.67, "lon": 23.47},
                ],
            ),
            _tab_block(
                "sites",
                ["site", "location", "lat", "lon"],
                [
                    {"site": "HW01", "location": "Hawaii", "lat": 19.5, "lon": 204.5},
                    {"site": "10020", "location": "Apollo 11", "lat": 0.67, "lon": 23.47},
                ],
            ),
            _tab_block("samples", ["sample", "site"], [{"sample": "10020,1", "site": "10020"}]),
        ]
    )
    docs = summarize(magic_node, parse_text(text), {"id": 1})
    by_name = {
        (d["type"], d["summary"][d["type"]].get(d["type"].removesuffix("s"))): d["summary"]["_all"]
        for d in docs
        if d["type"] != "contribution"
    }
    moon = {"lat": 0.67, "lon": 23.47, "body": "moon"}
    for key in [("locations", "Apollo 11"), ("sites", "10020")]:
        assert by_name[key]["_body_point"] == moon
        assert "_geo_point" not in by_name[key]
    # Positioned by its site, on its site's body.
    assert by_name[("samples", "10020,1")]["_body_point"] == moon
    assert by_name[("sites", "HW01")]["_geo_point"] == {"lat": 19.5, "lon": -155.5}
    contribution = docs[0]["summary"]["_all"]
    assert contribution["_body_point"] == [moon]
    assert all("body" not in p for p in contribution["_geo_point"])


def test_summarize_groups_a_records_rows(magic_node):
    # A specimen's rows (e.g. a hysteresis and an anisotropy result) are one
    # doc, as in the legacy index: Summaries count records, Data their rows.
    text = "\n>>>>>>>>>>\n".join(
        [
            _tab_block(
                "contribution",
                ["id", "data_model_version"],
                [{"id": 1, "data_model_version": "3.0"}],
            ),
            _tab_block(
                "specimens",
                ["specimen", "sample", "method_codes", "hyst_bc", "aniso_type"],
                [
                    {"specimen": "S1", "sample": "A", "method_codes": "LP-HYS", "hyst_bc": "0.01"},
                    {
                        "specimen": "S1",
                        "sample": "A",
                        "method_codes": "LP-AN-MS",
                        "aniso_type": "AMS",
                    },
                    {"specimen": "S2", "sample": "A", "method_codes": "LP-HYS"},
                    {"specimen": "", "sample": "A"},
                ],
            ),
        ]
    )
    docs = [
        d for d in summarize(magic_node, parse_text(text), {"id": 1}) if d["type"] == "specimens"
    ]
    assert [len(d["rows"]) for d in docs] == [2, 1, 1]
    s1 = docs[0]["summary"]
    assert s1["specimens"]["_n_results"] == 2
    # Each column's first value, from whichever row has it.
    assert (s1["specimens"]["hyst_bc"], s1["specimens"]["aniso_type"]) == ("0.01", "AMS")
    assert s1["_all"]["method_codes"] == ["LP-AN-MS", "LP-HYS"]


def test_summarize_inherits_geography(magic_node):
    # A sample and a specimen show (and filter on) the geography of the site
    # and location above them, as the legacy summaries inherited their parents'.
    text = "\n>>>>>>>>>>\n".join(
        [
            _tab_block(
                "contribution",
                ["id", "data_model_version"],
                [{"id": 1, "data_model_version": "3.0"}],
            ),
            _tab_block(
                "locations",
                ["location", "country", "plate_blocks"],
                [{"location": "Hawaii", "country": "United States", "plate_blocks": "Pacific"}],
            ),
            _tab_block("sites", ["site", "location"], [{"site": "HW01", "location": "Hawaii"}]),
            _tab_block("samples", ["sample", "site"], [{"sample": "HW01a", "site": "HW01"}]),
            _tab_block(
                "specimens",
                ["specimen", "sample", "method_codes"],
                [
                    {"specimen": "HW01a1", "sample": "HW01a", "method_codes": "LP-HYS"},
                    {"specimen": "X1", "sample": "elsewhere"},
                ],
            ),
        ]
    )
    docs = summarize(magic_node, parse_text(text), {"id": 1})
    alls = {(d["type"], d["rows"][0].get(d["type"][:-1])): d["summary"]["_all"] for d in docs[1:]}
    for record in (("sites", "HW01"), ("samples", "HW01a"), ("specimens", "HW01a1")):
        geography = {k: alls[record].get(k) for k in ("location", "country", "plate_blocks")}
        assert geography == {
            "location": ["Hawaii"],
            "country": ["United States"],
            "plate_blocks": ["Pacific"],
        }, record
    # Only geography is inherited, and only from a record it names.
    assert "method_codes" not in alls[("samples", "HW01a")]
    assert "country" not in alls[("specimens", "X1")]


def test_summarize_inherits_configured_columns():
    # CDR's `search.inherit: [cruise]`: a section takes its core's cruise and a
    # measurement its section's, though neither table has the column.
    node = load_deployment(CONFIG_DIR / "cdr.yaml").node_for("cdr")
    text = "\n>>>>>>>>>>\n".join(
        [
            _tab_block(
                "contribution",
                ["id", "data_model_version"],
                [{"id": 1, "data_model_version": "1.0"}],
            ),
            _tab_block("cores", ["core", "cruise"], [{"core": "C1", "cruise": "AMAT02"}]),
            _tab_block("sections", ["section", "core"], [{"section": "C1-1", "core": "C1"}]),
            _tab_block(
                "measurements",
                ["section", "depth"],
                [{"section": "C1-1", "depth": "1"}, {"section": "elsewhere", "depth": "2"}],
            ),
        ]
    )
    docs = summarize(node, parse_text(text), {"id": 1})
    cruises = [(d["type"], d["summary"]["_all"].get("cruise")) for d in docs[1:]]
    assert ("sections", ["AMAT02"]) in cruises
    assert sorted(c or [] for t, c in cruises if t == "measurements") == [[], ["AMAT02"]]
    assert "cruise" in node.text_columns("measurements")


def test_summarize_writes_number_columns(magic_node):
    """summary._num: a record's data-model number columns as numbers (text and
    blanks skipped, ids left out), ages in years BP by their age_unit (years
    AD: 1950 - year, low and high swapped; sigma only scaled; an unknown unit
    left out), and on the contribution doc every level's."""
    text = "\n>>>>>>>>>>\n".join(
        [
            _tab_block(
                "contribution",
                ["id", "data_model_version"],
                [{"id": 1, "data_model_version": "3.0"}],
            ),
            _tab_block(
                "sites",
                ["site", "age", "age_sigma", "age_low", "age_high", "age_unit", "dir_inc"],
                [
                    {
                        "site": "A",
                        "age": "2",
                        "age_sigma": "0.5",
                        "age_unit": "Ma",
                        "dir_inc": "45",
                    },
                    {"site": "A", "age": "1.5", "age_unit": "Ma", "dir_inc": "not a number"},
                    {
                        "site": "B",
                        "age_low": "1000",
                        "age_high": "1500",
                        "age_sigma": "10",
                        "age_unit": "Years AD (+/-)",
                        "dir_inc": "-30",
                    },
                    {"site": "C", "age": "3", "age_unit": "Moons", "dir_inc": ""},
                ],
            ),
            _tab_block(
                "specimens", ["specimen", "int_abs"], [{"specimen": "S", "int_abs": "4e-05"}]
            ),
        ]
    )
    docs = summarize(magic_node, parse_text(text), {"id": 1})
    by_name = {d["rows"][0].get("site") or d["rows"][0].get("specimen"): d for d in docs[1:]}
    assert by_name["A"]["summary"]["_num"] == {
        "age": [1.5e6, 2e6],
        "age_sigma": [5e5],
        "dir_inc": [45.0],
    }
    assert by_name["B"]["summary"]["_num"] == {
        "age_low": [450.0],
        "age_high": [950.0],
        "age_sigma": [10.0],
        "dir_inc": [-30.0],
    }
    assert "_num" not in by_name["C"]["summary"]
    assert by_name["S"]["summary"]["_num"] == {"int_abs": [4e-05]}
    contribution = docs[0]["summary"]["_num"]
    assert contribution["age"] == [1.5e6, 2e6] and contribution["int_abs"] == [4e-05]
    assert contribution["dir_inc"] == [-30.0, 45.0]
    # The merged row stays text.
    assert by_name["A"]["summary"]["sites"]["age"] == "2"


def test_summarize_writes_age_intervals(magic_node):
    """summary._interval.age: each row's ages as one interval in years BP
    whatever its unit (bounds, else age +/- 2 sigma, else the age; a side
    without either open), a record without ages of its own taking those of
    the records below it, an ages row its most specific record's, the
    contribution every row's; one row's converted columns and contributed
    text as `detail`."""
    from fiesta.domain.parse import ParsedContribution

    parsed = ParsedContribution(
        tables={
            "contribution": [{"id": "1"}],
            "locations": [
                {"location": "L1"},
                {"location": "L2", "age_low": "1", "age_high": "3", "age_unit": "Ma"},
            ],
            "sites": [
                {"site": "S1", "location": "L1", "age": "500", "age_sigma": "10", "age_unit": "ka"},
                {"site": "S2", "location": "L1", "age": "1500", "age_unit": "Years AD (+/-)"},
                {"site": "S3", "location": "L1", "age_high": "120", "age_unit": "Ma"},
                {"site": "S4", "location": "L2", "age": "2", "age_unit": "Moons"},
            ],
            "samples": [{"sample": "A1", "site": "S1"}],
            "ages": [{"sample": "A1", "age": "0.48", "age_sigma": "0.01", "age_unit": "Ma"}],
        }
    )
    docs = summarize(magic_node, parsed, {"id": 1})
    by_name = {
        (d["type"], d["summary"][d["type"]].get(d["type"].removesuffix("s"))): d["summary"]
        .get("_interval", {})
        .get("age")
        for d in docs[1:]
    }
    s1 = by_name[("sites", "S1")]
    assert s1["range"] == [{"gte": 480000.0, "lte": 520000.0}] and s1["mid"] == 500000.0
    assert s1["detail"] == {"value": 500000.0, "sigma": 10000.0, "contributed": "500 ± 10 ka"}
    # The shown span leaves the sigma window out; the histogram's values keep it.
    assert (s1["min"], s1["max"]) == (500000.0, 500000.0)
    assert s1["values"] == [480000.0, 500000.0, 520000.0]
    assert by_name[("sites", "S2")]["range"] == [{"gte": 450.0, "lte": 450.0}]
    s3 = by_name[("sites", "S3")]
    assert s3["range"] == [{"lte": 1.2e8}] and s3["open_low"] and not s3["open_high"]
    assert s3["detail"]["contributed"] == "< 120 Ma"
    assert by_name[("sites", "S4")] is None
    # L1 has no ages: its sites' and their samples' (S3's open range takes in
    # the others).
    l1 = by_name[("locations", "L1")]
    assert l1["n"] == 4 and l1["range"] == [{"lte": 1.2e8}] and "detail" not in l1
    assert (l1["min"], l1["max"]) == (450.0, 1.2e8)
    # L2 has its own; its site's unknown unit is left out.
    assert by_name[("locations", "L2")]["range"] == [{"gte": 1e6, "lte": 3e6}]
    assert by_name[("samples", "A1")]["range"] == [{"gte": 460000.0, "lte": 500000.0}]
    contribution = docs[0]["summary"]["_interval"]["age"]
    assert contribution["n"] == 5 and contribution["max"] == 1.2e8


def test_age_intervals_merge_and_cap():
    from fiesta.domain import summarize as module
    from fiesta.nodeconfig import UnitConversion

    assert module._merge_ranges([(5, 6), (1, 3), (2, 4)], 10) == [(1, 4), (5, 6)]
    # Past the cap the closest are merged: the widest gaps stay.
    assert module._merge_ranges([(0, 1), (2, 3), (10, 11), (100, 101)], 2) == [
        (0, 11),
        (100, 101),
    ]
    conversion = UnitConversion(
        unit_column="u",
        columns=["v", "lo", "hi"],
        scaled=["s1", "s2"],
        bounds=("lo", "hi"),
        factors={"Ma": 1e6},
        interval={"name": "age", "value": "v", "sigma": ["s1", "s2"]},
    )
    # The first sigma with a value; a missing end from the value.
    got = conversion.interval_of({"u": "Ma", "v": "10", "s2": "1", "lo": "7"})
    assert (got.low, got.high, got.best) == (7e6, 12e6, 10e6)
    assert got.detail["contributed"] == "10 ± 1 Ma (> 7)"
    assert conversion.interval_of({"u": "Ma"}) is None
    # A negative sigma is a size all the same.
    got = conversion.interval_of({"u": "Ma", "v": "10", "s1": "-1"})
    assert (got.low, got.high, got.detail["sigma"]) == (8e6, 12e6, 1e6)
    with pytest.raises(ValueError, match="sigma"):
        UnitConversion(
            unit_column="u", columns=["v"], factors={}, interval={"name": "a", "sigma": "x"}
        )


def test_age_intervals_after_1950_and_single_ad_bounds(magic_node):
    """Years AD run the other way from years BP: a lone age_high of 1600 AD
    (no later than it) is a lower bound of 350 years BP (no younger), a lone
    age_low an upper one; ages after 1950 are negative years BP and keep
    their whole sigma window, while a window of an age before 1950 stops at
    the present (a young K-Ar age's 2 sigma never reaches into the future)."""
    (conversion,) = magic_node.search.intervals

    def interval(**row):
        got = conversion.interval_of(row)
        return got and (got.low, got.high, got.best)

    ad = "Years AD (+/-)"
    assert interval(age_high="1600", age_unit=ad) == (350.0, None, 350.0)
    assert interval(age_low="1500", age_unit=ad) == (None, 450.0, 450.0)
    assert interval(age_low="1500", age_high="1600", age_unit=ad) == (350.0, 450.0, 400.0)
    assert conversion.convert({"age_high": "1600", "age_unit": ad}) == {"age_low": 350.0}
    got = conversion.interval_of({"age_high": "1600", "age_unit": ad})
    assert got.detail == {"low": 350.0, "contributed": "< 1600 Years AD (+/-)"}
    # A 2010 AD flow: -60 years BP, its window either side.
    assert interval(age="2010", age_sigma="5", age_unit=ad) == (-70.0, -50.0, -60.0)
    # 0.02 ± 0.015 Ma: 0 – 0.05 Ma, not from -10 ka; stated bounds as stated.
    assert interval(age="0.02", age_sigma="0.015", age_unit="Ma") == (0.0, 50000.0, 20000.0)
    assert interval(age="100", age_sigma="60", age_unit="Years BP") == (0.0, 220.0, 100.0)
    assert interval(age_low="-0.0001", age_high="0.001", age_unit="Ma") == (-100.0, 1000.0, 450.0)


def test_karar_measurement_step_ages_are_not_record_ages(karar_node):
    """KArAr's age interval comes from specimens and experiments only: a
    measurement's age is one heating step's apparent age, so it neither
    widens its specimen's (or sample's, or the contribution's) ages nor
    lets the Age filter match them by a stray step."""
    parsed = parse_text((CONFIG_DIR / "karar" / "seeds" / "typical-1.txt").read_text())
    steps = [float(r["age"]) for r in parsed.tables["measurements"] if r.get("age")]
    assert steps and min(steps) > 10  # 12.1 – 12.6 Ma steps
    docs = summarize(karar_node, parsed, {"id": 1})
    for doc in docs:
        block = doc["summary"].get("_interval", {}).get("age")
        if doc["type"] == "measurements":
            assert block is None
        elif block:
            assert block["max"] < 10e6, (doc["type"], block)
    contribution = docs[0]["summary"]["_interval"]["age"]
    # The specimen's 1.678 ± 1.5 Ma and the experiment's 0.9287 ± 1.5 Ma, their
    # 2 sigma windows stopping at the present.
    assert contribution["range"] == [{"gte": 0.0, "lte": 4.678e6}]
    assert contribution["n"] == 2


def test_number_columns_cap_keeps_the_ends(magic_node):
    from fiesta.domain import summarize as module

    numbers = module._Numbers()
    for value in range(module.MAX_ALL_VALUES + 100):
        numbers.add("x", float(value))
    numbers.add("x", -1.0)
    values = numbers.finalize()["x"]
    assert len(values) == module.MAX_ALL_VALUES + 2
    assert values[0] == -1.0 and values[-1] == module.MAX_ALL_VALUES + 99
    # The contribution's number columns are every level's; ids are not numbers.
    assert "age" in magic_node.number_columns("sites")
    assert "row_id" not in magic_node.number_columns("sites")
    assert set(magic_node.number_columns("specimens")) <= set(
        magic_node.number_columns("contribution")
    )


def test_number_columns_are_mapped_as_doubles():
    from fiesta.search.index import INDEX_BODY

    templates = INDEX_BODY["mappings"]["dynamic_templates"]
    first = next(iter(templates[0].values()))
    # Ahead of the string template, whatever a column's first value looks like.
    assert first == {"path_match": "summary._num.*", "mapping": {"type": "double"}}


def _age_color(node):
    """A map color of the `age` column by its age_unit, on the node's unit
    conversions (magic.yaml's Age colors by summary._interval.age.mid)."""
    from fiesta.nodeconfig import SearchConfig

    return SearchConfig(
        index="x",
        levels=[],
        map_colors=[{"label": "Age", "field": "age", "unit_column": "age_unit"}],
        unit_conversions=node.search.unit_conversions,
    ).map_colors[0]


def test_unit_conversions_are_node_configuration(magic_node):
    from fiesta.nodeconfig import UnitConversion

    age = _age_color(magic_node)
    # The map color takes its factors from search.unit_conversions.
    assert age.unit_factors["Ga"] == 1e9 and age.unit_offsets["Years AD (+/-)"] == 1950
    assert magic_node.public_config()["number_units"]["age_low"] == "years BP"
    conversion = UnitConversion(unit_column="u", columns=["v"], scaled=["s"], factors={"k": 1000.0})
    assert conversion.convert({"u": "k", "v": "2", "s": "x"}) == {"v": 2000.0}
    assert conversion.convert({"u": "?", "v": "2"}) == {}
    with pytest.raises(ValueError, match="bounds"):
        UnitConversion(unit_column="u", columns=["v"], bounds=("v", "w"), factors={})


def test_summarize_writes_columns_with_data(magic_node):
    """summary._has: per table the data-model columns with a value in a doc's
    rows (blanks and the row stamps left out), a record's taking those of the
    records below it that name it, the contribution's every table's (ages
    too), and `_any` their union."""
    text = "\n>>>>>>>>>>\n".join(
        [
            _tab_block(
                "contribution",
                ["id", "data_model_version"],
                [{"id": 1, "data_model_version": "3.0"}],
            ),
            _tab_block("locations", ["location", "location_type"], [{"location": "L"}]),
            _tab_block(
                "sites",
                ["site", "location", "int_abs", "dir_dec", "row_id"],
                [
                    {"site": "A", "location": "L", "int_abs": "4e-05", "row_id": "1"},
                    {"site": "A", "location": "L", "dir_dec": " ", "row_id": "2"},
                    {"site": "B", "location": "L", "dir_dec": "10", "row_id": "3"},
                ],
            ),
            _tab_block(
                "samples",
                ["sample", "site", "azimuth"],
                [{"sample": "S", "site": "A", "azimuth": "5"}],
            ),
            _tab_block(
                "ages", ["site", "age", "age_unit"], [{"site": "A", "age": "1", "age_unit": "Ma"}]
            ),
        ]
    )
    docs = summarize(magic_node, parse_text(text), {"id": 1})
    by_name = {
        (d["type"], d["rows"][0].get(d["type"].removesuffix("s"))): d["summary"]["_has"]
        for d in docs[1:]
    }
    assert by_name[("sites", "A")] == {
        "sites": ["int_abs", "location", "site"],
        "samples": ["azimuth", "sample", "site"],
        "_any": ["azimuth", "int_abs", "location", "sample", "site"],
    }
    assert by_name[("sites", "B")] == {
        "sites": ["dir_dec", "location", "site"],
        "_any": ["dir_dec", "location", "site"],
    }
    # A location takes its sites' and their samples' (location_type is blank).
    location = by_name[("locations", "L")]
    assert location["locations"] == ["location"]
    assert location["sites"] == ["dir_dec", "int_abs", "location", "site"]
    assert location["samples"] == ["azimuth", "sample", "site"]
    contribution = docs[0]["summary"]["_has"]
    assert contribution["ages"] == ["age", "age_unit", "site"]
    assert contribution["sites"] == ["dir_dec", "int_abs", "location", "site"]
    assert "specimens" not in contribution and "row_id" not in contribution["_any"]
    assert set(contribution["_any"]) == {c for t, cs in contribution.items() for c in cs}


def test_columns_with_data_are_keywords():
    from fiesta.search.index import INDEX_BODY

    templates = [next(iter(t.values())) for t in INDEX_BODY["mappings"]["dynamic_templates"]]
    at = templates.index({"path_match": "summary._has.*", "mapping": {"type": "keyword"}})
    # Ahead of the string template (text + .raw).
    assert at < next(i for i, t in enumerate(templates) if t.get("match_mapping_type") == "string")


def test_exists_tables_follow_the_data_model_and_hierarchy(magic_node):
    """The with/without data filter's tabs: on the contribution every table
    but its own, on a level its own and the levels below, `_any` first when
    there are several; columns in data-model position order without the
    download-only ones."""
    from fiesta.nodeconfig import SearchFilter

    assert magic_node.exists_tables("contribution") == [
        "_any",
        *("locations", "sites", "samples", "specimens", "measurements"),
        *("criteria", "ages", "images"),
    ]
    assert magic_node.exists_tables("locations") == [
        "_any",
        *("locations", "sites", "samples", "specimens", "measurements"),
    ]
    assert magic_node.exists_tables("measurements") == ["measurements"]
    assert magic_node.exists_tables("poles") == []
    sites = magic_node.exists_columns("sites")
    model = magic_node.load_data_model("3.0")["tables"]["sites"]["columns"]
    assert sites[0] == "site" and "row_id" not in sites and "contribution_id" not in sites
    assert [model[c]["position"] for c in sites] == sorted(model[c]["position"] for c in sites)
    every = magic_node.exists_columns("_any", "contribution")
    assert set(sites) | set(magic_node.exists_columns("ages")) <= set(every)
    assert set(magic_node.exists_columns("_any", "specimens")) == set(
        magic_node.exists_columns("specimens")
    ) | set(magic_node.exists_columns("measurements"))
    assert magic_node.public_config()["exists_tables"]["sites"][:2] == ["_any", "sites"]
    assert any(f.type == "exists" for f in magic_node.search.filters)
    with pytest.raises(ValueError, match="no field"):
        SearchFilter(type="exists", field="sites")


def test_with_and_without_data_clauses():
    """Ticked columns of one table and sense are OR'd, separate filters AND;
    without = has the table but lacks one of the columns."""
    from fiesta.search.queries import build_search_body, has_clauses

    assert has_clauses(None) == []
    clauses = has_clauses(
        [
            {"table": "sites", "column": "int_abs", "without": False},
            {"table": "sites", "column": "vadm", "without": False},
            {"table": "samples", "column": "azimuth", "without": True},
            {"table": "samples", "column": "dip", "without": True},
        ]
    )
    assert clauses == [
        {"terms": {"summary._has.sites": ["int_abs", "vadm"]}},
        {
            "bool": {
                "filter": [{"exists": {"field": "summary._has.samples"}}],
                "must_not": [
                    {
                        "bool": {
                            "filter": [
                                {"term": {"summary._has.samples": "azimuth"}},
                                {"term": {"summary._has.samples": "dip"}},
                            ]
                        }
                    }
                ],
            }
        },
    ]
    body = build_search_body(
        table="sites", query=None, has=[{"table": "_any", "column": "lat", "without": False}]
    )
    assert {"terms": {"summary._has._any": ["lat"]}} in body["query"]["bool"]["filter"]


def test_search_extent_bounds_and_busiest_cell(magic_node, monkeypatch):
    """GET /search/{table}/extent: one size-0 request over the positioned
    docs, a geo_bounds (antimeridian-aware) and the busiest geotile's
    centroid, read as [west, south, east, north] and [lon, lat]."""
    import asyncio

    from fiesta.apps.routers import search as router

    bodies = []
    replies = [
        {
            "hits": {"total": {"value": 4}},
            "aggregations": {
                "bounds": {
                    "bounds": {
                        "top_left": {"lat": -10.0, "lon": 170.0},
                        "bottom_right": {"lat": -20.0, "lon": -170.0},
                    }
                },
                "busiest": {
                    "buckets": [{"key": "4/15/9", "at": {"location": {"lat": -15, "lon": 179}}}]
                },
            },
        },
        {
            "hits": {"total": {"value": 0}},
            "aggregations": {"bounds": {}, "busiest": {"buckets": []}},
        },
    ]

    class Client:
        async def search(self, index, body):
            bodies.append(body)
            return replies[len(bodies) - 1]

    async def unconstrained(*args):
        return None

    monkeypatch.setattr(router, "_constrain", unconstrained)
    monkeypatch.setattr(router, "get_opensearch", lambda: Client())
    run = lambda table: asyncio.run(  # noqa: E731
        router.search_extent(None, magic_node, None, table, range_=None, filter_=None)
    )
    out = run("sites")
    assert (out.total, out.bounds, out.center) == (4, [170.0, -20.0, -170.0, -10.0], [179, -15])
    body = bodies[0]
    assert body["size"] == 0 and "sort" not in body
    assert {"exists": {"field": router.GEO_FIELD}} in body["query"]["bool"]["filter"]
    assert body["aggs"]["bounds"]["geo_bounds"]["wrap_longitude"] is True
    assert body["aggs"]["busiest"]["geotile_grid"]["size"] == 1
    empty = run("sites")
    assert (empty.total, empty.bounds, empty.center) == (0, None, None)
    with pytest.raises(router.HTTPException):
        run("ages")


def test_search_has_counts_one_table(magic_node, monkeypatch):
    """GET /search/{table}/has: one request, the table's docs and a terms
    aggregation of its columns (every listed column, zero included); `has`
    entries are checked against the level's tables and columns."""
    import asyncio

    from fiesta.apps.routers import search as router

    bodies = []

    class Client:
        async def search(self, index, body):
            bodies.append(body)
            return {
                "hits": {"total": {"value": 10}},
                "aggregations": {
                    "with_table": {"doc_count": 7},
                    "columns": {"buckets": [{"key": "int_abs", "doc_count": 3}]},
                },
            }

    async def unconstrained(*args):
        return None

    monkeypatch.setattr(router, "_constrain", unconstrained)
    monkeypatch.setattr(router, "get_opensearch", lambda: Client())
    run = lambda table, of, has=None: asyncio.run(  # noqa: E731
        router.search_has(
            None,
            magic_node,
            table,
            of=of,
            query=None,
            range_=None,
            bbox=None,
            filter_=None,
            has=has,
            contribution=None,
            private_key=None,
        )
    )
    out = run("contribution", "sites", has=["!samples:azimuth"])
    assert (out.total, out.with_table, out.columns["int_abs"]) == (10, 7, 3)
    assert list(out.columns) == magic_node.exists_columns("sites")
    assert out.columns["vadm"] == 0
    aggs = bodies[-1]["aggs"]
    assert aggs["with_table"] == {"filter": {"exists": {"field": "summary._has.sites"}}}
    assert aggs["columns"]["terms"]["field"] == "summary._has.sites"
    assert any("must_not" in str(f) for f in bodies[-1]["query"]["bool"]["filter"])
    # A table the level's docs do not record, a column not in it, a bad shape.
    for of, has in (("ages", None), ("sites", ["ages:age"]), ("sites", ["sites:nope"])):
        with pytest.raises(router.HTTPException):
            run("samples", of, has)
    with pytest.raises(router.HTTPException):
        run("contribution", "sites", ["sites"])
    assert router._parse_has(magic_node, "locations", ["!_any:lat", "sites:vadm"]) == [
        {"table": "_any", "column": "lat", "without": True},
        {"table": "sites", "column": "vadm", "without": False},
    ]


def test_search_filter_counts(magic_node, monkeypatch):
    """GET /search/{table}/filters: one request, a `filters` aggregation with
    a clause per sidebar filter asked for (zero included); unknown keys 422."""
    import asyncio

    from fiesta.apps.routers import search as router

    bodies = []

    class Client:
        async def search(self, index, body):
            bodies.append(body)
            return {
                "hits": {"total": {"value": 10}},
                "aggregations": {"filters": {"buckets": {"geo": {"doc_count": 4}}}},
            }

    async def unconstrained(*args):
        return None

    monkeypatch.setattr(router, "_constrain", unconstrained)
    monkeypatch.setattr(router, "get_opensearch", lambda: Client())
    facet = magic_node.search.facets[0]
    run = lambda count: asyncio.run(  # noqa: E731
        router.search_filter_counts(
            None,
            magic_node,
            None,
            "sites",
            count=count,
            query=None,
            range_=None,
            bbox=None,
            filter_=None,
            has=None,
            contribution=None,
            private_key=None,
        )
    )
    keys = ["geo", "numeric", "exists", f"facet:{facet}", "range:summary._num.lat"]
    out = run(keys)
    assert out.total == 10
    assert out.counts == {"geo": 4, **dict.fromkeys(keys[1:], 0)}
    clauses = bodies[-1]["aggs"]["filters"]["filters"]["filters"]
    assert clauses["geo"] == router.POSITIONED
    assert clauses[f"facet:{facet}"]["bool"]["should"] == [
        {"exists": {"field": f"summary._all.{facet}.raw"}}
    ]
    assert {"exists": {"field": "summary._has.sites"}} in clauses["exists"]["bool"]["should"]

    # `text:*` / `numeric:*`: a key per text / number column of the level; a
    # text column (not a sidebar facet) is a facet of its own.
    text = magic_node.text_columns("sites")
    assert "site" in text and "method_codes" in text and "lat" not in text
    assert "contribution_id" not in text
    # A record's `_all` inherits the geography of the levels above it (a
    # site's location's), so those text columns are its facets too, after
    # its own.
    assert {"location_type", "plate_blocks", "tectonic_settings"} <= set(text)
    measurements = magic_node.text_columns("measurements")
    assert measurements[0] != "location_type" and "location_type" in measurements
    out = run(["text:*", "numeric:*"])
    # Positions are the Geospatial filter's, not number filters of their own.
    assert set(out.counts) == {f"facet:{c}" for c in text} | {
        f"range:summary._num.{c}"
        for c in magic_node.number_columns("sites")
        if c not in ("lat", "lon")
    }
    assert "range:summary._num.lat" not in out.counts
    assert router._facet_names(magic_node, "sites", False, ["site"]) == ["site"]
    for bad in ("facet:nope", "range:summary.sites.lat", "geo:x", "nope"):
        with pytest.raises(router.HTTPException):
            run([bad])


def test_set_table_values():
    values = {"lab_names": "Lab A:Lab B", "description": "two\tlines\nhere"}
    text = set_table_values(MAGIC_TEXT, "contribution", values)
    parsed = parse_text(text)
    row = parsed.tables["contribution"][0]
    assert row["lab_names"] == "Lab A:Lab B"
    assert row["description"] == "two lines here"
    # Every other table, and the contribution's other cells, are untouched.
    before = parse_text(MAGIC_TEXT)
    kept = {k: v for k, v in before.tables["contribution"][0].items() if k not in values}
    assert {k: v for k, v in row.items() if k not in values} == kept
    assert {t: r for t, r in parsed.tables.items() if t != "contribution"} == {
        t: r for t, r in before.tables.items() if t != "contribution"
    }
    # A column already in the header is overwritten in place; "" empties it.
    assert text.split("\n")[1].split("\t").count("lab_names") == 1
    again = parse_text(set_table_values(text, "contribution", {"lab_names": ""}))
    assert "lab_names" not in again.tables["contribution"][0]
    # A file without the table gains its block; a block without rows, a row.
    bare = "tab delimited\tsites\nsite\nS1\n"
    added = parse_text(set_table_values(bare, "contribution", {"description": "x"}))
    assert added.tables["contribution"] == [{"description": "x"}]
    assert added.tables["sites"] == [{"site": "S1"}]
    empty = "tab delimited\tcontribution\nid\n>>>>>>>>>>\ntab delimited\tsites\nsite\nS1\n"
    filled = parse_text(set_table_values(empty, "contribution", {"description": "x"}))
    assert filled.tables["contribution"] == [{"description": "x"}]
    assert filled.tables["sites"] == [{"site": "S1"}]


def test_workspace_fields_are_node_configuration(magic_node):
    workspace = magic_node.public_config()["workspace"]
    fields = {f["column"]: f for f in workspace["fields"]}
    assert list(fields) == ["lab_names", "funding", "supplemental_links", "description"]
    assert {k: fields["lab_names"][k] for k in ("label", "kind", "vocabulary", "required")} == {
        "label": "Labs",
        "kind": "list",
        "vocabulary": "lab_names",
        "required": True,
    }
    assert fields["funding"]["kind"] == fields["supplemental_links"]["kind"] == "links"
    assert fields["description"]["kind"] == "text"
    assert workspace["require_reference"] is True
    assert "lab_names" in magic_node.load_controlled_vocabularies()
    bad = magic_node.model_dump() | {"workspace": {"fields": [{"column": "no_such_column"}]}}
    with pytest.raises(ValueError, match="no_such_column"):
        type(magic_node).model_validate(bad)


def test_quick_launch_is_node_configuration(magic_node, karar_node):
    public = magic_node.public_config()
    assert public["map_level"] == "Sites"
    assert public["quick_launch"] is None  # Map, then every plugin view
    views = {lvl["name"]: lvl["default_view"] for lvl in public["search_levels"]}
    assert views["Measurements"] == "Data" and views["Sites"] is None
    # Without `map_level`, the first record level with a map.
    assert karar_node.search.map_level is None and karar_node.map_level == "Samples"

    def node_with(views: dict | None = None, **search):
        levels = [
            {**lvl.model_dump(), "default_view": (views or {}).get(lvl.name, lvl.default_view)}
            for lvl in magic_node.search.levels
        ]
        return magic_node.model_validate(
            {
                **magic_node.model_dump(),
                "search": {**magic_node.search.model_dump(), "levels": levels, **search},
            }
        )

    # "Rows" (the Data sub-tab's old name) still loads, as Data.
    sites = node_with({"Sites": "Rows"}).search.levels[2]
    assert (sites.name, sites.default_view) == ("Sites", "Data")
    launch = ["Poles", "Map"]
    assert node_with(quick_launch=launch).search.quick_launch == launch
    with pytest.raises(ValueError, match="not a search level"):
        node_with(map_level="Cruises")
    with pytest.raises(ValueError, match="'Measurements' has no map"):
        node_with(map_level="Measurements")
    with pytest.raises(ValueError, match="repeats"):
        node_with(quick_launch=["Map", "Map"])
    with pytest.raises(ValueError, match="no Data sub-tab"):
        node_with({"Contributions": "Data"})
    with pytest.raises(ValueError, match="default_view Map, but it has no map"):
        node_with({"Measurements": "Map"})
    with pytest.raises(ValueError, match="default_view"):
        node_with({"Sites": "Plots"})


def test_karar_config_loads(karar_node):
    assert karar_node.hierarchy[-1] == "measurements"
    assert karar_node.search.index == "karar"


def _tab_block(table, columns, rows):
    lines = [f"tab delimited\t{table}", "\t".join(columns)]
    lines += ["\t".join(str(row.get(c, "")) for c in columns) for row in rows]
    return "\n".join(lines)


# An ERDA contribution: digital objects with discovery metadata plus the files
# that make them up. Modelled on the legacy records ERDA/1 and ERDA/155.
ERDA_TEXT = "\n>>>>>>>>>>\n".join(
    [
        _tab_block(
            "contribution",
            ["id", "version", "data_model_version", "reference"],
            [
                {
                    "id": 155,
                    "version": 1,
                    "data_model_version": "1.0",
                    "reference": "10.1029/2003GC000626",
                }
            ],
        ),
        _tab_block(
            "objects",
            [
                "object",
                "title",
                "data_types",
                "expert_level",
                "keywords",
                "computer_program",
                "project",
                "project_group",
                "continents_oceans",
                "countries",
                "locations",
                "lat",
                "lon",
                "age_high",
                "age_low",
                "age_unit",
                "timescale_epoch",
                "license",
            ],
            [
                {
                    "object": "df2000-hydrocast",
                    "title": "DeepFreeze 2000 hydrocast data for Vailulu'u volcano",
                    "data_types": "graphs:spreadsheet",
                    "expert_level": "State-of-the-art Science",
                    "keywords": "Seamount:Hotspot:CTD",
                    "computer_program": "Microsoft Excel",
                    "project": "Vailulu'u: the Active Samoan Hotspot Volcano",
                    "project_group": "Other Projects",
                    "continents_oceans": "Pacific Ocean",
                    "countries": "American Samoa",
                    "locations": "Vailulu'u Volcano:Samoan Islands",
                    "lat": -14.2122,
                    "lon": -169.0573,
                    "age_high": 1,
                    "age_low": 0,
                    "age_unit": "Ma",
                    "timescale_epoch": "Holocene",
                    "license": "CC BY 4.0",
                },
                {
                    "object": "garnet-peridotite-xenoliths",
                    "title": "Composition database of garnet peridotite xenoliths",
                    "data_types": "spreadsheet:data",
                    "expert_level": "College and Introduction to Science",
                    "keywords": "xenolith:peridotite:garnet:REE",
                    "computer_program": "Microsoft Excel",
                    "license": "CC BY 4.0",
                },
            ],
        ),
        _tab_block(
            "files",
            ["file", "object", "format", "media_type", "size_bytes"],
            [
                {
                    "file": "df2000.cmb.zip",
                    "object": "df2000-hydrocast",
                    "format": "zip",
                    "media_type": "application/zip",
                    "size_bytes": 2306867,
                },
                {
                    "file": "garnet.peridotite.xenoliths.xls",
                    "object": "garnet-peridotite-xenoliths",
                    "format": "xls",
                    "media_type": "application/vnd.ms-excel",
                    "size_bytes": 503808,
                },
            ],
        ),
    ]
)


def test_erda_config_loads(erda_node):
    assert erda_node.hierarchy == ["contribution", "objects", "files"]
    assert erda_node.search.index == "erda"
    assert erda_node.doi.prefix == "10.7288/V4/ERDA"


def test_erda_validate_accepts_good_contribution(erda_node):
    report = validate_contribution(erda_node, parse_text(ERDA_TEXT))
    assert report.errors == []


def test_erda_validate_controlled_vocabularies(erda_node):
    bad = ERDA_TEXT.replace("graphs:spreadsheet", "graphs:not-a-data-type")
    bad = bad.replace("State-of-the-art Science", "Postdoctoral")
    report = validate_contribution(erda_node, parse_text(bad))
    messages = " | ".join(e.message for e in report.errors)
    assert "not-a-data-type" in messages
    assert "Postdoctoral" in messages


def test_erda_summarize_docs(erda_node):
    meta = {"id": 155, "version": 1, "_is_activated": True, "_is_latest": True}
    docs = summarize(erda_node, parse_text(ERDA_TEXT), meta)
    by_type = {}
    for doc in docs:
        by_type.setdefault(doc["type"], []).append(doc)
    assert len(by_type["objects"]) == 2
    assert len(by_type["files"]) == 2

    contribution = by_type["contribution"][0]
    assert contribution["summary"]["objects"]["_n_results"] == 2
    # List columns split on ":" so they facet and free-text search per value.
    assert "spreadsheet" in contribution["summary"]["_all"]["data_types"]
    assert "graphs" in contribution["summary"]["_all"]["data_types"]
    # ERDA longitudes are -180/180, unlike MagIC's 0-360.
    assert contribution["summary"]["_all"]["_geo_point"] == [{"lat": -14.2122, "lon": -169.0573}]


def test_erda_facets_are_summarized_columns(erda_node):
    """Every configured facet must be a real column, or its bucket is always empty."""
    model = erda_node.load_data_model(erda_node.data_model.latest)
    columns = {c for table in model["tables"].values() for c in table["columns"]}
    assert set(erda_node.search.facets) - CONTRIBUTION_FACETS <= columns


# An OSU-MGR contribution: one cruise's holdings, spanning both hierarchy
# branches (a gravity core cut into sections, and a dredged rock) plus files.
OSU_MGR_TEXT = "\n>>>>>>>>>>\n".join(
    [
        _tab_block(
            "contribution",
            ["id", "version", "data_model_version"],
            [{"id": 42, "version": 1, "data_model_version": "1.0"}],
        ),
        _tab_block(
            "cruises",
            [
                "cruise",
                "osu_id",
                "cruise_name",
                "collection",
                "rv_name",
                "pi",
                "pi_institution",
                "accession_date",
                "moratorium",
                "methods",
                "materials",
            ],
            [
                {
                    "cruise": "SR2113",
                    "osu_id": "OSU-SR2113",
                    "cruise_name": "2021 Cascadia Margin Coring",
                    "collection": "MGG Holdings",
                    "rv_name": "R/V Sally Ride",
                    "pi": "@hstaudigel",
                    "pi_institution": "Oregon State University",
                    "accession_date": "2022-03-14",
                    "moratorium": "f",
                    "methods": "Gravity Core:Dredge",
                    "materials": "Sediment:Rock",
                }
            ],
        ),
        _tab_block(
            "cores",
            [
                "core",
                "cruise",
                "osu_id",
                "core_number",
                "core_type",
                "method",
                "material",
                "length",
                "lat",
                "lon",
                "water_depth",
                "start_date",
            ],
            [
                {
                    "core": "SR2113-17GC",
                    "cruise": "SR2113",
                    "osu_id": "OSU-SR2113-17GC",
                    "core_number": 17,
                    "core_type": "GC",
                    "method": "Gravity Core",
                    "material": "Sediment",
                    "length": 412,
                    "lat": 44.6368,
                    "lon": -124.9012,
                    "water_depth": 2840,
                    "start_date": "2021-08-14",
                }
            ],
        ),
        _tab_block(
            "sections",
            ["section", "core", "osu_id", "section_number", "depth_top", "depth_bottom", "length"],
            [
                {
                    "section": "SR2113-17GC-1",
                    "core": "SR2113-17GC",
                    "osu_id": "OSU-SR2113-17GC-1",
                    "section_number": 1,
                    "depth_top": 0,
                    "depth_bottom": 150,
                    "length": 150,
                },
                {
                    "section": "SR2113-17GC-2",
                    "core": "SR2113-17GC",
                    "osu_id": "OSU-SR2113-17GC-2",
                    "section_number": 2,
                    "depth_top": 150,
                    "depth_bottom": 300,
                    "length": 150,
                },
            ],
        ),
        _tab_block(
            "section_halves",
            ["section_half", "section", "osu_id", "half_type", "igsn", "sesar_resource_type"],
            [
                {
                    "section_half": "SR2113-17GC-1A",
                    "section": "SR2113-17GC-1",
                    "osu_id": "OSU-SR2113-17GC-1A",
                    "half_type": "Archive",
                    "igsn": "OSU-SR2113-17GC-1A",
                    "sesar_resource_type": "Core Half Round",
                }
            ],
        ),
        _tab_block(
            "dives",
            [
                "dive",
                "cruise",
                "osu_id",
                "dive_number",
                "method",
                "material",
                "lat",
                "lon",
                "water_depth",
            ],
            [
                {
                    "dive": "SR2113-D1",
                    "cruise": "SR2113",
                    "osu_id": "OSU-SR2113-D1",
                    "dive_number": 1,
                    "method": "Dredge",
                    "material": "Rock",
                    "lat": 44.9,
                    "lon": -130.2,
                    "water_depth": 2200,
                }
            ],
        ),
        _tab_block(
            "dive_samples",
            ["dive_sample", "dive", "osu_id", "igsn", "material", "texture", "weight"],
            [
                {
                    "dive_sample": "SR2113-D1-1",
                    "dive": "SR2113-D1",
                    "osu_id": "OSU-SR2113-D1-1",
                    "igsn": "OSU-SR2113-D1-1",
                    "material": "Rock",
                    "texture": "Basalt",
                    "weight": 3.4,
                }
            ],
        ),
        _tab_block(
            "files",
            ["file", "file_type", "osu_id", "level", "media_type", "size_bytes"],
            [
                {
                    "file": "Collection/Holdings/SR2113/mstdata/OSU-SR2113-17GC-1A-mstdata.csv",
                    "file_type": "mst-data",
                    "osu_id": "OSU-SR2113-17GC-1A",
                    "level": "section_halves",
                    "media_type": "text/csv",
                    "size_bytes": 918273,
                },
                {
                    "file": "Collection/Holdings/SR2113/cruisereport/OSU-SR2113-cruisereport.pdf",
                    "file_type": "cruise-report",
                    "osu_id": "OSU-SR2113",
                    "level": "cruises",
                    "media_type": "application/pdf",
                    "size_bytes": 4021994,
                },
            ],
        ),
    ]
)


def test_osu_mgr_config_loads(osu_mgr_node):
    assert osu_mgr_node.hierarchy[:3] == ["contribution", "cruises", "cores"]
    assert osu_mgr_node.hierarchy[-1] == "files"
    # The index must not collide with the repository pipeline's own `osu-mgr` alias.
    assert osu_mgr_node.search.index == "osumgr"


def test_osu_mgr_validate_accepts_good_contribution(osu_mgr_node):
    report = validate_contribution(osu_mgr_node, parse_text(OSU_MGR_TEXT))
    assert report.errors == []


def test_osu_mgr_validate_controlled_vocabularies(osu_mgr_node):
    bad = OSU_MGR_TEXT.replace("mst-data", "mst-datum")
    bad = bad.replace("Gravity Core:Dredge", "Gravity Core:Trebuchet")
    report = validate_contribution(osu_mgr_node, parse_text(bad))
    messages = " | ".join(e.message for e in report.errors)
    assert "mst-datum" in messages
    assert "Trebuchet" in messages


def test_osu_mgr_summarize_both_branches(osu_mgr_node):
    meta = {"id": 42, "version": 1, "_is_activated": True, "_is_latest": True}
    docs = summarize(osu_mgr_node, parse_text(OSU_MGR_TEXT), meta)
    by_type = {}
    for doc in docs:
        by_type.setdefault(doc["type"], []).append(doc)
    assert len(by_type["sections"]) == 2
    assert len(by_type["dive_samples"]) == 1
    assert len(by_type["files"]) == 2

    contribution = by_type["contribution"][0]
    all_values = contribution["summary"]["_all"]
    # Both branches roll up into the same contribution document.
    assert "Gravity Core" in all_values["method"]
    assert "Dredge" in all_values["method"]
    assert "mst-data" in all_values["file_type"]
    # Every row's position is on it, the core's among them; longitudes stay -180/180.
    assert {"lat": 44.6368, "lon": -124.9012} in all_values["_geo_point"]


def test_osu_mgr_facets_are_summarized_columns(osu_mgr_node):
    model = osu_mgr_node.load_data_model(osu_mgr_node.data_model.latest)
    columns = {c for table in model["tables"].values() for c in table["columns"]}
    assert set(osu_mgr_node.search.facets) - CONTRIBUTION_FACETS <= columns


def test_osu_mgr_extra_types_are_hierarchy_tables(osu_mgr_node):
    """Levels searchable without a tab still need documents to search."""
    assert set(osu_mgr_node.search.extra_types) <= set(osu_mgr_node.hierarchy)


# An SC contribution: two Gilberts Ridge seamounts from the legacy catalog, one
# with its contour morphology, a map of one of them, a regional map covering
# both, an ERDA file and a reference.
SC_TEXT = "\n>>>>>>>>>>\n".join(
    [
        _tab_block(
            "contribution",
            ["id", "version", "data_model_version"],
            [{"id": 7, "version": 1, "data_model_version": "1.0"}],
        ),
        _tab_block(
            "seamounts",
            ["seamount", "seamount_name", "seamount_type", "size_class", "shape_class"]
            + ["lat", "lon", "region", "plate", "tectonic_setting", "volcanic_activity"]
            + ["height", "sc_id"],
            [
                {
                    "seamount": "SMNT-025N-1729E",
                    "seamount_name": "Musina Seamount",
                    "seamount_type": "Seamount",
                    "size_class": "Very Small",
                    "shape_class": "B2",
                    "lat": 2.5015,
                    "lon": 172.89917,
                    "region": "Gilberts Ridge",
                    "plate": "Pacific Plate",
                    "tectonic_setting": "Hotspot Trail",
                    "volcanic_activity": "Extinct",
                    "height": 1550,
                    "sc_id": 5,
                },
                {
                    "seamount": "SMNT-026S-1768E",
                    "seamount_name": "Arorae Guyot",
                    "seamount_type": "Guyot",
                    "size_class": "Small",
                    "shape_class": "A2",
                    "lat": -2.63217,
                    "lon": 176.795,
                    "region": "Gilberts Ridge",
                    "plate": "Pacific Plate",
                    "tectonic_setting": "Hotspot Trail",
                    "volcanic_activity": "Extinct",
                    "height": 4065,
                    "sc_id": 58,
                },
            ],
        ),
        _tab_block(
            "contours",
            ["seamount", "depth", "irregularity"],
            [
                {"seamount": "SMNT-025N-1729E", "depth": 2665, "irregularity": 1.373},
                {"seamount": "SMNT-025N-1729E", "depth": 2820, "irregularity": 1.27},
            ],
        ),
        _tab_block(
            "maps",
            ["map", "seamount", "seamounts", "scale", "data_type", "products"]
            + ["file_name", "sc_file_id"],
            [
                {
                    "map": "Musina Seamount -- Multibeam bathymetry",
                    "seamount": "SMNT-025N-1729E",
                    "seamounts": "SMNT-025N-1729E",
                    "scale": "Seamount",
                    "data_type": "Multibeam bathymetry",
                    "products": "Map:Grid",
                    "file_name": "SMNT-025N-1729E.std.180m.mb.map.jpg",
                    "sc_file_id": 193,
                },
                {
                    "map": "Gilberts Ridge -- Predicted satellite bathymetry",
                    "seamounts": "SMNT-025N-1729E:SMNT-026S-1768E",
                    "scale": "Regional",
                    "data_type": "Predicted satellite bathymetry",
                    "products": "Grid",
                    "sc_file_id": 180,
                },
            ],
        ),
        _tab_block(
            "files",
            ["file", "seamounts", "erda_id", "url"],
            [
                {
                    "file": "40Ar/39Ar ages for the Gilberts Ridge: sample AVON2-5-5",
                    "seamounts": "SMNT-025N-1729E",
                    "erda_id": 446,
                    "url": "https://earthref.org/ERDA/446/",
                }
            ],
        ),
        _tab_block(
            "references",
            ["reference", "seamounts", "citation", "url"],
            [
                {
                    "reference": "2702",
                    "seamounts": "SMNT-025N-1729E:SMNT-026S-1768E",
                    "citation": "Keating, B.H. (1991). Insular geology of the Line Islands.",
                    "url": "https://earthref.org/ERR/2702/",
                }
            ],
        ),
    ]
)


def test_sc_config_loads(sc_node):
    assert sc_node.node.key == "SC"
    assert sc_node.hierarchy[:2] == ["contribution", "seamounts"]
    assert {"seamounts", "contours", "maps"} <= sc_node.geo_tables
    model = sc_node.load_data_model(sc_node.data_model.latest)
    columns = {c for table in model["tables"].values() for c in table["columns"]}
    assert set(sc_node.search.facets) - CONTRIBUTION_FACETS <= columns
    assert set(sc_node.search.extra_types) <= set(sc_node.hierarchy)


def test_sc_validate(sc_node):
    assert validate_contribution(sc_node, parse_text(SC_TEXT)).errors == []
    bad = SC_TEXT.replace("Hotspot Trail", "Hotspot Trial").replace("Map:Grid", "Map:Poster")
    messages = " | ".join(e.message for e in validate_contribution(sc_node, parse_text(bad)).errors)
    assert "Hotspot Trial" in messages
    assert "Poster" in messages


def test_sc_summarize_positions_maps_by_seamount(sc_node):
    meta = {"id": 7, "version": 1, "_is_activated": True, "_is_latest": True}
    docs = summarize(sc_node, parse_text(SC_TEXT), meta)
    by_type = {}
    for doc in docs:
        by_type.setdefault(doc["type"], []).append(doc)
    assert len(by_type["seamounts"]) == 2
    assert len(by_type["contours"]) == 2
    maps = {d["summary"]["maps"]["map"]: d["summary"]["_all"] for d in by_type["maps"]}
    # A map of one seamount sits on it; a regional map lists its seamounts but
    # has no one position to take.
    point = maps["Musina Seamount -- Multibeam bathymetry"]["_geo_point"]
    assert point == {"lat": 2.5015, "lon": pytest.approx(172.89917)}
    regional = maps["Gilberts Ridge -- Predicted satellite bathymetry"]
    assert "_geo_point" not in regional
    assert set(regional["seamounts"]) == {"SMNT-025N-1729E", "SMNT-026S-1768E"}
    assert "Pacific Plate" in by_type["contribution"][0]["summary"]["_all"]["plate"]


def test_search_never_returns_private_keys():
    """Search docs index the private key (a `private_key:` token matches it)
    but no search response returns it: only its owner or an admin sees it."""
    from fiesta.search.queries import build_search_body

    for query in (None, 'private_key:"00000000-0000-0000-0000-000000000000"', "basalt"):
        body = build_search_body(table="contribution", query=query)
        assert body["_source"] == {"excludes": ["summary.contribution._private_key"]}


def test_search_tokens_wildcards_and_radius():
    """A token value with `*` is a case-insensitive wildcard on the column's
    keyword (never on a contribution-block term), OR'd with its exact values;
    `radius:"lat,lon,km"` is a great-circle distance from a centre."""
    from fiesta.search.queries import build_search_body

    def clauses(query):
        body = build_search_body(table="sites", query=query)
        # Past the type / latest / activated terms every search has.
        return [f for f in body["query"]["bool"]["filter"] if "term" not in f]

    assert clauses('site_name:"Rome"') == [{"terms": {"summary._all.site_name.raw": ["Rome"]}}]
    pattern = {"value": "*rom*", "case_insensitive": True}
    wild = {"wildcard": {"summary._all.site_name.raw": pattern}}
    assert clauses('site_name:"*rom*"') == [wild]
    assert clauses('site_name:"Rome||*rom*"') == [
        {
            "bool": {
                "should": [{"terms": {"summary._all.site_name.raw": ["Rome"]}}, wild],
                "minimum_should_match": 1,
            }
        }
    ]
    # A private key is matched exactly, `*` or not.
    key = clauses('private_key:"*"')
    assert key == [{"terms": {"summary.contribution._private_key.raw": ["*"]}}]
    near = {
        "geo_distance": {
            "distance": "500.0km",
            "summary._all._geo_point": {"lat": 45.0, "lon": -10.0},
        }
    }
    # Longitudes 0..360 wrap to -180..180.
    assert clauses('radius:"45,350,500"') == [near]
    assert clauses('radius:"45,-10,500"') == [near]
    assert clauses('radius:"0,0,99999"')[0]["geo_distance"]["distance"].startswith("20015.08")
    # A malformed circle matches nothing rather than everything.
    for bad in ("45,10", "x,10,5", "95,10,5", "45,10,-1"):
        assert clauses(f'radius:"{bad}"') == [{"match_none": {}}], bad


def test_contribution_filters_on_every_node():
    """Every node filters by Contribution ID, Contribution DOI and Contributor (facets on the
    contribution block, not `_all`) and Contributed On (a date range whose
    bounds are whole epoch milliseconds); a facet never lists private keys."""
    import pytest
    from pydantic import ValidationError

    from fiesta.nodeconfig import SearchFilter
    from fiesta.search.queries import build_search_body, facet_path

    for node in load_deployment().nodes.values():
        filters = node.search.filters
        assert {"id", "doi", "contributor"} <= set(node.search.facets), node.node.slug
        assert any(
            f.type == "range" and f.date and f.field == "summary.contribution.timestamp"
            for f in filters
        ), node.node.slug
    assert facet_path("id") == "summary.contribution.id"
    assert facet_path("contributor") == "summary.contribution._contributor.raw"
    assert facet_path("author") == "summary.contribution._reference.authors._name.raw"
    assert facet_path("site") == "summary._all.site.raw"
    body = build_search_body(
        table="sites",
        query=None,
        facets=["contributor"],
        ranges=[{"field": "summary.contribution.timestamp", "gte": 1.7e12, "lte": None}],
    )
    assert body["aggs"]["contributor"]["terms"]["field"] == facet_path("contributor")
    assert {"range": {"summary.contribution.timestamp": {"gte": 1700000000000}}} in body["query"][
        "bool"
    ]["filter"]
    with pytest.raises(ValidationError):
        SearchFilter(type="facet", field="private_key")
    with pytest.raises(ValidationError):
        SearchFilter(type="facet", field="id", date=True)


def test_every_node_has_an_author_facet():
    """Every node's sidebar has an Author filter on the reference's authors,
    on the same views as its Contributor filter."""
    for node in load_deployment().nodes.values():
        by_field = {f.field: f for f in node.search.filters if f.type == "facet"}
        assert "author" in by_field, node.node.slug
        author, contributor = by_field["author"], by_field["contributor"]
        assert (author.levels, author.views) == (contributor.levels, contributor.views)


def test_pinned_filters_validation(magic_node):
    from pydantic import ValidationError

    from fiesta.nodeconfig import PinnedFilters

    rule = PinnedFilters(
        levels=[" Locations "], views=["Rows", "Poles"], filters=[" Age", "Geospatial"]
    )
    assert (rule.levels, rule.views, rule.filters) == (
        ["Locations"],
        ["Data", "Poles"],
        ["Age", "Geospatial"],
    )
    assert PinnedFilters(filters=["Age"]).levels == PinnedFilters(filters=["Age"]).views == []
    for bad in (
        {"filters": []},
        {"filters": ["Age", "  "]},
        {"filters": ["Age", "age"]},
        {"filters": ["Age"], "views": ["Data", "Rows"]},
        {"filters": ["Age"], "levels": ["Sites", ""]},
    ):
        with pytest.raises(ValidationError):
            PinnedFilters.model_validate(bad)

    def node_with(pinned):
        search = {**magic_node.search.model_dump(), "pinned_filters": pinned}
        return magic_node.model_validate({**magic_node.model_dump(), "search": search})

    pinned = [{"levels": ["Locations"], "views": ["Poles"], "filters": ["Age", "Pole A95"]}]
    public = node_with(pinned).public_config()
    assert public["pinned_filters"] == [
        {"levels": ["Locations"], "views": ["Poles"], "filters": ["Age", "Pole A95"]}
    ]
    with pytest.raises(ValueError, match="not search levels"):
        node_with([{"levels": ["Cruises"], "filters": ["Age"]}])

    # Specialty filters (the sidebar's collapsed group at its foot): the same rules.
    def node_with_specialty(rules):
        search = {**magic_node.search.model_dump(), "specialty_filters": rules}
        return magic_node.model_validate({**magic_node.model_dump(), "search": search})

    specialty = [{"levels": [], "views": ["Rows"], "filters": ["With Data", "Contribution ID"]}]
    assert node_with_specialty(specialty).public_config()["specialty_filters"] == [
        {"levels": [], "views": ["Data"], "filters": ["With Data", "Contribution ID"]}
    ]
    with pytest.raises(ValueError, match="search.specialty_filters names levels"):
        node_with_specialty([{"levels": ["Cruises"], "filters": ["Age"]}])
    with pytest.raises(ValueError, match="repeats"):
        node_with_specialty([{"filters": ["With Data", "with data"]}])


def test_search_filter_views_read_legacy_rows_as_data():
    """The Data result view was called Rows until 2026-11-16: a filter's
    legacy `Rows` view (a YAML, or a node revision published before the
    rename) is read as `Data`, once, and no node in git still says Rows."""
    from fiesta.nodeconfig import SearchFilter, normalize_view

    assert normalize_view("Rows") == "Data"
    assert normalize_view("Poles") == "Poles"
    legacy = SearchFilter(type="numeric", views=["Summaries", "Rows", "Map"])
    assert legacy.views == ["Summaries", "Data", "Map"]
    both = SearchFilter.model_validate({"type": "text", "views": ["Rows", "Data"]})
    assert both.views == ["Data"]
    assert SearchFilter(type="text").views == []
    for node in load_deployment().nodes.values():
        for f in node.search.filters:
            assert "Rows" not in f.views, (node.node.slug, f.key)


def test_search_body_sort_options():
    from fiesta.search.queries import DEFAULT_SORT, SORT_OPTIONS, build_search_body

    # Default: newest first without free text, relevance with it.
    body = build_search_body(table="contribution", query=None)
    assert body["sort"] == SORT_OPTIONS[DEFAULT_SORT]
    # Totals are exact, not capped at OpenSearch's default 10,000.
    assert body["track_total_hits"] is True
    body = build_search_body(table="contribution", query="basalt")
    assert body["sort"] == SORT_OPTIONS["relevance"]
    # Free text is scoped, not expanded to every field (OpenSearch's 1,024 cap).
    text_clause = body["query"]["bool"]["must"][0]["simple_query_string"]
    assert text_clause["fields"] == ["summary.contribution.*", "summary._all.*"]
    # A token-only query has no free text, so it still sorts newest first.
    body = build_search_body(table="contribution", query='id:"1"')
    assert body["sort"] == SORT_OPTIONS["recent"]
    # Explicit option wins; every option is a valid, non-empty sort list.
    assert build_search_body(table="sites", query="basalt", sort="id_desc")["sort"] == [
        {"summary.contribution.id": {"order": "desc", "unmapped_type": "long"}}
    ]
    for name, clauses in SORT_OPTIONS.items():
        assert clauses, name
        for clause in clauses:
            if clause != "_score":
                (spec,) = clause.values()
                assert "unmapped_type" in spec, name


def test_summary_grid_columns(magic_node, osu_mgr_node):
    from fiesta.nodeconfig import GridColumn, SearchLevel
    from fiesta.search.grid import filter_clause, level_columns, sort_clauses
    from fiesta.search.queries import build_search_body

    # No `columns`: the default tiles; download and links only on contributions.
    contributions, sites = magic_node.search.levels[0], magic_node.search.levels[2]
    sites = sites.model_copy(update={"columns": None})
    columns = level_columns(magic_node, contributions)
    assert [c.key for c in columns[:3]] == ["record", "download", "links"]
    # The record column: citation, title and contributed, filtered on all three.
    assert columns[0].label == "Contribution"
    assert columns[0].sort.fields == ["summary.contribution._reference.citation.raw"]
    assert columns[0].filter_fields == [
        "summary.contribution._reference.citation",
        "summary.contribution._reference.title",
        "summary.contribution._contributor",
    ]
    by_key = {c.key: c for c in level_columns(magic_node, sites)}
    assert "download" not in by_key and by_key["record"].label == "Site"
    # Counts fits the longest label it can show: every level's on a
    # contribution ("Measurements"), only its own on a record ("Sites").
    assert {c.key: c for c in columns}["counts"].width == 160
    assert by_key["counts"].width == 104
    # On a site it sorts by the site's name; its breadcrumb filters on the
    # site's ancestors' names too.
    assert by_key["record"].sort.fields == ["summary.sites.site.raw"]
    assert by_key["record"].filter_fields == [
        "summary.contribution._reference.citation",
        "summary._all.location",
        "summary._all.site",
        "summary.contribution._contributor",
    ]
    assert by_key["map"].sort is None and not by_key["map"].filter_fields
    # Header menus: listed tiles take the sidebar's facet lists instead of a
    # text box, the map tile the area, the rest a text box.
    assert by_key["map"].geospatial and not by_key["plot"].geospatial
    # The Geography tile lists the node's `search.geography` columns.
    assert by_key["geo"].facets == magic_node.search.geography.columns
    assert by_key["geo"].filter_fields == [] and by_key["citations"].facets == ["citations"]
    # The active plugins' default tiles go between Geography and Citations
    # (sample-tiles' own defaults are tested with the plugin).
    keys = list(by_key)
    assert keys[keys.index("geo") + 1 : keys.index("citations")] == [
        "geology",
        "age",
        "intensity",
        "method_codes",
    ]
    # Summary values are strings, so a numeric column sorts by script.
    inclination = SearchLevel(name="Sites", table="sites", columns=[GridColumn(column="dir_inc")])
    (script, tie) = sort_clauses(level_columns(magic_node, inclination)[0], "desc")
    assert script["_script"]["type"] == "number" and script["_script"]["order"] == "desc"
    assert tie == {"summary.contribution.timestamp": {"order": "desc", "unmapped_type": "date"}}

    # Configured columns: data columns take the data model's label and type.
    cores = next(lvl for lvl in osu_mgr_node.search.levels if lvl.table == "cores")
    public = {c["key"]: c for c in osu_mgr_node.public_level(cores)["columns"]}
    assert public["core"]["cell"] == "title" and public["length"]["label"] == "Length (cm)"
    assert public["citation"]["sortable"] and public["citation"]["filterable"]
    # A text column lists its values; a number, or `facets: []`, a text box.
    assert public["method"]["facets"] == ["method"] and not public["method"]["filterable"]
    assert public["length"]["facets"] == [] and public["length"]["filterable"]
    assert public["start_date"]["facets"] == [] and public["start_date"]["filterable"]
    method = {c.key: c for c in level_columns(osu_mgr_node, cores)}["method"]
    assert sort_clauses(method, "asc")[0] == {
        "summary.cores.method.raw": {"order": "asc", "unmapped_type": "keyword", "missing": "_last"}
    }

    # Switched off, or replaced, per column.
    level = SearchLevel(
        name="Sites",
        table="sites",
        columns=[
            GridColumn(cell="contributed", sortable=False, filterable=False),
            GridColumn(column="site", sort_field="summary.sites.site.raw", numeric=True, facets=[]),
            GridColumn(cell="geo", facets=["country"], filter_fields=["summary._all.x"]),
        ],
    )
    contributed, site, geo = level_columns(magic_node, level)
    assert contributed.sort is None and contributed.filter_fields == [] and not contributed.facets
    assert site.facets == [] and site.filter_fields == ["summary.sites.site"]
    assert geo.facets == ["country"] and geo.filter_fields == ["summary._all.x"]
    assert site.sort.type == "number" and site.sort.fields == ["summary.sites.site.raw"]

    # A filter matches every typed word as a prefix, special characters escaped.
    clause = filter_clause(site, "ab (c")
    assert clause["simple_query_string"]["query"] == "ab* \\(c*"
    assert filter_clause(site, "  ") is None
    body = build_search_body(
        table="sites", query=None, sort=[{"x": "asc"}], column_filters=[clause]
    )
    assert body["sort"] == [{"x": "asc"}] and clause in body["query"]["bool"]["filter"]

    # Config errors: a data column needs its column, tiles take none, keys are
    # unique, and a column the table does not have fails the node.
    with pytest.raises(ValueError, match="needs a column"):
        GridColumn(cell="field")
    with pytest.raises(ValueError, match="takes no column"):
        GridColumn(cell="age", column="age")
    with pytest.raises(ValueError, match="facets are column names"):
        GridColumn(cell="geology", facets=["summary._all.lithologies"])
    with pytest.raises(ValueError, match="repeats grid columns"):
        SearchLevel(name="X", table="sites", columns=[GridColumn(cell="age")] * 2)
    levels = [*osu_mgr_node.search.levels]
    levels[2] = cores.model_copy(update={"columns": [GridColumn(column="nope")]})
    with pytest.raises(ValueError, match=r"names columns \['nope'\]"):
        osu_mgr_node.model_validate(
            {
                **osu_mgr_node.model_dump(),
                "search": {**osu_mgr_node.search.model_dump(), "levels": levels},
            }
        )


def test_summary_grid_fields_and_show(magic_node):
    from fiesta.nodeconfig import GridColumn, SearchLevel
    from fiesta.search.grid import level_columns, sort_clauses

    # A fields tile: its lines take the data-model label and display unit, or
    # their own; its header is the lines' shared group; it sorts on the first
    # line and filters on all; its key joins the columns.
    level = SearchLevel(
        name="Measurements",
        table="measurements",
        columns=[
            GridColumn(cell="fields", columns=["dir_dec", "dir_inc"]),
            GridColumn(
                cell="fields",
                label="Treatment",
                columns=[{"column": "treat_ac_field", "label": "AC", "unit": "mT", "scale": 1e-3}],
            ),
            GridColumn(column="experiment", show="value"),
            GridColumn(column="magn_moment"),
        ],
    )
    direction, treatment, experiment, moment = level_columns(magic_node, level)
    assert direction.key == "dir_dec-dir_inc" and direction.label == "Direction"
    assert direction.lines == [
        {"column": "dir_dec", "label": "Declination", "number": True, "unit": "°"},
        {"column": "dir_inc", "label": "Inclination", "number": True, "unit": "°"},
    ]
    assert direction.sort.fields == ["summary.measurements.dir_dec.raw"]
    assert direction.sort.type == "number"
    assert direction.filter_fields == [
        "summary.measurements.dir_dec",
        "summary.measurements.dir_inc",
    ]
    assert treatment.lines == [
        {"column": "treat_ac_field", "label": "AC", "number": True, "unit": "mT", "scale": 1e-3}
    ]
    # A text field lists its values; a field without `show` keeps the value as
    # typed (no unit, no number formatting), as before.
    assert experiment.facets == ["experiment"] and experiment.public()["show"] == "value"
    assert moment.lines == [{"column": "magn_moment", "label": "Magnetic Moment", "number": False}]

    # On Contributions, `values` reads every table's values and `range` the
    # numbers (in a unit conversion's base unit), sorted by script, unfiltered.
    level = SearchLevel(
        name="Contributions",
        table="contribution",
        columns=[
            GridColumn(column="lithologies", show="values"),
            GridColumn(cell="fields", show="range", columns=["age", "magn_moment"]),
        ],
    )
    lithologies, ranges = level_columns(magic_node, level)
    assert lithologies.sort.fields == ["summary._all.lithologies.raw"]
    assert lithologies.facets == ["lithologies"]
    assert ranges.lines[0]["unit"] == "years BP" and ranges.lines[1]["unit"] == "Am²"
    assert ranges.sort.fields == ["summary._num.age"] and not ranges.filter_fields
    (script, _) = sort_clauses(ranges, "asc")
    assert script["_script"]["script"]["params"]["fields"] == ["summary._num.age"]

    # Config errors.
    with pytest.raises(ValueError, match="needs columns"):
        GridColumn(cell="fields")
    with pytest.raises(ValueError, match="repeats columns"):
        GridColumn(cell="fields", columns=["a", "a"])
    with pytest.raises(ValueError, match="takes no columns"):
        GridColumn(column="a", columns=["b"])
    with pytest.raises(ValueError, match="takes no show"):
        GridColumn(cell="geo", show="values")

    def node_with(table: str, column: GridColumn):
        levels = [
            lvl.model_copy(update={"columns": [column]}) if lvl.table == table else lvl
            for lvl in magic_node.search.levels
        ]
        return magic_node.model_validate(
            {
                **magic_node.model_dump(),
                "search": {**magic_node.search.model_dump(), "levels": levels},
            }
        )

    # A range needs numbers; a record's values its own table's columns or its
    # geography; only a contribution's span every table.
    with pytest.raises(ValueError, match=r"range of columns \['experiment'\]"):
        node_with("measurements", GridColumn(column="experiment", show="range"))
    with pytest.raises(ValueError, match=r"names columns \['age'\]"):
        node_with("measurements", GridColumn(column="age", show="values"))
    node_with("measurements", GridColumn(column="country", show="values"))
    node_with("contribution", GridColumn(column="treat_temp", show="range"))


def test_magic_home_config(magic_node):
    home = magic_node.features.home
    assert len(home.resources) == 9
    for card in home.resources:
        assert (card.to is None) != (card.href is None)
    assert home.news and all(item.html for item in home.news)
    # Referenced local images exist under configurations/magic/assets and resolve safely.
    for item in home.news:
        if item.image and not item.image.startswith("http"):
            assert magic_node.asset_path(item.image) is not None, item.image
    assert magic_node.asset_path("../magic.yaml") is None
    assert "home" in magic_node.public_config()["features"]


# ---- deployment: one API process, every node ---------------------------------


def test_deployment_lists_every_node_and_resolves_key_or_slug():
    deployment = load_deployment(CONFIG_DIR / "fiesta.yaml")
    assert [n.node.slug for n in deployment.node_list] == [
        "magic",
        "kdd",
        "cdr",
        "karar",
        "erda",
        "osu-mgr",
        "sc",
        "geomagia",
        "rd",
    ]
    assert deployment.node_for("MagIC") is deployment.node_for("magic")
    assert deployment.node_for("OSU-MGR").node.slug == "osu-mgr"
    with pytest.raises(KeyError):
        deployment.node_for("nope")


def test_deployment_narrowed_by_fiesta_node():
    narrowed = load_deployment(CONFIG_DIR / "fiesta.yaml", only=["magic", " KArAr", ""])
    assert sorted(narrowed.nodes) == ["karar", "magic"]
    everything = load_deployment(CONFIG_DIR / "fiesta.yaml", only=[""])
    assert len(everything.nodes) == 9
    with pytest.raises(ValueError, match="nope"):
        load_deployment(CONFIG_DIR / "fiesta.yaml", only=["nope"])


def test_api_mounts_every_node_router_once_under_v2(monkeypatch):
    from fiesta.nodeconfig import get_deployment
    from fiesta.settings import get_settings

    monkeypatch.setenv("FIESTA_CONFIG_FILE", str(CONFIG_DIR / "fiesta.yaml"))
    monkeypatch.delenv("FIESTA_NODE", raising=False)
    get_settings.cache_clear()
    get_deployment.cache_clear()
    try:
        from fiesta.apps.api import create_app

        paths = create_app().openapi()["paths"]
    finally:
        get_settings.cache_clear()
        get_deployment.cache_clear()
    assert "/v2/health-check" in paths and "/v2/auth/login" in paths
    for route in (
        "/v2/{repository}/config",
        "/v2/{repository}/search/{table}",
        "/v2/{repository}/private/contributions",
        "/v2/{repository}/workspaces",
        "/v2/{repository}/contributions/{contribution_id}/download",
        "/v2/basemap/plates",
        "/v2/basemap/provinces",
        "/v2/{repository}/plugins/depth-plot/contributions/{contribution_id}/measurements",
        "/v2/admin/users",
        "/v2/admin/nodes/{slug}/publish",
    ):
        assert route in paths, route
    assert not [p for p in paths if p.startswith("/api")]


# ---- node configuration revisions (fiesta.services.node_config) -------------


def test_node_tree_round_trips_and_validates():
    from fiesta.services import node_config as svc

    files = svc.read_tree(CONFIG_DIR, "karar")
    assert "karar.yaml" in files and "karar/data_models/1.0.json" in files
    manifest = {p: svc.sha256(c) for p, c in files.items()}
    assert svc.tree_hash(manifest) == svc.tree_hash(dict(reversed(manifest.items())))
    node = svc.validate_files("karar", files, key="KArAr")
    assert node.node.key == "KArAr"

    with pytest.raises(svc.ConfigError) as err:
        svc.validate_files("karar", files, key="KARAR")
    assert "node.key" in err.value.errors[0]
    broken = {**files, "karar/data_models/1.0.json": b"{not json"}
    with pytest.raises(svc.ConfigError, match="1.0.json"):
        svc.validate_files("karar", broken)
    missing_table = files["karar.yaml"].replace(b"  - measurements\n", b"  - nope\n", 1)
    with pytest.raises(svc.ConfigError, match="nope"):
        svc.validate_files("karar", {**files, "karar.yaml": missing_table})


def test_unit_conversion_with_a_default_unit_needs_no_unit_column():
    """SC's ages are always Ma: its conversion names a unit column the data
    model lacks and gives `default_unit`. Without the default it is an error."""
    from fiesta.services import node_config as svc

    files = svc.read_tree(CONFIG_DIR, "sc")
    assert b"      default_unit: Ma\n" in files["sc.yaml"]
    svc.validate_files("sc", files)
    no_default = files["sc.yaml"].replace(b"      default_unit: Ma\n", b"", 1)
    with pytest.raises(svc.ConfigError, match="'age_unit' is not a column"):
        svc.validate_files("sc", {**files, "sc.yaml": no_default})


def test_node_paths_stay_inside_the_node():
    from fiesta.services import node_config as svc

    assert svc.check_path("cdr", "cdr/data_models/1.0.json") == "cdr/data_models/1.0.json"
    assert svc.check_path("cdr", "cdr.yaml") == "cdr.yaml"
    for bad in ("magic.yaml", "cdr/../magic.yaml", "/etc/passwd", "cdr/", "cdr", "fiesta.yaml"):
        with pytest.raises(svc.ConfigError):
            svc.check_path("cdr", bad)
    with pytest.raises(svc.ConfigError):
        svc.check_identity("admin", "Admin")
    svc.check_identity("new-node", "NewNode")


def test_logo_svg_sanitizer_keeps_shapes_only():
    import xml.etree.ElementTree as ET

    from fiesta.svg import MAX_BYTES, SvgError, sanitize_svg

    ns = "{http://www.w3.org/2000/svg}"
    hostile = b"""<?xml version="1.0"?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
     viewBox="0 0 24 24" width="240" onload="alert(1)" style="fill:url(#x)" stroke="currentColor">
  <!-- a comment -->
  <script>alert(1)</script>
  <style>path { fill: red }</style>
  <foreignObject><div xmlns="http://www.w3.org/1999/xhtml">x</div></foreignObject>
  <image href="https://example.org/x.png"/>
  <use xlink:href="https://example.org/x.svg#a"/>
  <text>hello</text>
  <g transform="rotate(10)" onclick="alert(1)">
    <path d="M1 1L23 23" stroke-width="2" fill="url(https://example.org/p)"/>
    <circle cx="12" cy="12" r="4" fill="currentColor" stroke="javascript:alert(1)"/>
    <a href="javascript:alert(1)"><rect x="1" y="1" width="2" height="2"/></a>
  </g>
  <polygon points="1,1 2,2 3,1"/>
</svg>"""
    root = ET.fromstring(sanitize_svg(hostile))
    assert root.tag == f"{ns}svg"
    assert root.attrib == {"viewBox": "0 0 24 24", "stroke": "currentColor"}
    tags = [el.tag.removeprefix(ns) for el in root.iter()]
    assert tags == ["svg", "g", "path", "circle", "polygon"]
    path = root.find(f"{ns}g/{ns}path")
    assert path.attrib == {"d": "M1 1L23 23", "stroke-width": "2"}
    assert root.find(f"{ns}g/{ns}circle").get("stroke") is None
    assert root.find(f"{ns}g").attrib == {"transform": "rotate(10)"}

    # The approved node logos pass through with their drawing intact.
    for slug in ("magic", "cdr", "geomagia", "sc", "rd", "karar"):
        source = (CONFIG_DIR / slug / "assets" / "logo.svg").read_bytes()
        clean = ET.fromstring(sanitize_svg(source))
        assert clean.get("viewBox") == ET.fromstring(source).get("viewBox")
        assert len(clean.findall(f"{ns}path")) == len(ET.fromstring(source).findall(f"{ns}path"))

    # KArAr's sample holder is one filled path whose wells are even-odd holes.
    holder = ET.fromstring(sanitize_svg((CONFIG_DIR / "karar/assets/logo.svg").read_bytes()))
    (wells,) = holder.findall(f"{ns}path")
    assert wells.get("fill-rule") == "evenodd"
    assert (wells.get("fill"), wells.get("stroke")) == ("currentColor", "none")

    # width/height stand in for a missing viewBox, then go.
    sized = ET.fromstring(sanitize_svg(b'<svg width="32px" height="16"><rect/></svg>'))
    assert sized.attrib == {"viewBox": "0 0 32 16"}

    for bad, reason in (
        (b"\x89PNG\r\n\x1a\n", "text SVG"),
        (b"<svg><path d='M0 0'", "well-formed"),
        (b"<html><path/></html>", "root element"),
        (b'<!DOCTYPE svg [<!ENTITY a "aaa">]><svg viewBox="0 0 1 1"><path/></svg>', "DOCTYPE"),
        (b'<svg viewBox="0 0 1 1"><script/></svg>', "no shapes"),
        (b"<svg><path/></svg>", "viewBox"),
        (b'<svg viewBox="0 0 1 1">' + b"<path/>" * (MAX_BYTES // 7) + b"</svg>", "limit"),
    ):
        with pytest.raises(SvgError, match=reason):
            sanitize_svg(bad)


def test_node_logo_is_served_and_validated(magic_node):
    from fiesta.services import node_config as svc

    config = magic_node.public_config()
    assert config["logo_style"] == "tile" and config["logo_label"] is None
    assert config["logo_svg"].startswith('<svg xmlns="http://www.w3.org/2000/svg"')
    assert "<!--" not in config["logo_svg"]

    files = svc.read_tree(CONFIG_DIR, "karar")
    svc.validate_files("karar", files)
    with pytest.raises(svc.ConfigError, match="node.logo"):
        svc.validate_files("karar", {**files, "karar/assets/logo.svg": b"<svg><script/></svg>"})
    gone = {p: c for p, c in files.items() if p != "karar/assets/logo.svg"}
    with pytest.raises(svc.ConfigError, match="logo.svg is missing"):
        svc.validate_files("karar", gone)
    labelled = files["karar.yaml"].replace(b"  logo_style: tile", b"  logo_style: wide", 1)
    with pytest.raises(svc.ConfigError, match="logo_style"):
        svc.validate_files("karar", {**files, "karar.yaml": labelled})


def test_settings_patch_keeps_yaml_comments():
    import yaml

    from fiesta.services import node_config as svc

    original = (CONFIG_DIR / "karar.yaml").read_bytes()
    patched = svc.patch_yaml(
        original,
        [
            {"path": ["node", "title"], "value": "KArAr, renamed"},
            {"path": ["features", "pages"], "value": ["about"]},
            {"path": ["doi"], "value": None},
        ],
    )
    text = patched.decode()
    assert '"#3030bb" # Semantic UI "blue" in the legacy app' in text
    assert "# Legacy Meteor sources" in text
    loaded = yaml.safe_load(patched)
    assert loaded["node"]["title"] == "KArAr, renamed"
    assert loaded["features"]["pages"] == ["about"] and "doi" not in loaded
    assert svc.protected_changes(original, patched) == []
    moved = svc.patch_yaml(original, [{"path": ["search", "index"], "value": "other"}])
    assert svc.protected_changes(original, moved) == ["search.index"]
    hidden = svc.patch_yaml(original, [{"path": ["publish", "web"], "value": False}])
    assert svc.protected_changes(original, hidden) == ["publish"]

    # A list item by position: a one-line level gaining its grid columns is
    # written out in block style, each column on one line; null removes them.
    columns = [{"cell": "citation"}, {"column": "site", "label": "Site", "width": 150}]
    gridded = svc.patch_yaml(
        original, [{"path": ["search", "levels", 1, "columns"], "value": columns}]
    )
    text = gridded.decode().replace("{ ", "{").replace(" }", "}")
    assert "      columns:\n        - {cell: citation}\n" in text
    assert "- {column: site, label: Site, width: 150}" in text
    level = yaml.safe_load(gridded)["search"]["levels"][1]
    assert (
        level["columns"] == columns
        and level["name"] == yaml.safe_load(original)["search"]["levels"][1]["name"]
    )
    reset = svc.patch_yaml(gridded, [{"path": ["search", "levels", 1, "columns"], "value": None}])
    assert "columns" not in yaml.safe_load(reset)["search"]["levels"][1]
    with pytest.raises(svc.ConfigError, match="no item 99"):
        svc.patch_yaml(original, [{"path": ["search", "levels", 99, "columns"], "value": []}])


def test_publish_flags_gate_production_only(monkeypatch, magic_node, osu_mgr_node):
    from fastapi import HTTPException
    from starlette.requests import Request

    from fiesta.apps.deps import request_node
    from fiesta.nodeconfig import PublishConfig
    from fiesta.settings import get_settings

    assert magic_node.publish == PublishConfig()
    assert osu_mgr_node.publish == PublishConfig(api=True, web=False)
    with pytest.raises(ValueError, match="publish.web needs publish.api"):
        PublishConfig(api=False, web=True)

    def serves(environment, node):
        monkeypatch.setenv("FIESTA_ENVIRONMENT", environment)
        get_settings.cache_clear()
        try:
            return node.serves_api, node.serves_web, node.public_config()["web_published"]
        finally:
            get_settings.cache_clear()

    assert serves("production", osu_mgr_node) == (True, False, False)
    assert serves("development", osu_mgr_node) == (True, True, True)
    assert serves("production", magic_node) == (True, True, True)

    # An unpublished API is an unknown repository outside a local stack.
    closed = osu_mgr_node.model_copy(update={"publish": PublishConfig(api=False, web=False)})
    monkeypatch.setattr("fiesta.apps.deps.get_deployment", lambda: _OneNode(closed))
    request = Request({"type": "http", "path_params": {"repository": "osu-mgr"}})
    monkeypatch.setenv("FIESTA_ENVIRONMENT", "production")
    get_settings.cache_clear()
    try:
        with pytest.raises(HTTPException) as err:
            request_node(request)
        assert err.value.status_code == 404
        monkeypatch.setenv("FIESTA_ENVIRONMENT", "development")
        get_settings.cache_clear()
        assert request_node(request) is closed
    finally:
        get_settings.cache_clear()


class _OneNode:
    def __init__(self, node):
        self.node = node

    def node_for(self, _repository):
        return self.node


def test_new_node_from_a_template_is_valid():
    from fiesta.services import node_config as svc

    files = svc.read_tree(CONFIG_DIR, "magic")
    template = svc.validate_files("magic", files)
    new = svc.template_files(template, files, "paleo", "Paleo", "Paleo Data")
    node = svc.validate_files("paleo", new, key="Paleo")
    assert node.search.index == "paleo" and node.legacy is None
    assert node.data_model.versions == template.data_model.versions
    assert all(p == "paleo.yaml" or p.startswith("paleo/") for p in new)
    assert not [p for p in new if "/seeds/" in p or "/assets/" in p]


def test_pages_and_filters_are_node_configuration(magic_node):
    from fiesta.nodeconfig import SearchConfig
    from fiesta.services import node_config as svc

    # magic.yaml: pages in menu order, HTML files beside them, poles filters
    # scoped to the Locations level's Poles view.
    assert [p.slug for p in magic_node.pages][:2] == ["about", "technology"]
    assert magic_node.page("help").menu == "right"
    assert "Mission Statement" in magic_node.load_page_html("about")
    with pytest.raises(KeyError):
        magic_node.load_page_html("nope")
    public = magic_node.public_config()
    assert "pages" not in public["features"] and public["pages"][0]["slug"] == "about"
    assert public["facets"][0] == "method_codes"
    alpha95 = next(f for f in magic_node.search.filters if f.views == ["Poles"])
    assert (alpha95.type, alpha95.levels) == ("range", ["Locations"])
    assert alpha95.field == "summary._num.pole_alpha95"
    # The Poles view lists the Locations level's own filters too.
    shared = [f.type for f in magic_node.search.filters if "Poles" in f.views and "Map" in f.views]
    assert shared == ["range", "range", "numeric", "text", "exists"]

    # The pre-2026-09 `facets:` list still loads, as facet filters.
    legacy = SearchConfig(index="x", levels=[], facets=["lithologies", "method_codes"])
    assert [f.type for f in legacy.filters] == ["facet", "facet"]
    assert legacy.facets == ["lithologies", "method_codes"]
    with pytest.raises(ValueError, match="summary"):
        SearchConfig(index="x", levels=[], filters=[{"type": "range", "field": "age"}])

    # validate_files: a page needs its HTML, a facet its column, a filter its level.
    files = svc.read_tree(CONFIG_DIR, "magic")
    yaml_text = files["magic.yaml"].decode()
    with_page = yaml_text.replace("pages:\n", "pages:\n  - { slug: news, title: News }\n", 1)
    with pytest.raises(svc.ConfigError, match="magic/pages/news.html is missing"):
        svc.validate_files("magic", {**files, "magic.yaml": with_page.encode()})
    ok = svc.validate_files(
        "magic", {**files, "magic.yaml": with_page.encode(), "magic/pages/news.html": b"<p>hi</p>"}
    )
    assert ok.page("news") is not None
    bad_facet = yaml_text.replace("field: method_codes", "field: no_such_column", 1)
    with pytest.raises(svc.ConfigError, match="no_such_column"):
        svc.validate_files("magic", {**files, "magic.yaml": bad_facet.encode()})
    bad_level = yaml_text.replace("levels: [Locations], views: [Poles] }", "levels: [Moons] }", 1)
    with pytest.raises(svc.ConfigError, match="Moons"):
        svc.validate_files("magic", {**files, "magic.yaml": bad_level.encode()})
    reserved = with_page.replace("slug: news", "slug: admin")
    with pytest.raises(svc.ConfigError, match="admin"):
        svc.validate_files("magic", {**files, "magic.yaml": reserved.encode()})


def test_published_tree_is_written_back_to_config(tmp_path, monkeypatch):
    import shutil

    from fiesta.services import node_config as svc
    from fiesta.services.node_publish import add_to_deployment_yaml, blob_sha, write_files
    from fiesta.settings import get_settings

    deployment_yaml = (CONFIG_DIR / "fiesta.yaml").read_text()
    assert add_to_deployment_yaml(deployment_yaml, "magic.yaml") is None
    added = add_to_deployment_yaml(deployment_yaml, "paleo.yaml")
    assert "    - rd.yaml\n    - paleo.yaml" in added and added.startswith("# FIESTA")
    assert blob_sha(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"

    shutil.copy(CONFIG_DIR / "fiesta.yaml", tmp_path / "fiesta.yaml")
    shutil.copytree(CONFIG_DIR / "kdd", tmp_path / "kdd")
    shutil.copy(CONFIG_DIR / "kdd.yaml", tmp_path / "kdd.yaml")
    monkeypatch.setenv("FIESTA_CONFIG_FILE", str(tmp_path / "fiesta.yaml"))
    get_settings.cache_clear()
    try:
        files = svc.read_tree(tmp_path, "kdd")
        files["kdd/notes.md"] = b"new\n"
        dropped = next(p for p in files if p.startswith("kdd/seeds/"))
        del files[dropped]
        assert write_files(tmp_path, "kdd", files) == f"-{dropped}, kdd/notes.md"
        assert svc.read_tree(tmp_path, "kdd") == files
        assert write_files(tmp_path, "kdd", files) == "no changes"
    finally:
        get_settings.cache_clear()


def test_geo_tables_follow_the_data_model(magic_node, osu_mgr_node, karar_node):
    # Coordinates, or the key column of a table above with them (inherited).
    assert magic_node.geo_tables == set(magic_node.hierarchy)
    assert karar_node.geo_tables == set(karar_node.hierarchy)
    assert {"cruises", "cores", "sections", "dives"} <= osu_mgr_node.geo_tables
    assert "files" not in osu_mgr_node.geo_tables
    levels = {lvl["table"]: lvl["geo"] for lvl in magic_node.public_config()["search_levels"]}
    assert levels["sites"] and levels["specimens"]


def test_a_level_can_have_positions_but_no_map(magic_node):
    # Measurements only repeat their specimens' positions: still geo (the
    # area filter narrows them), but no Map tab and no map colors.
    levels = {lvl["table"]: lvl for lvl in magic_node.public_config()["search_levels"]}
    assert levels["measurements"]["geo"] and levels["measurements"]["map"] is False
    assert levels["specimens"]["map"] is True
    for color in magic_node.search.map_colors:
        assert "measurements" not in magic_node.map_color_tables(color)


def test_rows_without_coordinates_take_their_ancestors_position(magic_node):
    from fiesta.domain.parse import ParsedContribution

    parsed = ParsedContribution(
        tables={
            "locations": [
                {"location": "L", "lat_s": "10", "lat_n": "12", "lon_w": "359", "lon_e": "1"},
                {"location": "Box", "lat_s": "10", "lat_n": "12", "lon_w": "359", "lon_e": "1"},
                {"location": "Swapped", "lat_s": "0", "lat_n": "2"}
                | {"lon_w": "-110", "lon_e": "-120"},
                {"location": "Dot", "lat_s": "5", "lat_n": "5", "lon_w": "200", "lon_e": "-160"},
            ],
            "sites": [
                {"site": "S", "location": "L", "lat": "11", "lon": "0.5"},
                {"site": "T", "location": "L", "lat": "13", "lon": "2"},
            ],
            "samples": [
                {"sample": "A", "site": "S"},
                {"sample": "B", "site": "unknown"},
                {"sample": "C", "site": "T", "lat": "13.5", "lon": "2"},
            ],
            "specimens": [{"specimen": "a1", "sample": "A"}],
        }
    )
    docs = summarize(magic_node, parsed, {"id": 1})
    geo = {
        (d["type"], next(iter(d["summary"][d["type"]].values()))): d["summary"]["_all"].get(
            "_geo_point"
        )
        for d in docs
        if d["type"] != "contribution"
    }

    def ordered(points):
        return sorted(points, key=lambda p: (p["lat"], p["lon"]))

    # A location is where its sites and their samples are, not its box.
    assert ordered(geo[("locations", "L")]) == [
        {"lat": 11.0, "lon": 0.5},
        {"lat": 13.0, "lon": 2.0},
        {"lat": 13.5, "lon": 2.0},
    ]
    # A site, not an area, is only where it is.
    assert geo[("sites", "T")] == {"lat": 13.0, "lon": 2.0}
    # Without them, a box's middle: the narrower way round, across the
    # antimeridian or with its corners swapped; a box that is a point is one.
    assert geo[("locations", "Box")] == {"lat": 11.0, "lon": 0.0}
    assert geo[("locations", "Swapped")] == {"lat": 1.0, "lon": -115.0}
    assert geo[("locations", "Dot")] == {"lat": 5.0, "lon": -160.0}
    assert geo[("samples", "A")] == {"lat": 11.0, "lon": 0.5}
    assert geo[("specimens", "a1")] == {"lat": 11.0, "lon": 0.5}
    # An unknown parent inherits nothing.
    assert geo[("samples", "B")] is None
    contribution = next(d for d in docs if d["type"] == "contribution")
    # The contribution carries each distinct position once.
    assert ordered(contribution["summary"]["_all"]["_geo_point"]) == [
        {"lat": 1.0, "lon": -115.0},
        {"lat": 5.0, "lon": -160.0},
        {"lat": 11.0, "lon": 0.0},
        {"lat": 11.0, "lon": 0.5},
        {"lat": 13.0, "lon": 2.0},
        {"lat": 13.5, "lon": 2.0},
    ]


def test_map_points_from_a_search_doc():
    from fiesta.apps.routers.search import _map_points

    site = {
        "summary": {
            "contribution": {"id": 7},
            "sites": {"site": "S1"},
            "_all": {"_geo_point": {"lat": 10.5, "lon": -20}},
        }
    }
    assert _map_points(site, "sites") == [{"id": 7, "lat": 10.5, "lon": -20.0, "name": "S1"}]
    location = {
        "summary": {
            "contribution": {"id": 8},
            "locations": {
                "location": "L",
                "lat_s": "1",
                "lat_n": "2",
                "lon_w": "350",
                "lon_e": "10",
            },
            "_all": {"_geo_point": [{"lat": 1, "lon": -10}, {"lat": 2, "lon": 5}]},
        }
    }
    # An area is its points (its sites'), never its box.
    assert _map_points(location, "locations") == [
        {"id": 8, "lat": 1.0, "lon": -10.0, "name": "L"},
        {"id": 8, "lat": 2.0, "lon": 5.0, "name": "L"},
    ]
    assert _map_points({"summary": {"_all": {}}}, "sites") == []
    # A contribution's points; with an area, only those inside it (across 180°).
    contribution = {
        "summary": {
            "contribution": {"id": 9},
            "_all": {"_geo_point": [{"lat": 0, "lon": 179}, {"lat": 0, "lon": 10}]},
        }
    }
    assert len(_map_points(contribution, "contribution")) == 2
    inside = _map_points(contribution, "contribution", (170, -5, -170, 5))
    assert [p["lon"] for p in inside] == [179.0]
    # Points on another body carry it, and an area (on Earth) leaves them out.
    contribution["summary"]["_all"]["_body_point"] = [{"lat": 1, "lon": 23, "body": "moon"}]
    assert _map_points(contribution, "contribution")[-1] == {
        "id": 9,
        "lat": 1.0,
        "lon": 23.0,
        "body": "moon",
    }
    assert len(_map_points(contribution, "contribution", (170, -5, -170, 5))) == 1
    # Plates narrow the drawn points the same way (and leave out other bodies').
    on_plate = _map_points(contribution, "contribution", None, None, (), ("AF",))
    assert [(p["lon"], p.get("body")) for p in on_plate] == [(10.0, None)]
    # A "nan" position is no point (nor invalid JSON in the response).
    nan = {"summary": {"_all": {"_geo_point": {"lat": "nan", "lon": 1}}}}
    assert _map_points(nan, "sites") == []


def test_map_points_from_doc_values():
    from fiesta.apps.routers.search import _contribution_label, _hit_source, _map_points

    # As OpenSearch returns docvalue_fields: lists, `.raw` keywords, quantized
    # "lat, lon" strings.
    hit = {
        "fields": {
            "summary._all._geo_point": ["10.499999972060323, -20.000000016763806"],
            "summary.contribution.id": [7],
            "summary.sites.site.raw": ["S1"],
            "summary._all.location.raw": ["L1"],
            "summary.contribution._reference.citation.raw": ["Doe (2020)"],
            "summary.contribution._contributor.raw": ["Jo Doe"],
            "summary.contribution.timestamp": ["2026-05-07T23:46:54.343Z"],
        }
    }
    source = _hit_source(hit)
    assert _map_points(source, "sites", parents=("locations",)) == [
        {
            "id": 7,
            "name": "S1",
            "parents": [{"table": "locations", "name": "L1"}],
            "lat": 10.5,
            "lon": -20.0,
        }
    ]
    assert _contribution_label(source["summary"]["contribution"]) == {
        "citation": "Doe (2020)",
        "contributor": "Jo Doe",
        "timestamp": "2026-05-07T23:46:54.343Z",
    }
    # A hit with _source is passed through; one with no doc values is empty.
    assert _hit_source({"_source": {"a": 1}}) == {"a": 1}
    assert _map_points(_hit_source({}), "sites") == []


async def test_index_cache_follows_the_index(monkeypatch):
    from opensearchpy.exceptions import AuthorizationException

    from fiesta.search import cache as cache_mod
    from fiesta.search.cache import IndexCache

    class Indices:
        refreshes = 1
        refused = False

        async def stats(self, index, **_):
            if self.refused:
                raise AuthorizationException(403, "security_exception", {})
            totals = {"refresh": {"external_total": self.refreshes}}
            return {"indices": {f"{index}-build-1": {"primaries": totals}}}

    client = type("Client", (), {"indices": Indices()})()
    clock = [100.0]
    monkeypatch.setattr(cache_mod.time, "monotonic", lambda: clock[0])
    cache = IndexCache(max_bytes=10)
    token = await cache.token(client, "magic")
    cache.put(("k",), token, b"12345")
    assert cache.get(("k",), await cache.token(client, "magic")) == b"12345"
    # A refresh (any write a search can see) retires it, once TOKEN_TTL passes.
    client.indices.refreshes = 2
    assert cache.get(("k",), await cache.token(client, "magic")) == b"12345"
    clock[0] += cache_mod.TOKEN_TTL
    assert cache.get(("k",), await cache.token(client, "magic")) is None
    # Bounded by size: the least recently used goes first; too big is not kept.
    token = await cache.token(client, "magic")
    for key in "abc":
        cache.put((key,), token, b"1234")
    assert [cache.get((k,), token) for k in "abc"] == [None, b"1234", b"1234"]
    cache.put(("big",), token, b"x" * 11)
    assert cache.get(("big",), token) is None
    # Without index stats, entries expire after FALLBACK_TTL instead.
    client.indices.refused = True
    clock[0] += cache_mod.TOKEN_TTL
    assert await cache.token(client, "magic") is None
    cache.put(("k",), None, b"1")
    clock[0] += cache_mod.FALLBACK_TTL - 1
    assert cache.get(("k",), None) == b"1"
    clock[0] += 1
    assert cache.get(("k",), None) is None


async def test_map_scroll_skips_the_scroll_for_one_page(monkeypatch):
    from opensearchpy.exceptions import AuthorizationException

    from fiesta.apps.routers import search as search_mod

    calls = []

    class Client:
        async def search(self, index, body, scroll=None):
            calls.append("scroll" if scroll else "search")
            hits = [{"_source": {"n": 1}}, {"_source": {"n": 2}}]
            return {"_scroll_id": "s", "hits": {"total": {"value": 2}, "hits": hits}}

        async def clear_scroll(self, **_):
            calls.append("clear")
            raise AuthorizationException(403, "security_exception", {})

    monkeypatch.setattr(search_mod, "get_opensearch", lambda: Client())
    monkeypatch.setattr(search_mod, "_clear_scroll_refused", False)
    node = type("Node", (), {"search_index": "magic"})()
    seen = []
    # Counted to fit one page: a plain search, nothing to clear.
    assert await search_mod._scroll(node, {}, seen.append, lambda: False, 2) == 2
    assert calls == ["search"] and len(seen) == 2
    # Uncounted: a scroll; a refused clear is not tried again.
    calls.clear()
    await search_mod._scroll(node, {}, seen.append, lambda: False)
    await search_mod._scroll(node, {}, seen.append, lambda: False)
    assert calls == ["scroll", "clear", "scroll"]


def test_plates_data_and_filter():
    from fastapi import HTTPException

    from fiesta.plates import in_plates, parse_plates, plates_geojson, plates_shape
    from fiesta.search.queries import build_search_body

    features = plates_geojson()["features"]
    assert len(features) == 52
    for feature in features:
        geometry = feature["geometry"]
        polygons = (
            geometry["coordinates"]
            if geometry["type"] == "MultiPolygon"
            else [geometry["coordinates"]]
        )
        for ring in (ring for rings in polygons for ring in rings):
            assert ring[0] == ring[-1], feature["properties"]
            assert all(-180 <= lon <= 180 and -90 <= lat <= 90 for lon, lat in ring)
            # The maps draw every edge but those along ±180° or a pole, so a
            # ring closed over a pole must not leave a meridian to it.
            for (lon1, lat1), (lon2, lat2) in zip(ring, ring[1:], strict=False):
                seam = abs(lon1) == abs(lon2) == 180 or abs(lat1) == abs(lat2) == 90
                assert seam or max(abs(lon2 - lon1), abs(lat2 - lat1)) < 10, (
                    feature["properties"],
                    (lon1, lat1),
                    (lon2, lat2),
                )
    # Antarctica reaches the pole; the Pacific plate crosses the antimeridian.
    for lat, lon, code in (
        (19.6, -155.5, "PA"),  # Hawaii
        (-17.7, 178.1, "AU"),  # Fiji
        (-89.9, 30, "AN"),
        (89.9, 0, "NA"),
        (38.5, -98, "NA"),  # Kansas
        (48.8, 2.3, "EU"),  # Paris
        (-15, -55, "SA"),
        (0, 20, "AF"),
    ):
        codes = [f["properties"]["code"] for f in features]
        on = [c for c in codes if in_plates(lat, lon, (c,))]
        assert on == [code], (lat, lon, on)
    assert in_plates(19.6, 204.5, ("PA",))  # 0–360 longitudes too
    assert in_plates(0, 0, ())
    assert parse_plates(["pa,EU", "PA"]) == ("PA", "EU")
    with pytest.raises(HTTPException):
        parse_plates(["XX"])
    shape = plates_shape(("PA", "EU"))
    assert shape["type"] == "MultiPolygon" and len(shape["coordinates"]) >= 2
    body = build_search_body(table="sites", query=None, plates=("EU",))
    clause = next(f for f in body["query"]["bool"]["filter"] if "geo_shape" in f)
    assert clause["geo_shape"]["summary._all._geo_point"]["shape"] == plates_shape(("EU",))
    assert "geo_shape" not in str(build_search_body(table="sites", query=None))


def test_lasso_filter():
    """A lasso drawn on the Geospatial filter's map rides in `plate=` inline:
    split at the antimeridian, closed over a pole it circles, never crossing
    itself."""
    from fastapi import HTTPException

    from fiesta.plates import in_plates, parse_plates, plates_shape

    def lasso(*vertices):
        return "lasso:" + "~".join(f"{lon}_{lat}" for lon, lat in vertices)

    def rings(code):
        return [polygon[0] for polygon in plates_shape((code,))["coordinates"]]

    def valid(code):
        for ring in rings(code):
            assert ring[0] == ring[-1]
            assert all(-180 <= lon <= 180 and -90 <= lat <= 90 for lon, lat in ring)
            # Anticlockwise, as OpenSearch reads an outer ring.
            pairs = zip(ring, ring[1:], strict=False)
            assert sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in pairs) > 0

    hawaii = lasso((-157, 18), (-154, 18), (-154, 21), (-157, 21))
    valid(hawaii)
    assert in_plates(19.6, -155.5, (hawaii,)) and in_plates(19.6, 204.5, (hawaii,))
    assert not in_plates(0, 0, (hawaii,))
    # Clockwise, across the antimeridian: two polygons, one either side.
    fiji = lasso((170, -10), (170, 10), (-170, 10), (-170, -10))
    valid(fiji)
    assert len(rings(fiji)) == 2
    assert in_plates(-5, 178.1, (fiji,)) and in_plates(-5, -175, (fiji,))
    assert not in_plates(-5, 160, (fiji,)) and not in_plates(-5, -160, (fiji,))
    # A concave one across it twice on each side still pairs up its crossings.
    comb = lasso(
        (170, 0), (-170, 0), (-170, 2), (175, 2), (175, 8), (-170, 8), (-170, 10), (170, 10)
    )
    valid(comb)
    assert len(rings(comb)) == 3
    assert in_plates(1, 178, (comb,)) and in_plates(9, -172, (comb,)) and in_plates(5, 172, (comb,))
    assert not in_plates(5, 178, (comb,)) and not in_plates(5, -175, (comb,))
    # Circling the north pole from 100°E: closed over it, split at 180°.
    arctic = lasso(*[(100 + 45 * i, 70) for i in range(8)])
    valid(arctic)
    assert (
        in_plates(89, 0, (arctic,))
        and in_plates(75, 179, (arctic,))
        and in_plates(75, -1, (arctic,))
    )
    assert not in_plates(60, 0, (arctic,)) and not in_plates(-89, 0, (arctic,))
    antarctic = lasso(*[(-45 * i, -70) for i in range(8)])
    valid(antarctic)
    assert in_plates(-89, 30, (antarctic,)) and not in_plates(89, 30, (antarctic,))
    assert parse_plates([f"pa,{hawaii}", hawaii]) == ("PA", hawaii)
    for bad in (
        lasso((0, 0), (10, 10), (10, 0), (0, 10)),  # a bow tie
        lasso((0, 0), (10, 10)),
        lasso((0, 0), (10, 95), (10, 0)),
        "lasso:0_0~nope",
    ):
        with pytest.raises(HTTPException):
            parse_plates([bad])


def test_provinces_data_and_filter():
    """The plate_block terms' outlines: every name a vocabulary term, every
    code a lower-case slug the filter takes beside the plate codes."""
    import json
    import re

    from fiesta.plates import in_plates, parse_plates, plates_shape, provinces_geojson

    features = provinces_geojson()["features"]
    assert len(features) >= 64
    # A label only where the vocabulary misspells its term.
    props = [f["properties"] for f in features]
    labels = {p["name"]: p["label"] for p in props if "label" in p}
    assert labels["Congo Craton Craton"] == "Congo Craton"
    for node in ("magic", "karar"):
        vocabulary = json.loads((CONFIG_DIR / node / "controlled_vocabularies.json").read_text())
        terms = {item["item"] for item in vocabulary["plate_block"]["items"]}
        names = [f["properties"]["name"] for f in features]
        assert [name for name in names if name not in terms] == []
    codes = [f["properties"]["code"] for f in features]
    assert len(set(codes)) == len(codes)
    assert all(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)+", code) for code in codes)
    for feature in features:
        geometry = feature["geometry"]
        polygons = (
            geometry["coordinates"]
            if geometry["type"] == "MultiPolygon"
            else [geometry["coordinates"]]
        )
        for ring in (ring for rings in polygons for ring in rings):
            assert len(ring) >= 4 and ring[0] == ring[-1], feature["properties"]
            assert all(-180 <= lon <= 180 and -90 <= lat <= 90 for lon, lat in ring)
    for lat, lon, expected in (
        (-26.2, 28.0, {"kaapvaal-craton", "kalahari-craton"}),  # Johannesburg
        (-30.75, 121.47, {"yilgarn-craton"}),  # Kalgoorlie
        (-21.2, 118.8, {"pilbara-craton"}),
        (62.5, -114.4, {"slave-craton"}),  # Yellowknife
        (-3.1, -60.0, {"amazonian-craton"}),  # Manaus
        (50.45, 30.5, {"baltic-plate", "east-european-craton", "sarmatian-craton"}),  # Kyiv
        (35.7, 51.4, {"iranian-plate"}),  # Tehran (a Hasterok subplate)
        (-43.5, 172.6, {"zealandia-plate"}),  # Christchurch
        (21.25, 81.6, {"bhandara-craton", "indian-craton"}),  # Raipur
        (-78.46, 106.8, {"east-antarctic-craton"}),  # Vostok station
        (-77.85, 166.67, set()),  # McMurdo: the Ross Sea side, not East Antarctica
        (35.7, 139.7, set()),  # Tokyo: on no listed province
    ):
        on = {c for c in codes if in_plates(lat, lon, (c,))}
        assert on == expected, (lat, lon, on)
    assert parse_plates(["kaapvaal-craton,af", "Kaapvaal-Craton"]) == ("kaapvaal-craton", "AF")
    assert in_plates(-26.2, 28.0, parse_plates(["EU,kaapvaal-craton"]))
    shape = plates_shape(("AF", "kaapvaal-craton"))
    assert shape["type"] == "MultiPolygon" and len(shape["coordinates"]) >= 2


def test_plates_route_revalidates():
    # A browser keeps no copy past a change: no-cache + ETag, 304 while unchanged.
    import asyncio

    from fiesta.apps.routers.basemap import get_plates

    full = asyncio.run(get_plates(None))
    assert full.status_code == 200 and full.headers["cache-control"] == "public, no-cache"
    etag = full.headers["etag"]
    assert asyncio.run(get_plates(f'"stale", {etag}')).status_code == 304
    assert asyncio.run(get_plates('"stale"')).status_code == 200
    from fiesta.apps.routers.basemap import get_provinces

    provinces = asyncio.run(get_provinces(None))
    assert provinces.status_code == 200 and provinces.headers["etag"] != etag
    assert asyncio.run(get_provinces(provinces.headers["etag"])).status_code == 304


def test_map_points_name_the_rows_above_and_their_contribution():
    """A record's tooltip names its parents (from their blocks, else `_all`)
    and its contribution's citation, contributor and date."""
    from fiesta.apps.routers.search import _contribution_label, _map_points, _parent_levels

    class Node:
        hierarchy = ["contribution", "locations", "sites", "samples"]

    assert _parent_levels(Node, "samples") == ("locations", "sites")
    assert _parent_levels(Node, "contribution") == ()
    assert _parent_levels(Node, "measurements") == ()
    sample = {
        "summary": {
            "contribution": {"id": 7},
            "samples": {"sample": "A1"},
            "sites": {"site": ["S1"]},
            "_all": {"location": ["L1", "L2"], "_geo_point": {"lat": 1, "lon": 2}},
        }
    }
    assert _map_points(sample, "samples", parents=("locations", "sites"))[0]["parents"] == [
        {"table": "locations", "name": "L1"},
        {"table": "sites", "name": "S1"},
    ]
    when = "2020-01-02T00:00:00Z"
    assert _contribution_label(
        {
            "_reference": {"citation": "Smith et al. (2020)", "title": "T"},
            "_contributor": ["@smith"],
            "timestamp": when,
        }
    ) == {"citation": "Smith et al. (2020)", "contributor": "@smith", "timestamp": when}
    assert _contribution_label({"_reference": "10.1000/x"})["citation"] == "10.1000/x"
    assert _contribution_label({})["citation"] is None


def test_map_colors_are_node_configuration(magic_node):
    """magic.yaml's map colors: a column is offered on the levels whose table
    has it, a summary.* path on every level with positions; a record's value
    is its text parsed, an age in years BP by its unit."""
    from fiesta.apps.routers.search import _location_point, _map_points
    from fiesta.nodeconfig import MapColor

    public = {c["field"]: c for c in magic_node.public_config()["map_colors"]}
    assert public["vadm"]["tables"] == ["sites"]
    assert "contribution" in public["summary.contribution._reference.year"]["tables"]
    # Age: a record's median age in years BP, on every level.
    assert "contribution" in public["summary._interval.age.mid"]["tables"]
    assert magic_node.map_color("sites", "vadm") is not None
    assert magic_node.map_color("samples", "vadm") is None
    with pytest.raises(ValueError, match="summary"):
        MapColor(label="x", field="sites.age")
    with pytest.raises(ValueError, match="column field"):
        MapColor(label="x", field="summary.sites.age", unit_column="age_unit")
    from fiesta.nodeconfig import SearchConfig

    with pytest.raises(ValueError, match="unit_factors"):
        SearchConfig(
            index="x",
            levels=[],
            map_colors=[{"label": "x", "field": "age", "unit_column": "age_unit"}],
        )
    from fiesta.services import node_config as svc

    files = svc.read_tree(CONFIG_DIR, "magic")
    bad = files["magic.yaml"].decode().replace("field: vadm,", "field: no_such_column,", 1)
    with pytest.raises(svc.ConfigError, match="no_such_column"):
        svc.validate_files("magic", {**files, "magic.yaml": bad.encode()})

    age = _age_color(magic_node)

    def site(value, unit):
        return {
            "summary": {
                "contribution": {"id": 7},
                "sites": {"site": "S1", "age": value, "age_unit": unit},
                "_all": {"_geo_point": {"lat": 1, "lon": 2}},
            }
        }

    def value(doc):
        return _map_points(doc, "sites", None, age)[0].get("value")

    assert value(site("1.5", "Ma")) == 1.5e6
    assert value(site("1900", "Years AD (+/-)")) == 50
    assert value(site("1.5", "Eons")) is None
    assert value(site("n/a", "Ma")) is None
    year = magic_node.map_color("sites", "summary.contribution._reference.year")
    doc = site("1", "Ma")
    doc["summary"]["contribution"]["_reference"] = {"year": 2014}
    assert _map_points(doc, "sites", None, year)[0]["value"] == 2014
    # A location's records' mean, from the composite bucket's avg.
    bucket = {
        "key": {"contribution": 7},
        "doc_count": 3,
        "at": {"location": {"lat": 1, "lon": 2}},
        "value": {"value": 12.5},
    }
    assert _location_point(bucket)["value"] == 12.5
    assert "value" not in _location_point({**bucket, "value": {"value": None}})


def test_undersea_features_for_the_map_labels():
    from fiesta.apps.routers.basemap import undersea_features

    ring = [[179, 10], [-179, 10], [-179, 12], [179, 12], [179, 10]]
    collection = undersea_features(
        [
            (
                "point",
                [
                    {
                        "properties": {"NAME": "Axial", "TYPE": "Seamount"},
                        "geometry": {"type": "Point", "coordinates": [-130, 46]},
                    }
                ],
            ),
            (
                "line",
                [
                    {
                        "properties": {"NAME": "Gorda Ridge", "TYPE": "Ridge"},
                        "geometry": {"type": "LineString", "coordinates": [[-127, 41], [-126, 43]]},
                    }
                ],
            ),
            (
                "area",
                [
                    {
                        "properties": {"NAME": "Wide", "TYPE": "Basin"},
                        "geometry": {"type": "Polygon", "coordinates": [ring]},
                    }
                ],
            ),
            (
                "area",
                [
                    {
                        "properties": {"NAME": "", "TYPE": "Basin"},
                        "geometry": {"type": "Polygon", "coordinates": [ring]},
                    }
                ],
            ),
        ]
    )
    names = [(f["properties"]["name"], f["properties"]["kind"]) for f in collection["features"]]
    assert names == [("Axial Seamount", "point"), ("Gorda Ridge", "line"), ("Wide Basin", "area")]
    # An area across the antimeridian is labelled on it, not on the far side.
    lon, lat = collection["features"][2]["geometry"]["coordinates"]
    assert abs(abs(lon) - 179.4) < 0.5 and lat == 10.8


def test_search_scoped_to_one_contribution(monkeypatch):
    """`?contribution=` (the contribution modal): any version of that one
    contribution once its visibility is checked, not the latest-and-public
    filters of a search."""
    import asyncio

    from fiesta.apps.routers import search as router
    from fiesta.search.queries import build_search_body

    checked = []

    async def visible(session, node, contribution_id, private_key):
        checked.append((contribution_id, private_key))

    monkeypatch.setattr(router, "_get_visible_contribution", visible)
    body = build_search_body(table="sites", query="basalt")
    asyncio.run(router._constrain(None, None, body, "basalt", 16901, "key"))
    filters = body["query"]["bool"]["filter"]
    assert checked == [(16901, "key")]
    assert {"term": {"summary.contribution.id": 16901}} in filters
    assert not any("_is_latest" in str(f) or "_is_activated" in str(f) for f in filters)
    assert {"term": {"type": "sites"}} in filters


def test_facet_buckets_count_rows_and_mapped():
    """A facet value carries its rows and positioned docs besides its docs, so
    the sidebar counts follow the Summaries, Data and Map sub-tabs."""
    from fiesta.apps.routers.search import _facet_bucket
    from fiesta.search.queries import build_search_body

    body = build_search_body(
        table="sites", query=None, facets=["lithologies"], count_field="summary.sites._n_results"
    )
    assert body["aggs"]["lithologies"]["aggs"]["count"]["sum"]["missing"] == 1
    bucket = {"key": "Basalt", "doc_count": 3, "count": {"value": 12.0}, "mapped": {"doc_count": 2}}
    assert _facet_bucket(bucket) == {
        "key": "Basalt",
        "doc_count": 3,
        "rows_count": 12,
        "mapped_count": 2,
    }
    # An index that never held the count field: one row per doc.
    unsummed = {"key": "Basalt", "doc_count": 3, "count": {"value": 0}}
    assert _facet_bucket(unsummed)["rows_count"] == 3
    assert _facet_bucket({"key": "Basalt", "doc_count": 3}) == {"key": "Basalt", "doc_count": 3}


def test_large_maps_are_unique_locations(magic_node, monkeypatch):
    """Past MAP_DOCS_LIMIT records, a level of points maps as its unique
    locations per contribution (a composite aggregation), paged to the cap."""
    import asyncio

    from fiesta.apps.routers import search as router

    assert magic_node.area_tables == {"locations"}

    pages = [
        [
            {
                "key": {"tile": "24/1/1", "contribution": 7},
                "doc_count": 40,
                "at": {"location": {"lat": 88.5, "lon": 10.0}},
            },
            {"key": {"tile": "24/1/2", "contribution": 8}, "doc_count": 1, "at": {}},
        ],
        [],
    ]
    requests = []

    class Client:
        async def search(self, index, body):
            requests.append(body["aggs"]["locations"]["composite"].get("after"))
            buckets = pages[len(requests) - 1]
            return {"aggregations": {"locations": {"buckets": buckets, "after_key": {"x": 1}}}}

    monkeypatch.setattr(router, "MAP_AGG_PAGE_SIZE", 2)
    points, truncated = asyncio.run(router._location_points(Client(), "i", {"match_all": {}}))
    # The centroid is exact, even past Web Mercator's limit; no centroid, no point.
    assert points == [{"id": 7, "lat": 88.5, "lon": 10.0, "count": 40}]
    assert not truncated
    assert requests == [None, {"x": 1}]


def test_search_histogram_bins(magic_node, monkeypatch):
    """The filter modal's range histogram: equal-width bins (in log10 space
    with `log`, over the values above zero) from the min to the max, the last
    open above so the max is counted; log falls back to linear without
    positive values."""
    import asyncio
    import copy

    import pytest

    from fiesta.apps.routers import search as router

    assert router.histogram_edges(0, 10, 5, False) == [0, 2, 4, 6, 8, 10]
    assert router.histogram_edges(1, 1000, 3, True) == pytest.approx([1, 10, 100, 1000])
    assert router.histogram_edges(7, 7, 40, False) == [7, 7]
    assert [router.auto_bins(n) for n in (0, 9, 1000, 10**5, 10**7)] == [10, 10, 20, 93, 100]

    bodies = []

    def client_for(positive_min):
        class Client:
            async def search(self, index, body):
                # A copy: the route reuses one body for both requests.
                bodies.append(copy.deepcopy(body))
                if "all" in body["aggs"]:
                    return {
                        "hits": {"total": {"value": 9}},
                        "aggregations": {
                            "all": {"min": -5.0, "max": 1000.0},
                            "has": {"doc_count": 4},
                            "positive": {"s": {"value": positive_min}},
                        },
                    }
                bins = body["aggs"]["bins"]
                n = len(bins["range"]["ranges"] if "range" in bins else bins["filters"]["filters"])
                return {"aggregations": {"bins": {"buckets": [{"doc_count": 2}] * n}}}

        return Client()

    async def unconstrained(*args):
        return None

    monkeypatch.setattr(router, "_constrain", unconstrained)
    run = lambda field="summary.poles.age", **kw: asyncio.run(  # noqa: E731
        router.search_histogram(
            None,
            magic_node,
            router.SearchScope(),
            "locations",
            field=field,
            range_=None,
            bbox=None,
            filter_=None,
            query=None,
            contribution=None,
            private_key=None,
            **kw,
        )
    )

    monkeypatch.setattr(router, "get_opensearch", lambda: client_for(1.0))
    out = run(bins=3, log=True)
    ranges = bodies[-1]["aggs"]["bins"]["range"]["ranges"]
    # `counted`: the docs with a value, each once (not the bins' sum, 6).
    assert out.log and out.total == 9 and out.counted == 4
    assert ranges[0]["from"] == 1.0 and "to" not in ranges[-1]
    assert [b.hi for b in out.bins] == pytest.approx([10, 100, 1000])

    monkeypatch.setattr(router, "get_opensearch", lambda: client_for(None))
    out = run(bins=4, log=True)
    assert not out.log and out.bins[0].lo == -5.0 and out.bins[-1].hi == 1000.0
    # No `bins`: as many as the values call for (9 here, so the floor of 10).
    assert len(run(bins=None, log=False).bins) == 10
    # An interval's ranges have no stats: its values give the extent, and a
    # bin counts the docs any of whose ranges overlaps it (the filter's
    # intersects), not those with an end or best estimate in it.
    out = run(field="summary._interval.age.range", bins=4, log=False)
    assert bodies[-2]["aggs"]["all"]["stats"]["field"] == "summary._interval.age.values"
    overlaps = bodies[-1]["aggs"]["bins"]["filters"]["filters"]
    assert overlaps[0] == {"range": {"summary._interval.age.range": {"gte": -5.0, "lt": 246.25}}}
    assert overlaps[-1] == {"range": {"summary._interval.age.range": {"gte": 748.75}}}
    assert [b.count for b in out.bins] == [2, 2, 2, 2] and out.counted == 4

    # Only summary fields, never a private one.
    with pytest.raises(router.HTTPException):
        run(field="summary._private.key", bins=4, log=False)


def test_reference_metadata_in_the_legacy_shape():
    """A reference DOI's Crossref (or DataCite) record becomes the legacy
    `_reference`; a fetch's outcome decides when the DOI is fetched again."""
    import asyncio
    from datetime import UTC, datetime

    import httpx

    from fiesta.db.models import DoiReference
    from fiesta.services import references as refs
    from fiesta.services.contributions import contribution_meta

    assert refs.normalize("https://doi.org/10.1029/2019gc008479.") == "10.1029/2019GC008479"
    assert refs.normalize("doi:10.7288/V4/MAGIC/16757") == "10.7288/V4/MAGIC/16757"
    assert refs.normalize("This Study") is None

    crossref = {
        "DOI": "10.1029/2019gc008479",
        "title": ["Paleomagnetism of the Golan Heights"],
        "container-title": ["Geochemistry, Geophysics, Geosystems"],
        "published-online": {"date-parts": [[2019, 9]]},
        "issued": {"date-parts": [[2018]]},
        "volume": "20",
        "issue": "11",
        "page": "4948-4960",
        "is-referenced-by-count": 29,
        "author": [
            {
                "given": "Nicole",
                "family": "BEHAR",
                "ORCID": "https://orcid.org/0000-0002-6374-2277",
            },
            {"given": "Ron", "family": "Shaar", "affiliation": [{"name": "Hebrew University"}]},
            {"given": "Lisa", "family": "Tauxe"},
        ],
    }
    ref = refs.from_crossref(crossref)
    assert (ref["source"], ref["doi"], ref["year"]) == ("crossref", "10.1029/2019GC008479", 2019)
    assert ref["citation"] == "Behar et al. (2019)"
    assert ref["authors"][0] == {
        "family": "Behar",
        "_name": "N. Behar",
        "given": "Nicole",
        "_orcid": "0000-0002-6374-2277",
    }
    assert ref["authors"][1]["affiliation"] == ["Hebrew University"]
    assert ref["long_authors"] == "Nicole Behar, Ron Shaar, Lisa Tauxe"
    assert ref["n_citations"] == 29
    assert ref["long_citation"] == (
        "Nicole Behar, Ron Shaar, Lisa Tauxe (2019). Paleomagnetism of the Golan Heights. "
        "Geochemistry, Geophysics, Geosystems 20 (11):4948-4960. doi:10.1029/2019GC008479."
    )
    assert "<b>" in ref["html"] and '"' not in ref["html"]

    datacite = {
        "doi": "10.7288/v4/magic/16757",
        "titles": [{"title": "A MagIC dataset"}],
        "publisher": {"name": "Magnetics Information Consortium (MagIC)"},
        "publicationYear": 2020,
        "creators": [
            {
                "name": "Tauxe, Lisa",
                "nameIdentifiers": [
                    {"nameIdentifier": "0000-0002-4837-8200", "nameIdentifierScheme": "ORCID"}
                ],
            },
            {"name": "EarthRef.org", "nameType": "Organizational"},
        ],
    }
    ref = refs.from_datacite(datacite)
    assert (ref["journal"], ref["year"], ref["citation"]) == (
        "Magnetics Information Consortium (MagIC)",
        2020,
        "Tauxe & EarthRef.org (2020)",
    )
    assert ref["authors"][0]["_orcid"] == "0000-0002-4837-8200"

    # A fetch's outcome: fetched again in a week; an error retries sooner,
    # and a failed refresh keeps the metadata it had.
    row = DoiReference(doi="10.1029/2019GC008479", status="pending", attempts=0)
    assert asyncio.run(refs._apply(row, ("ok", "crossref", crossref)))
    assert row.status == "ok" and row.reference["year"] == 2019
    assert row.due_at - row.fetched_at == refs.REFRESH
    assert not asyncio.run(refs._apply(row, ("ok", "crossref", crossref)))  # unchanged
    assert not asyncio.run(refs._apply(row, httpx.ConnectError("down")))
    assert row.status == "ok" and "ConnectError" in row.error
    assert row.due_at - datetime.now(UTC) <= refs.RETRY
    missing = DoiReference(doi="10.9999/X", status="pending", attempts=0)
    assert not asyncio.run(refs._apply(missing, ("not_found", None, None)))
    assert missing.status == "not_found"

    # Indexing: the cached metadata, or just the DOI before it is fetched.
    class Row:
        id = version = contributor_id = 1
        activated_at = updated_at = datetime.now(UTC)
        data_model_version = "3.0"
        private_key = "k"
        is_activated = is_latest = True
        reference_doi = "10.1029/2019gc008479"
        previous_id = None

    class Person:
        id, name = 1, "L. Tauxe"

    assert contribution_meta(Row(), Person())["_reference"] == {"doi": "10.1029/2019gc008479"}
    assert contribution_meta(Row(), Person(), row.reference)["_reference"]["year"] == 2019


def test_reference_fetch_rate_limited():
    """A registry's 429 is `RateLimited` with its Retry-After (bounded), not an
    error the DOI is charged with: `drain` stops asking, leaves the refused DOI
    and the rest of the batch untouched, and says how long to wait."""
    import asyncio
    from contextlib import asynccontextmanager
    from datetime import UTC, datetime

    import httpx
    import pytest

    from fiesta.db.models import DoiReference
    from fiesta.services import references as refs

    def answer(status, headers=None):
        request = httpx.Request("GET", refs.CROSSREF + "10.1/x")
        return httpx.Response(status, headers=headers or {}, request=request)

    for headers, wait in (
        ({"Retry-After": "120"}, 120),
        ({}, refs.RATE_LIMIT_WAIT),
        ({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, refs.RATE_LIMIT_WAIT),
        ({"Retry-After": "86400"}, refs.MAX_WAIT),
    ):
        with pytest.raises(refs.RateLimited) as caught:
            refs._raise_for(answer(429, headers))
        assert caught.value.wait == wait
    with pytest.raises(httpx.HTTPStatusError):
        refs._raise_for(answer(503))

    due = datetime(2026, 11, 28, tzinfo=UTC)
    rows = [
        DoiReference(doi=f"10.1/{i}", status="pending", attempts=0, due_at=due) for i in range(6)
    ]
    asked = []

    async def fetch(client, doi):
        asked.append(doi)
        if doi == "10.1/1":
            raise refs.RateLimited(refs.CROSSREF + doi, "30")
        return "not_found", None, None, refs.KEEP

    class Result:
        def scalars(self):
            return self

        def all(self):
            return rows

    class Session:
        async def execute(self, statement):
            return Result()

        async def commit(self):
            pass

    @asynccontextmanager
    async def session():
        yield Session()

    @asynccontextmanager
    async def client():
        yield None

    patch = pytest.MonkeyPatch()
    patch.setattr(refs, "fetch", fetch)
    patch.setattr(refs, "CONCURRENCY", 1)
    patch.setattr(refs, "_client", client)
    patch.setattr(refs, "get_sessionmaker", lambda: session)
    try:
        counts = asyncio.run(refs.drain())
    finally:
        patch.undo()
    assert asked == ["10.1/0", "10.1/1"]  # nothing asked after the 429
    outcome = [counts[k] for k in ("not_found", "limited", "error", "wait")]
    assert outcome == [1, 5, 0, 30]
    assert rows[0].status == "not_found"
    for row in rows[1:]:  # untouched: still due, first in line, no attempt charged
        assert (row.status, row.attempts, row.due_at, row.error) == ("pending", 0, due, None)


def test_reference_openalex_fills_orcids_citations_and_details():
    """OpenAlex's ORCIDs fill in authors the registry has none for (by position
    and family name, accents folded), `n_citations` is the larger count, and the
    rest of the work is only in `details`; a failed lookup keeps the old work."""
    import asyncio

    from fiesta.db.models import DoiReference
    from fiesta.services import references as refs

    crossref = {
        "DOI": "10.1029/2019gc008479",
        "title": ["Paleomagnetism of the Golan Heights"],
        "issued": {"date-parts": [[2019]]},
        "is-referenced-by-count": 29,
        "abstract": "<jats:title>Abstract</jats:title><jats:p>Lavas &amp; dikes.</jats:p>",
        "author": [
            {
                "given": "Nicole",
                "family": "Behar",
                "ORCID": "https://orcid.org/0000-0002-6374-2277",
            },
            {"given": "Ron", "family": "Shaar"},
            {"given": "Lisa", "family": "Tauxé"},
            {"given": "Ann", "family": "Smith"},
        ],
    }
    work = {
        "id": "https://openalex.org/W1",
        "cited_by_count": 32,
        "counts_by_year": [
            {"year": 2021, "cited_by_count": 5},
            {"year": 2020, "cited_by_count": 3},
        ],
        "authorships": [
            {"raw_author_name": "N. Behar", "author": {"orcid": "https://orcid.org/0000-0009"}},
            {"raw_author_name": "Lisa Tauxe", "author": {"orcid": "https://orcid.org/0000-0002"}},
            {"raw_author_name": "Ron Shaar", "author": {"orcid": "https://orcid.org/0000-0003"}},
            {"raw_author_name": "Someone Else", "author": {"orcid": None}},
        ],
        "abstract_inverted_index": {"OpenAlex": [0], "text": [1]},
        "open_access": {"is_oa": True, "oa_status": "green", "oa_url": "https://x/oa"},
        "best_oa_location": {"pdf_url": "https://x/paper.pdf"},
        "topics": [{"display_name": "Geomagnetism"}],
        "keywords": [{"display_name": "Paleomagnetism"}],
    }
    ref = refs.build("crossref", crossref, work)
    orcids = [a.get("_orcid") for a in ref["authors"]]
    # The registry's ORCID stays; Shaar and Tauxé are found out of position.
    assert orcids == ["0000-0002-6374-2277", "0000-0003", "0000-0002", None]
    assert ref["n_citations"] == 32
    assert "abstract" not in ref and "topics" not in ref
    assert refs.build("crossref", crossref, {"cited_by_count": 3})["n_citations"] == 29

    row = DoiReference(doi="10.1029/2019GC008479", status="pending", attempts=0)
    assert asyncio.run(refs._apply(row, ("ok", "crossref", crossref, work)))
    assert row.openalex == work and row.reference == ref
    info = refs.details(row)
    assert info["abstract"] == "Lavas & dikes."  # the registry's first
    assert info["citations_by_year"] == [{"year": 2020, "count": 3}, {"year": 2021, "count": 5}]
    assert info["open_access"] == {"url": "https://x/paper.pdf", "status": "green"}
    assert (info["topics"], info["keywords"]) == (["Geomagnetism"], ["Paleomagnetism"])
    row.raw = {**crossref, "abstract": None}
    assert refs.details(row)["abstract"] == "OpenAlex text"

    # OpenAlex down: the registry fetch still counts, the old work is kept.
    assert not asyncio.run(refs._apply(row, ("ok", "crossref", crossref, refs.KEEP)))
    assert row.openalex == work
    # Not in OpenAlex: just the registry's record.
    asyncio.run(refs._apply(row, ("ok", "crossref", crossref, {})))
    assert row.reference["n_citations"] == 29 and "openalex" not in refs.details(row)


def test_reference_corrections_override_the_registry(tmp_path, monkeypatch):
    """configurations/references/corrections.yaml loads, and its fields replace
    the registry's in every place they appear (title, citations)."""
    from fiesta.services import references as refs
    from fiesta.settings import get_settings

    refs.corrections.cache_clear()
    fixes = refs.corrections()
    assert fixes, "the repository's corrections file should load"
    assert all(refs.normalize(doi) == doi and "\ufffd" not in str(f) for doi, f in fixes.items())

    ref = refs.from_crossref(
        {
            "DOI": "10.1111/j.1365-246x.1983.tb03321.x",
            "title": ["Palaeomagnetism of the Midsommers\ufffd Dolerites"],
            "author": [{"given": "Christian", "family": "Marcussen"}],
            "issued": {"date-parts": [[1983]]},
        }
    )
    assert "Midsommersø Dolerites" in ref["title"]
    assert "\ufffd" not in ref["long_citation"] + ref["html"]

    # A malformed file is refused.
    (tmp_path / "references").mkdir()
    (tmp_path / "references" / "corrections.yaml").write_text("10.1234/x:\n  titel: oops\n")
    monkeypatch.setattr(get_settings(), "config_file", tmp_path / "fiesta.yaml")
    refs.corrections.cache_clear()
    try:
        with pytest.raises(ValueError, match="unknown fields"):
            refs.corrections()
    finally:
        refs.corrections.cache_clear()


def test_issue_rows_counts_distinct_rows_per_table():
    issues = [
        {"table": "sites", "row": 1, "column": "lat", "message": "a"},
        {"table": "sites", "row": 1, "column": "lon", "message": "b"},
        {"table": "sites", "row": 4, "column": "lat", "message": "c"},
        {"table": "samples", "row": None, "column": "x", "message": "table-level"},
    ]
    assert issue_rows(issues) == {"sites": 2}


def test_rows_grid_sort_clauses(magic_node):
    from fiesta.search.grid import row_sort_clauses

    # A data-model Number sorts by script over the record's _all values and
    # its merged row; text on the keywords, missing last.
    (script, tie) = row_sort_clauses(magic_node, "sites", "lat", "asc")
    assert script["_script"]["script"]["params"]["fields"] == [
        "summary._all.lat.raw",
        "summary.sites.lat.raw",
    ]
    assert tie["summary.contribution.timestamp"]["order"] == "desc"
    first = row_sort_clauses(magic_node, "sites", "site", "desc")[0]
    assert first == {
        "summary._all.site.raw": {"order": "desc", "unmapped_type": "keyword", "missing": "_last"}
    }
    assert row_sort_clauses(magic_node, "sites", "lat; drop", "asc") is None


def test_table_sorted_order_and_issues():
    from types import SimpleNamespace

    from fiesta.services.history import _issues_by_row, sorted_order

    rows = [{"v": "10"}, {"v": ""}, {"v": "9"}, {"v": "b"}, {"v": "A"}, {"v": "9"}]
    # Numeric (data model Number): numbers, then text, then empty; ties keep file order.
    assert sorted_order(rows, "v", False, True) == [2, 5, 0, 4, 3, 1]
    assert sorted_order(rows, "v", True, True) == [0, 2, 5, 3, 4, 1]
    # Text: case-folded, "10" < "9".
    assert sorted_order(rows, "v", False, False) == [0, 2, 5, 4, 3, 1]
    # All numbers sort numerically even without the data model's type.
    assert sorted_order([{"v": "10"}, {"v": "9"}], "v", False, False) == [1, 0]

    report = SimpleNamespace(
        errors=[
            {"table": "sites", "row": 2, "column": "lat", "message": "bad lat"},
            {"table": "sites", "row": None, "column": "age", "message": "missing column"},
            {"table": "samples", "row": 1, "column": "lat", "message": "other table"},
        ],
        warnings=[
            {"table": "sites", "row": 2, "column": "lat", "message": "also odd"},
            {"table": "sites", "row": 3, "column": None, "message": "whole row"},
        ],
    )
    by_row, by_column = _issues_by_row(report, "sites")
    assert by_row[2]["lat"] == {"severity": "error", "messages": ["bad lat", "also odd"]}
    assert by_row[3][""] == {"severity": "warning", "messages": ["whole row"]}
    assert by_column == {"age": {"severity": "error", "messages": ["missing column"]}}
    assert _issues_by_row(None, "sites") == ({}, {})


def test_matching_row_finds_a_search_rows_place_in_the_file():
    from fiesta.services.history import matching_row

    rows = [
        {"site": "A", "lat": "1", "description": ""},
        {"site": "B", "lat": "2.5"},
        {"site": "B", "lat": "3"},
        {"site": "B", "lat": "3"},
    ]
    # Every named column equal as text; a blank matches a missing column.
    assert matching_row(rows, {"site": "B", "lat": "3"}) == 3
    assert matching_row(rows, {"site": "B", "lat": 2.5, "description": None}) == 2
    assert matching_row(rows, {"site": "A", "description": ""}) == 1
    assert matching_row(rows, {"site": "C"}) is None
    assert matching_row([], {"site": "A"}) is None


def test_rename_columns_writes_a_renamed_column_under_its_current_name():
    from fiesta.domain.parse import canonical_text, rename_columns

    model = {
        "tables": {
            "contribution": {"columns": {"id": {}}},
            "steps": {
                "columns": {
                    "row_id": {},
                    "step": {},
                    "percent": {"former_names": ["fraction"]},
                }
            },
            "other": {"columns": {"fraction": {}}},
        }
    }
    text = "tab\tsteps\nstep\tfraction\textra\nA\t1\tx\n>>>>>>>>>>\ntab\tother\nfraction\n2\n"
    renamed = rename_columns(text, model)
    # Only the header of the table that renamed the column changes.
    assert renamed.split("\n")[1] == "step\tpercent\textra"
    assert renamed.split("\n")[5] == "fraction"
    assert len(renamed.split("\n")) == len(text.split("\n"))
    assert parse_text(renamed).tables["steps"] == [{"step": "A", "percent": "1", "extra": "x"}]
    assert rename_columns(renamed, model) == renamed
    # A file with both names keeps both: the current column is never overwritten.
    both = "tab\tsteps\nfraction\tpercent\n1\t2\n"
    assert rename_columns(both, model) == both
    # A save renames and stamps.
    assert canonical_text(text, 7, model).split("\n")[1] == "row_id\tstep\tpercent\textra"


def test_karar_measurement_percent_columns_take_their_former_names():
    from fiesta.domain.parse import rename_columns

    node = load_deployment(CONFIG_DIR / "karar.yaml").node_for("karar")
    model = node.load_data_model(node.data_model.latest)
    text = "tab\tmeasurements\nmeasurement\tfraction_40ar_radiogenic\tfraction_39ar_k\nA\t75\t12\n"
    assert rename_columns(text, model).split("\n")[1] == (
        "measurement\tpercent_40ar_radiogenic\tpercent_39ar_k"
    )


def test_every_row_has_a_core_id_that_stamp_ids_writes():
    from fiesta.domain.parse import ParsedContribution, parse_text, stamp_ids
    from fiesta.services.history import row_with_id

    # `notes` declares no row_id; its rows are numbered all the same.
    model = {
        "tables": {
            "contribution": {"columns": {"id": {}}},
            "sections": {"columns": {"contribution_id": {}, "row_id": {}, "section": {}}},
            "notes": {"columns": {"note": {}}},
            "measurements": {"columns": {"contribution_id": {}, "row_id": {}, "measurement": {}}},
        }
    }
    text = (
        "tab\tcontribution\nid\n672\n>>>>>>>>>>\n"
        "tab\tsections\nsection\nS1\n\t\nS2\n>>>>>>>>>>\n"
        "tab\tnotes\nnote\nn1\n>>>>>>>>>>\n"
        "tab\tmeasurements\nmeasurement\nm1\nm2\nm3\n>>>>>>>>>>\n"
        "tab\tsections\nsection\nS3\n"
    )
    parsed = parse_text(text)
    # 1..N across every table but the contribution's, in file order (a blank
    # row skipped; a table split over blocks keeps each block's ids).
    assert parsed.row_ids == {"sections": [1, 2, 7], "notes": [3], "measurements": [4, 5, 6]}
    assert parsed.row_id_of("measurements", 1) == 5
    assert parsed.row_id_of("measurements", 3) is None
    # stamp_ids writes the same ids where the data model has the column.
    stamped = parse_text(stamp_ids(text, 672, model))
    for table, ids in parsed.row_ids.items():
        written = [row.get("row_id") for row in stamped.tables[table]]
        assert written == ([str(i) for i in ids] if table != "notes" else [None])
    # /CDR/672.5 is the second measurement; an unknown id is nowhere.
    assert row_with_id(parsed.row_ids, 5) == ("measurements", 2)
    assert row_with_id(parsed.row_ids, 7) == ("sections", 3)
    assert row_with_id(parsed.row_ids, 8) is None
    # Built from tables (an import, an upgrade): numbered in table order.
    built = ParsedContribution(tables={"contribution": [{}], "sites": [{}, {}], "samples": [{}]})
    assert built.row_id_of("samples", 0) == 3


def test_changed_rows_ignores_order_blanks_and_stamped_ids():
    previous = ParsedContribution(
        tables={
            "sites": [
                {"site": "a", "lat": "1", "row_id": "1", "contribution_id": "10"},
                {"site": "b", "lat": "2", "row_id": "2", "contribution_id": "10"},
                {"site": "c", "lat": "3", "row_id": "3", "contribution_id": "10"},
            ],
            "samples": [{"sample": "s1", "site": "a"}],
        }
    )
    current = ParsedContribution(
        tables={
            "sites": [
                {"lat": "1", "site": "a", "notes": "", "row_id": "7", "contribution_id": "11"},
                {"site": "b", "lat": "2.5", "row_id": "8", "contribution_id": "11"},
                {"site": "d", "lat": "4", "row_id": "9", "contribution_id": "11"},
            ],
            "samples": [{"sample": "s1", "site": "a"}],
        }
    )
    assert changed_rows(current, previous) == {"sites": {"changed": 2, "removed": 2}}


def test_bulk_indexing_retries_failures_in_transit(monkeypatch):
    """A bulk call that times out or gets a proxy's 5xx is sent again; a
    request the cluster refuses, and the last failure, are raised."""
    import asyncio

    from opensearchpy import ConnectionTimeout, RequestError, TransportError

    from fiesta.search import documents

    waits: list[float] = []

    async def no_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(documents.asyncio, "sleep", no_sleep)

    def failing(*errors):
        calls = []

        async def fake_bulk(client, actions, **options):
            calls.append(options)
            if len(calls) <= len(errors):
                raise errors[len(calls) - 1]

        monkeypatch.setattr(documents, "async_bulk", fake_bulk)
        return calls

    calls = failing(ConnectionTimeout("TIMEOUT", "", None), TransportError(500, "<html>"))
    asyncio.run(documents.bulk(None, [{"_id": "1"}], ignore_status=(404,)))
    assert len(calls) == 3 and waits == list(documents.BULK_RETRY_WAITS[:2])
    assert calls[0]["max_chunk_bytes"] == documents.BULK_BYTES
    assert calls[0]["request_timeout"] == documents.BULK_TIMEOUT
    assert calls[0]["ignore_status"] == (404,)

    calls = failing(RequestError(400, "mapper_parsing_exception"))
    with pytest.raises(RequestError):
        asyncio.run(documents.bulk(None, [{"_id": "1"}]))
    assert len(calls) == 1

    calls = failing(*[TransportError(502, "")] * 9)
    with pytest.raises(TransportError):
        asyncio.run(documents.bulk(None, [{"_id": "1"}]))
    assert len(calls) == len(documents.BULK_RETRY_WAITS) + 1


def test_indexing_streams_docs_into_bulk_chunks(monkeypatch, magic_node):
    """A contribution's docs are built as their bulk chunk is sent, never all
    at once (the outbox reindex of a 100k-record contribution held them all
    and left the dev host unresponsive), and are the docs `summarize` builds;
    summary.json.gz is written from the same stream."""
    import asyncio
    import gzip
    import json
    import types

    from fiesta.domain.summarize import summarize_stream
    from fiesta.search import documents
    from fiesta.services.contributions import _summary_gz, search_docs

    built = 0

    def docs(n):
        nonlocal built
        for i in range(n):
            built += 1
            yield {"type": "sites", "i": i}

    chunks: list[tuple[int, int]] = []

    async def fake_bulk(client, actions, **options):
        chunks.append((len(actions), built))

    async def no_refresh(index):
        pass

    monkeypatch.setattr(documents, "async_bulk", fake_bulk)
    client = types.SimpleNamespace(indices=types.SimpleNamespace(refresh=no_refresh))
    chunk = documents.BULK_CHUNK
    asyncio.run(
        documents.index_contribution_docs(client, "magic", 1, docs(2 * chunk + 1), prune=False)
    )
    # Each chunk went out once it was full: no doc built ahead of its chunk.
    assert chunks == [(chunk, chunk), (chunk, 2 * chunk), (1, 2 * chunk + 1)]

    parsed = parse_text(MAGIC_TEXT)
    *records, contribution = summarize_stream(magic_node, parsed, {"id": 1})
    assert contribution["type"] == "contribution"
    assert summarize(magic_node, parsed, {"id": 1}) == [contribution, *records]
    streamed = list(search_docs(magic_node, parsed, {"id": 1}))
    assert {d["type"] for d in streamed} >= {"contribution", "locations", "sites"}
    summary = json.loads(gzip.decompress(_summary_gz({"run": 1}, iter(streamed))))
    assert summary == json.loads(json.dumps({"provenance": {"run": 1}, "documents": streamed}))
