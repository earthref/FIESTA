// The cross-section: the top half of the Earth as a textbook draws it, not
// to scale (the crust, oceans and atmosphere are thickened to be seen). Each
// region is a slot (plugin.py REGIONS) that the node's `regions` option maps
// to a node of its tree; a slot without one is drawn but inert.
import { type ReactNode, useMemo } from "react";
import type { Theme } from "@/lib/theme";

const W = 1420;
const H = 600;
const CX = 710;
const CY = 572;

const rad = (deg: number) => (deg * Math.PI) / 180;
/** A point at radius r and angle a (degrees, 0 = right, 90 = up, 180 = left). */
function pt(r: number, a: number): [number, number] {
  return [CX + r * Math.cos(rad(a)), CY - r * Math.sin(rad(a))];
}
const f = (n: number) => n.toFixed(1);
const xy = ([x, y]: [number, number]) => `${f(x)},${f(y)}`;

/** An annular sector between radii r0 < r1 and angles a0 < a1. */
function sector(r0: number, r1: number, a0: number, a1: number): string {
  const large = a1 - a0 > 180 ? 1 : 0;
  const outer = `M${xy(pt(r1, a0))} A${r1},${r1} 0 ${large} 0 ${xy(pt(r1, a1))}`;
  if (r0 <= 0) return `${outer} L${CX},${CY} Z`;
  return `${outer} L${xy(pt(r0, a1))} A${r0},${r0} 0 ${large} 1 ${xy(pt(r0, a0))} Z`;
}

/** A polygon through polar points [r, a]. */
const polygon = (points: [number, number][]) =>
  `M${points.map(([r, a]) => xy(pt(r, a))).join(" L")} Z`;

// Radii: the core and mantle roughly in proportion, the outer layers thickened.
const R = {
  innerCore: 82,
  outerCore: 165,
  lowerMantle: 272,
  upperMantle: 334,
  oceanCrust: 348,
  sediments: 354,
  deepWater: 377,
  seaLevel: 391,
  moho: 318,
  lowerCrust: 343,
  middleCrust: 368,
  land: 399,
  troposphere: 442,
  stratosphere: 492,
};
/** The ocean basin is left of this angle, the continent right of it. */
const MARGIN = 95;

type Palette = Record<string, string>;

const LIGHT: Palette = {
  stratosphere: "#e3effa",
  troposphere: "#c9e2f7",
  inner_core: "#f8d34a",
  outer_core: "#f3a23a",
  lower_mantle: "#d8602f",
  upper_mantle: "#e88a52",
  mantle_plume: "#c2361f",
  oceanic_crust: "#5d666e",
  mid_ocean_ridge: "#737d86",
  ocean_island: "#4a5259",
  marine_sediments: "#cdb68a",
  subducted_crust: "#5d666e",
  subducted_sediment: "#cdb68a",
  lower_crust: "#8a6c47",
  middle_crust: "#a3825a",
  upper_crust: "#bd9c6c",
  continental_arc: "#6e5a44",
  deep_water: "#2a6aa6",
  surface_water: "#4c9fdc",
  hydrothermal_vents: "#3b3b3b",
  rivers: "#2f86d0",
  lakes: "#2f7cc4",
  glaciers: "#ffffff",
  aquifers: "#8cc5ec",
  precipitation: "#f5f7fa",
  marine_biosphere: "#f0a030",
  continental_biosphere: "#3d9a4b",
  outline: "#5f5e59",
  label: "#1f2937",
  labelHalo: "#ffffff",
  inlineLabel: "#ffffff",
  inlineHalo: "#3b2a1a",
  leader: "#8a8984",
};

