# The KArAr node

The K/Ar and ⁴⁰Ar/³⁹Ar Data Repository ([earthref.org/KArAr](https://earthref.org/KArAr))
archives K/Ar and Ar/Ar geochronology: samples, specimens, the experiments run
on them and their step measurements, ported from the Meteor app in the sibling
`KArAr` repository.

Key `KArAr`, slug `karar`, index `karar`, DOI prefix `10.7288/V4/KARAR`.
Configuration: [`../karar.yaml`](../karar.yaml).

## Data model

Version 1.0 in `data_models/`.

`measurements.percent_40ar_radiogenic` and `percent_39ar_k` (both 0–100) were
`fraction_40ar_radiogenic` and `fraction_39ar_k` until 2026-12-29 (A. Koppers; renamed
within 1.0). Their `former_names` keep files written with the old names loading: a save
writes the new header (docs/storage-and-migration.md).

The model follows earthref/KArAr `lib/configs/karar/data_models/1.0.js` as of 2026-12-30
(N. Jarboe, after A. Koppers's review): `specimens.decay_con_40k_citation` became three
citations (`decay_con_40k_tot_citation`, which takes the old column's values through
`former_names`, plus `_beta_citation` and `_elect_citation`); the ³⁹Ar and ³⁷Ar decay
constants are per year (`1/a`), no longer per hour, like the other decay constants;
`grain_size_large` is a Number. Values contributed before then are per hour until their
files are uploaded again.

## Vocabularies

`controlled_vocabularies.json` and `suggested_vocabularies.json`.

## Search

Levels: Contributions, Samples, Specimens, Experiments, Measurements; the
sidebar has a filter per column with data (`text`, `numeric`, `exists`). Lunar samples (`location_type: Lunar`) map onto the
Moon basemap (`search.bodies`).

## Plugins

| Plugin | What it adds |
|---|---|
| [plateau-calculations](../plugins/plateau-calculations/README.md) | per-step ages and age plateaus for experiments (a port of the legacy `PlateauCalculations`) |
| [sample-tiles](../plugins/sample-tiles/README.md) | the Geology, Age, Intensity and Method Codes grid tiles |

## Data source

[`../sources/karar.py`](../sources/karar.py) mirrors the legacy app until
cutover; it reads the `karar-contributions` buckets named in `karar.yaml`'s
`legacy:` block. See [docs/data-sources.md](../../docs/data-sources.md).
