// node --test (npm test): the portal bar's repository menu order.
import assert from "node:assert/strict";
import { test } from "node:test";
import { byContributions } from "./portal-order.ts";

const counts: Record<string, number | undefined> = {
  MagIC: 4000,
  KdD: 120,
  CDR: 900,
  GERM: undefined,
  SBN: undefined,
  RD: 735,
  References: undefined,
  SC: 0,
};
const labels = Object.keys(counts);

test("most contributions first, uncounted entries after in their order", () => {
  assert.deepEqual(
    byContributions(labels, (label) => counts[label]),
    ["MagIC", "CDR", "RD", "KdD", "SC", "GERM", "SBN", "References"],
  );
});

test("without counts (still loading) the given order stays", () => {
  assert.deepEqual(
    byContributions(labels, () => undefined),
    labels,
  );
});

test("equal counts keep their given order", () => {
  assert.deepEqual(
    byContributions(["A", "B", "C"], (label) => (label === "C" ? 5 : 1)),
    ["C", "A", "B"],
  );
});