const DARK: Palette = {
  ...LIGHT,
  stratosphere: "#17263a",
  troposphere: "#1e3550",
  inner_core: "#d9b53a",
  outer_core: "#cf8530",
  lower_mantle: "#b14d25",
  upper_mantle: "#c26c3e",
  mantle_plume: "#9e2b18",
  oceanic_crust: "#4b535a",
  mid_ocean_ridge: "#5f6870",
  ocean_island: "#3d444a",
  marine_sediments: "#a8946d",
  subducted_crust: "#4b535a",
  subducted_sediment: "#a8946d",
  lower_crust: "#6f5738",
  middle_crust: "#856a48",
  upper_crust: "#9c8058",
  continental_arc: "#5a4a38",
  deep_water: "#1d4f80",
  surface_water: "#2f78b3",
  rivers: "#4b9be0",
  lakes: "#3f8bd3",
  glaciers: "#e8eef4",
  aquifers: "#5d9ccc",
  precipitation: "#cfd6de",
  outline: "#a9a8a2",
  label: "#e5e7eb",
  labelHalo: "#111827",
  leader: "#77766f",
};

interface Shape {
  slot: string;
  d: string;
  /** Hit area wider than the drawn line (the river). */
  stroke?: number;
  /** Drawn as a line, not filled. */
  line?: boolean;
  extra?: (color: string, palette: Palette) => ReactNode;
}

/** Points along the land surface between two angles, wiggling radially. */
function riverPath(a0: number, a1: number): string {
  const steps = 28;
  const points: string[] = [];
  for (let i = 0; i <= steps; i++) {
    const a = a0 + ((a1 - a0) * i) / steps;
    const r = R.land + 0.2 + 1.6 * Math.sin(i * 1.3);
    points.push(xy(pt(r, a)));
  }
  return `M${points.join(" L")}`;
}

function cloud(r: number, a: number): string {
  const [x, y] = pt(r, a);
  const blob = (dx: number, dy: number, s: number) =>
    `M${f(x + dx - s)},${f(y + dy)} a${s},${s} 0 1 0 ${f(2 * s)},0 a${s},${s} 0 1 0 ${f(-2 * s)},0`;
  return [blob(-16, 2, 10), blob(-3, -6, 13), blob(13, 0, 11), blob(0, 5, 12)].join(" ");
}

function tree(a: number, size: number): string {
  const [bx, by] = pt(R.land - 0.5, a);
  const [tx, ty] = pt(R.land + size, a);
  const nx = (ty - by) / size;
  const ny = -(tx - bx) / size;
  const w = size * 0.42;
  return `M${f(bx + nx * w)},${f(by + ny * w)} L${f(tx)},${f(ty)} L${f(bx - nx * w)},${f(by - ny * w)} Z`;
}

function fish(r: number, a: number): string {
  const [x, y] = pt(r, a);
  return `M${f(x - 9)},${f(y)} q9,-6 16,0 q-7,6 -16,0 Z M${f(x + 6)},${f(y)} l6,-4 l0,8 Z`;
}

