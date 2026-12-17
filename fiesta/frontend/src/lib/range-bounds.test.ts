// node --test (npm test): a range filter's bounds survive the trip through the
// URL, so reopening the filter shows what was applied.
import assert from "node:assert/strict";
import { test } from "node:test";
import { boundText, storedBound } from "./range-bounds.ts";

test("typed bounds are stored without float noise", () => {
  assert.equal(storedBound("1.1", 1e6), "1100000");
  assert.equal(storedBound("0.000364832", 1e6), "364.832");
  assert.equal(storedBound("-0.5", 1e6), "-500000");
  // A date's epoch ms (scale 1) keeps its last millisecond.
  assert.equal(storedBound("1763337599999", 1), "1763337599999");
});

test("stored bounds show every digit, not four significant ones", () => {
  // A bin edge the histogram selected (edgeValue's six digits) comes back
  // whole: rounded to 0.5329 it no longer covered its bin.
  assert.equal(boundText("532886", 1e6), "0.532886");
  assert.equal(boundText("364.832", 1e6), "0.000364832");
  assert.equal(boundText("4554000000000", 1e6), "4554000");
  assert.equal(boundText("0.5", 1e6), "5e-7");
});

test("a bound round-trips through the URL", () => {
  for (const typed of ["0.0117", "1.06697", "2.58", "541", "0.000123456", "-1"]) {
    assert.equal(boundText(storedBound(typed, 1e6), 1e6), String(Number(typed)));
  }
});
