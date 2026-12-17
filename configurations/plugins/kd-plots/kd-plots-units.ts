// Concentration units for plots whose rows carry a unit column (RD): each
// unit as a factor to ppm (µg/g), and the oxides that a "wt%ox" value of an
// element is reported as (Fe as FeO, total iron; H as H2O; C as CO2; S as SO3).

/** ppm per unit of each mass-fraction unit. */
const PPM: Record<string, number> = {
  "wt%": 1e4,
  "g/kg": 1e3,
  "mg/kg": 1,
  ppm: 1,
  "µg/g": 1,
  "ug/g": 1,
  "µg/kg": 1e-3,
  ppb: 1e-3,
  "ng/g": 1e-3,
  "ng/kg": 1e-6,
  ppt: 1e-6,
  "pg/g": 1e-6,
  "pg/kg": 1e-9,
};

/** The units a plot may convert to (plugin.py checks `to_unit` against these). */
export const UNITS = Object.keys(PPM);

const O = 15.999;
/** [atomic mass, cations, oxygens] of each element's reported oxide. */
const OXIDES: Record<string, [number, number, number]> = {
  Si: [28.085, 1, 2],
  Ti: [47.867, 1, 2],
  Al: [26.982, 2, 3],
  Fe: [55.845, 1, 1],
  Mn: [54.938, 1, 1],
  Mg: [24.305, 1, 1],
  Ca: [40.078, 1, 1],
  Na: [22.99, 2, 1],
  K: [39.098, 2, 1],
  P: [30.974, 2, 5],
  Cr: [51.996, 2, 3],
  Ni: [58.693, 1, 1],
  Co: [58.933, 1, 1],
  H: [1.008, 2, 1],
  C: [12.011, 1, 2],
  S: [32.06, 1, 3],
  Ba: [137.327, 1, 1],
  Sr: [87.62, 1, 1],
  Zn: [65.38, 1, 1],
  Cu: [63.546, 1, 1],
  Zr: [91.224, 1, 2],
  Li: [6.94, 2, 1],
  Rb: [85.468, 2, 1],
  Cs: [132.905, 2, 1],
  Pb: [207.2, 1, 1],
};

const OXIDE_NAMES: Record<string, string> = {
  Fe: "FeO",
  H: "H₂O",
  C: "CO₂",
  S: "SO₃",
};

/** An element's oxide formula as written ("Al₂O₃"). */
export function oxideName(symbol: string): string | undefined {
  const oxide = OXIDES[symbol];
  if (!oxide) return undefined;
  if (OXIDE_NAMES[symbol]) return OXIDE_NAMES[symbol];
  const sub = (n: number) => (n === 1 ? "" : String.fromCharCode(0x2080 + n));
  return `${symbol}${sub(oxide[1])}O${sub(oxide[2])}`;
}

/**
 * The factor taking a value of `symbol` in `unit` to `target`: undefined
 * for a blank or unknown unit, or a wt%ox of an element without an oxide.
 */
export function unitFactor(unit: string, symbol: string, target: string): number | undefined {
  const to = PPM[target];
  if (!to) return undefined;
  const key = unit.trim();
  if (key === "wt%ox") {
    const oxide = OXIDES[symbol];
    if (!oxide) return undefined;
    const [mass, cations, oxygens] = oxide;
    return (1e4 * (cations * mass)) / (cations * mass + oxygens * O) / to;
  }
  const from = PPM[key];
  return from === undefined ? undefined : from / to;
}