const SHAPES: Shape[] = [
  { slot: "stratosphere", d: sector(R.troposphere, R.stratosphere, 0, 180) },
  { slot: "troposphere", d: sector(R.seaLevel, R.troposphere, 0, 180) },
  { slot: "lower_mantle", d: sector(R.outerCore, R.lowerMantle, 0, 180) },
  { slot: "upper_mantle", d: sector(R.lowerMantle, R.upperMantle + 2, 0, 180) },
  { slot: "outer_core", d: sector(R.innerCore, R.outerCore, 0, 180) },
  { slot: "inner_core", d: sector(0, R.innerCore, 0, 180) },
  {
    // A plume rising from the core-mantle boundary to a head under the island.
    slot: "mantle_plume",
    d: polygon([
      [R.outerCore + 2, 121.4],
      [298, 120.9],
      [306, 116.2],
      [320, 114.2],
      [331, 117],
      [334, 122],
      [331, 127],
      [320, 129.8],
      [306, 127.8],
      [298, 123.1],
      [R.outerCore + 2, 122.6],
    ]),
  },
  {
    // The oceanic plate subducting under the continent: its crust...
    slot: "subducted_crust",
    d: polygon([
      [R.oceanCrust, MARGIN],
      [334, 92.4],
      [310, 89.4],
      [280, 86.6],
      [250, 84.4],
      [238, 85.4],
      [266, 87.6],
      [296, 90.2],
      [320, 93.4],
      [R.upperMantle, MARGIN + 1.5],
    ]),
  },
  {
    // ...and the sediment on it.
    slot: "subducted_sediment",
    d: polygon([
      [R.sediments, MARGIN],
      [340, 92.2],
      [316, 89.2],
      [286, 86.4],
      [256, 84.2],
      [250, 84.4],
      [280, 86.6],
      [310, 89.4],
      [334, 92.4],
      [R.oceanCrust, MARGIN],
    ]),
  },
  { slot: "oceanic_crust", d: sector(R.upperMantle, R.oceanCrust, MARGIN, 180) },
  { slot: "marine_sediments", d: sector(R.oceanCrust, R.sediments, MARGIN, 180) },
  { slot: "deep_water", d: sector(R.sediments, R.deepWater, MARGIN, 180) },
  { slot: "surface_water", d: sector(R.deepWater, R.seaLevel, MARGIN, 180) },
  {
    slot: "mid_ocean_ridge",
    d: polygon([
      [R.sediments - 1, 156],
      [R.sediments + 6, 152],
      [R.sediments + 13, 150.3],
      [R.sediments + 13, 149.7],
      [R.sediments + 6, 148],
      [R.sediments - 1, 144],
    ]),
  },
  {
    slot: "hydrothermal_vents",
    d: polygon([
      [R.sediments + 12, 150.75],
      [R.sediments + 21, 150.62],
      [R.sediments + 21, 150.32],
      [R.sediments + 12, 150.2],
    ]),
    extra: (color) => (
      <g fill={color} opacity={0.7} pointerEvents="none">
        {[
          [R.sediments + 25, 150.5, 2.6],
          [R.sediments + 29.5, 150.9, 3.2],
          [R.sediments + 34, 150.3, 3.8],
        ].map(([r, a, s]) => {
          const [x, y] = pt(r, a);
          return <circle key={r} cx={x} cy={y} r={s} />;
        })}
      </g>
    ),
  },
  {
    // A hotspot volcano over the plume, standing above sea level.
    slot: "ocean_island",
    d: polygon([
      [R.sediments - 1, 127.5],
      [R.seaLevel - 6, 123.6],
      [R.land + 1, 122.5],
      [R.land + 1, 121.5],
      [R.seaLevel - 6, 120.4],
      [R.sediments - 1, 116.5],
    ]),
  },
  { slot: "lower_crust", d: sector(R.moho, R.lowerCrust, 0, MARGIN) },
  { slot: "middle_crust", d: sector(R.lowerCrust, R.middleCrust, 0, MARGIN) },
  {
    // The upper crust, with a continental slope down to the sea floor.
    slot: "upper_crust",
    d: `${sector(R.middleCrust, R.land, 0, MARGIN - 1)} ${polygon([
      [R.middleCrust, MARGIN - 1.2],
      [R.land, MARGIN - 1.2],
      [R.seaLevel, MARGIN + 0.4],
      [R.sediments, MARGIN + 1.6],
      [R.sediments, MARGIN],
      [R.middleCrust, MARGIN],
    ])}`,
  },
  {
    slot: "aquifers",
    d: sector(R.land - 20, R.land - 7, 43, 60),
  },
  { slot: "lakes", d: sector(R.land - 6, R.land + 0.2, 65, 71.5) },
  { slot: "rivers", d: riverPath(77, 44), line: true, stroke: 14 },
  {
    // An ice cap on the high ground.
    slot: "glaciers",
    d: polygon([
      [R.land - 0.5, 35],
      [R.land + 5, 33.4],
      [R.land + 9, 30.5],
      [R.land + 10, 27.5],
      [R.land + 7, 24.5],
      [R.land - 0.5, 22.5],
    ]),
  },
  {
    // An arc volcano on the continent's edge, over the slab.
    slot: "continental_arc",
    d: polygon([
      [R.land - 0.5, 91.8],
      [R.land + 26, 89.4],
      [R.land + 27, 88.7],
      [R.land + 26, 88.1],
      [R.land - 0.5, 85.6],
    ]),
  },
  {
    slot: "precipitation",
    d: cloud(R.land + 32, 58),
    extra: (_color, palette) => (
      <g stroke={palette.rivers} strokeWidth={1.6} strokeLinecap="round" pointerEvents="none">
        {[54.6, 56.4, 58.2, 60, 61.8].map((a) => {
          const [x1, y1] = pt(R.land + 20, a);
          const [x2, y2] = pt(R.land + 8, a - 0.6);
          return <line key={a} x1={x1} y1={y1} x2={x2} y2={y2} />;
        })}
      </g>
    ),
  },
  {
    slot: "continental_biosphere",
    d: [tree(8, 16), tree(10.6, 21), tree(13.2, 15), tree(15.6, 19)].join(" "),
  },
  { slot: "marine_biosphere", d: `${fish(R.seaLevel - 7, 137)} ${fish(R.seaLevel - 18, 141)}` },
];

