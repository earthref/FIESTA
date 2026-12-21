// A range filter's bounds between the URL (base units: an age's years BP) and
// its min/max boxes (the filter's units: Ma, `scale` 1e6). No imports: `npm
// test` loads this file in Node.

/** Enough digits to drop float noise (1.1 × 1e6 = 1100000.0000000002) and
 * keep every digit a box, a bin edge or a date's epoch ms gives. */
const DIGITS = 15;

/** A stored bound in the filter's units, for its box: exact, so reopening the
 * filter shows the bound applied and the bins it selected stay selected. */
export const boundText = (stored: string, scale: number): string =>
  String(Number((Number(stored) / scale).toPrecision(DIGITS)));

/** A typed bound in base units, for the URL. */
export const storedBound = (typed: string, scale: number): string =>
  String(Number((Number(typed) * scale).toPrecision(DIGITS)));
