# `column-split` (RD)

A column's values split into facet columns by what another column says they
are. RD's `values.element` holds elements (`La`), isotopes (`143Nd/144Nd`,
`e-Nd`, `d18O`) and element ratios or indices (`La[n]/Yb[n]`, `Mg#`), and
`values.quantity` (derived by RD's data source) says Element, Isotope or
Ratio. One facet over `element` lists all three kinds together; this plugin
derives one text column per kind, so the node YAML makes each an ordinary
sidebar facet:

```yaml
features:
  plugins: [periodic-table, column-split]
plugins:
  column-split:
    table: values
    column: element
    by: quantity
    split: { isotope: Isotope, ratio: Ratio }
search:
  filters:
    - { type: facet, field: isotope, label: Isotope }
    - { type: facet, field: ratio, label: Ratio }
```

Each derived column holds, on a record doc of `table`, the `column` values of
its rows whose `by` value is the split's (case ignored by default); the
contribution doc gets the union of its records', as for every derived column
(`derived_columns` / `derive_values`, docs/plugins.md). RD's elements are the
`periodic-table` plugin's filter, so it splits out only the isotopes and the
ratios. A pick is the usual `<name>:"<value>"` token.

Derived at indexing: a new or changed split needs a `fiesta rebuild`.

| Option | Default | What |
|---|---|---|
| `table` | (required) | a hierarchy table below the contribution whose rows are split |
| `column` | (required) | the mixed column |
| `by` | (required) | the column saying what each value is |
| `split` | (required) | derived column name → the `by` value whose rows it takes; a name must not be a data-model column |
| `ignore_case` | `true` | compare `by` values ignoring case |

No UI and no routes. `test_column_split.py`: RD's split, the search docs, the checks.