/** Labels in the margins, joined to their regions by leader lines. */
const LABELS: { slot: string; at: [number, number] }[] = [
  { slot: "stratosphere", at: [R.stratosphere - 22, 128] },
  { slot: "troposphere", at: [R.troposphere - 18, 140] },
  { slot: "ocean_island", at: [R.land - 4, 122] },
  { slot: "marine_biosphere", at: [R.seaLevel - 7, 137] },
  { slot: "hydrothermal_vents", at: [R.sediments + 28, 150.6] },
  { slot: "surface_water", at: [R.seaLevel - 7, 160] },
  { slot: "mid_ocean_ridge", at: [R.sediments + 4, 153] },
  { slot: "deep_water", at: [R.sediments + 12, 166] },
  { slot: "marine_sediments", at: [R.sediments - 3, 171] },
  { slot: "oceanic_crust", at: [R.oceanCrust - 7, 175] },
  { slot: "mantle_plume", at: [250, 121.9] },
  { slot: "continental_arc", at: [R.land + 20, 88.8] },
  { slot: "precipitation", at: [R.land + 38, 56] },
  { slot: "lakes", at: [R.land - 3, 68] },
  { slot: "rivers", at: [R.land + 1, 50] },
  { slot: "aquifers", at: [R.land - 13, 47] },
  { slot: "glaciers", at: [R.land + 6, 29] },
  { slot: "continental_biosphere", at: [R.land + 10, 12] },
  { slot: "upper_crust", at: [R.land - 12, 36] },
  { slot: "middle_crust", at: [R.lowerCrust + 12, 26] },
  { slot: "lower_crust", at: [R.moho + 12, 18] },
  { slot: "subducted_sediment", at: [300, 88.4] },
  { slot: "subducted_crust", at: [262, 86.2] },
];

/** Names inside the large regions. */
const INLINE: { slot: string; at: [number, number] }[] = [
  { slot: "inner_core", at: [36, 90] },
  { slot: "outer_core", at: [124, 90] },
  { slot: "lower_mantle", at: [218, 90] },
  { slot: "upper_mantle", at: [302, 58] },
];

/** The regions' labels, as a textbook names them (the node a region stands
 * for may be named otherwise: the ocean island is "OIB"). */
const SLOT_NAMES: Record<string, string> = {
  inner_core: "Inner core",
  outer_core: "Outer core",
  lower_mantle: "Lower mantle",
  upper_mantle: "Upper mantle",
  mantle_plume: "Mantle plume",
  oceanic_crust: "Oceanic crust",
  marine_sediments: "Marine sediments",
  subducted_crust: "Subducting crust",
  subducted_sediment: "Subducting sediment",
  mid_ocean_ridge: "Mid-ocean ridge",
  ocean_island: "Ocean island",
  lower_crust: "Lower crust",
  middle_crust: "Middle crust",
  upper_crust: "Upper crust",
  continental_arc: "Continental arc",
  deep_water: "Deep water",
  surface_water: "Surface water",
  hydrothermal_vents: "Hydrothermal vents",
  rivers: "Rivers",
  lakes: "Lakes",
  glaciers: "Glaciers",
  aquifers: "Aquifers",
  precipitation: "Precipitation",
  marine_biosphere: "Marine life",
  continental_biosphere: "Plants",
  troposphere: "Troposphere",
  stratosphere: "Stratosphere",
};

const LABEL_GAP = 23;

/** Margin labels' heights: each near its region's, spread so none overlap. */
function spread(ys: number[], top: number, bottom: number): number[] {
  const order = ys.map((y, i) => [y, i]).sort((a, b) => a[0] - b[0]);
  const out = new Array<number>(ys.length);
  let last = top - LABEL_GAP;
  for (const [y, i] of order) {
    last = Math.max(y, last + LABEL_GAP);
    out[i] = last;
  }
  // Pushed off the bottom: pack them upwards from it.
  let next = bottom + LABEL_GAP;
  for (const [, i] of [...order].reverse()) {
    if (out[i] < next - LABEL_GAP) break;
    out[i] = Math.min(out[i], next - LABEL_GAP);
    next = out[i];
  }
  return out;
}

export interface DrawingProps {
  theme: Theme;
  /** Slot -> its node's path (unmapped slots are inert). */
  regions: Record<string, string>;
  /** A node's name for its label. */
  nameOf: (path: string) => string;
  /** Contributions at or below a node, in the search (undefined while counting). */
  countOf: (path: string) => number | undefined;
  picked: Set<string>;
  focused?: string;
  hovered?: string;
  onHover: (path: string | undefined) => void;
  onSelect: (path: string) => void;
}

export function EarthSectionDrawing({
  theme,
  regions,
  nameOf,
  countOf,
  picked,
  focused,
  hovered,
  onHover,
  onSelect,
}: DrawingProps) {
  const palette = theme === "dark" ? DARK : LIGHT;
  const labels = useMemo(() => {
    const placed = LABELS.filter((l) => regions[l.slot]).map((l) => {
      const [x, y] = pt(...l.at);
      return { ...l, x, y, left: x < CX };
    });
    for (const left of [true, false]) {
      const side = placed.filter((l) => l.left === left);
      const ys = spread(
        side.map((l) => l.y),
        24,
        H - 14,
      );
      side.forEach((l, i) => {
        (l as typeof l & { ly: number }).ly = ys[i];
      });
    }
    return placed as ((typeof placed)[number] & { ly: number })[];
  }, [regions]);

  /** A region's label: the textbook's name for it (the node's path is its
   * tooltip and the status line's). */
  const labelOf = (slot: string) => SLOT_NAMES[slot] ?? nameOf(regions[slot]);

  const describe = (slot: string) => {
    const path = regions[slot];
    if (!path) return "";
    const n = countOf(path);
    return `${path}${n === undefined ? "" : ` — ${n.toLocaleString()} in the search`}`;
  };

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full select-none">
      <title>Cross-section of the Earth: pick a region</title>
      <defs>
        <pattern id="es-aquifer" width="6" height="6" patternUnits="userSpaceOnUse">
          <circle cx="3" cy="3" r="1.1" fill={palette.deep_water} opacity="0.6" />
        </pattern>
      </defs>
      {SHAPES.map((shape) => {
        const path = regions[shape.slot];
        const color = palette[shape.slot] ?? palette.outline;
        const active = path !== undefined;
        const isPicked = active && picked.has(path);
        const lit = active && (path === hovered || path === focused);
        const fill = shape.line ? "none" : color;
        const body = (
          <>
            {shape.line && (
              <path d={shape.d} stroke="transparent" strokeWidth={shape.stroke} fill="none" />
            )}
            <path
              d={shape.d}
              fill={fill}
              fillRule="evenodd"
              stroke={shape.line ? color : palette.outline}
              strokeWidth={shape.line ? 3.2 : 0.8}
              strokeLinejoin="round"
              strokeLinecap="round"
            />
            {shape.slot === "aquifers" && <path d={shape.d} fill="url(#es-aquifer)" />}
            {shape.extra?.(color, palette)}
            {isPicked && (
              <path
                d={shape.d}
                fill={shape.line ? "none" : "var(--color-node)"}
                fillOpacity={0.45}
                stroke="var(--color-node)"
                strokeWidth={shape.line ? 4 : 2.5}
                strokeLinejoin="round"
                pointerEvents="none"
              />
            )}
            {lit && (
              <path
                d={shape.d}
                fill={shape.line ? "none" : "#ffffff"}
                fillOpacity={0.18}
                stroke={palette.label}
                strokeWidth={shape.line ? 4.5 : 2}
                strokeLinejoin="round"
                pointerEvents="none"
              />
            )}
          </>
        );
        if (!active) return <g key={shape.slot}>{body}</g>;
        return (
          // biome-ignore lint/a11y/useSemanticElements: an SVG region cannot be a <button>
          <g
            key={shape.slot}
            role="button"
            tabIndex={0}
            aria-label={describe(shape.slot)}
            aria-pressed={isPicked}
            className="cursor-pointer focus:outline-hidden"
            onMouseEnter={() => onHover(path)}
            onMouseLeave={() => onHover(undefined)}
            onFocus={() => onHover(path)}
            onBlur={() => onHover(undefined)}
            onClick={() => onSelect(path)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onSelect(path);
              }
            }}
          >
            <title>{describe(shape.slot)}</title>
            {body}
          </g>
        );
      })}
      {/* The equatorial cut. */}
      <line
        x1={CX - R.stratosphere}
        y1={CY}
        x2={CX + R.stratosphere}
        y2={CY}
        stroke={palette.outline}
        strokeWidth={1}
        pointerEvents="none"
      />
      <g pointerEvents="none" fontSize={19} fontWeight={700} textAnchor="middle">
        {INLINE.filter((l) => regions[l.slot]).map((l) => {
          const [x, y] = pt(...l.at);
          return (
            <text
              key={l.slot}
              x={x}
              y={y + 6}
              fill={palette.inlineLabel}
              stroke={palette.inlineHalo}
              strokeWidth={3}
              strokeOpacity={0.55}
              paintOrder="stroke"
            >
              {labelOf(l.slot)}
            </text>
          );
        })}
      </g>
      <g fontSize={17}>
        {labels.map((l) => {
          const path = regions[l.slot];
          const lit = path === hovered || path === focused;
          const tx = l.left ? 196 : W - 196;
          const elbow = l.left ? tx + 6 : tx - 6;
          const n = countOf(path);
          return (
            // biome-ignore lint/a11y/noStaticElementInteractions: the label repeats its region's button
            <g
              key={l.slot}
              className="cursor-pointer"
              onMouseEnter={() => onHover(path)}
              onMouseLeave={() => onHover(undefined)}
              onClick={() => onSelect(path)}
              opacity={n === 0 && !picked.has(path) ? 0.6 : 1}
            >
              <polyline
                points={`${f(l.x)},${f(l.y)} ${f(elbow)},${f(l.ly)} ${f(tx)},${f(l.ly)}`}
                fill="none"
                stroke={lit ? palette.label : palette.leader}
                strokeWidth={lit ? 1.6 : 1}
              />
              <circle cx={l.x} cy={l.y} r={2.2} fill={lit ? palette.label : palette.leader} />
              <text
                x={l.left ? tx - 4 : tx + 4}
                y={l.ly + 5}
                textAnchor={l.left ? "end" : "start"}
                fill={palette.label}
                fontWeight={lit || picked.has(path) ? 700 : 400}
                stroke={palette.labelHalo}
                strokeWidth={3}
                strokeOpacity={0.8}
                paintOrder="stroke"
              >
                {labelOf(l.slot)}
              </text>
            </g>
          );
        })}
      </g>
    </svg>
  );
}
