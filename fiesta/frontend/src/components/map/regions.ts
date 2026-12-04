/**
 * The plates' and provinces' outlines as the maps use them (plates.ts loads
 * them): their boundaries, where to write their names, and the features the
 * Geospatial filter's map fills, outlines, names and picks. No imports, so
 * node --test runs it.
 */

export type Plate = {
  code: string;
  name: string;
  /** Its boundary as [lon, lat] polylines. */
  lines: [number, number][][];
  /** Its polygons as served (split at the antimeridian, closed over a pole),
   * for the Geospatial filter's map to fill and pick. */
  geometry: GeoJSON.Polygon | GeoJSON.MultiPolygon;
};
/** The Geospatial filter's lists of outlines to pick on its map: the
 * present-day plates and the cratons, blocks and terranes. */
export const REGION_SETS = ["plates", "blocks"] as const;
export type RegionSet = (typeof REGION_SETS)[number];

export type Plates = {
  /** By name. */
  plates: Plate[];
  /** Every plate's boundary (each one shared by two plates drawn twice). */
  lines: [number, number][][];
};

const EDGE = 1e-6;
/** An edge the polygons gained to split at the antimeridian or close over a
 * pole (both ends on ±180° or on ±90°): not a plate boundary. */
const added = ([lon1, lat1]: number[], [lon2, lat2]: number[]) =>
  (Math.abs(Math.abs(lon1) - 180) < EDGE && Math.abs(Math.abs(lon2) - 180) < EDGE) ||
  (Math.abs(Math.abs(lat1) - 90) < EDGE && Math.abs(Math.abs(lat2) - 90) < EDGE);

/** A ring's boundary, as the runs of edges between the added ones. */
const boundaryRuns = (ring: number[][]): [number, number][][] => {
  const runs: [number, number][][] = [];
  let run: [number, number][] = [];
  for (let i = 1; i < ring.length; i++) {
    if (added(ring[i - 1], ring[i])) {
      if (run.length > 1) runs.push(run);
      run = [];
      continue;
    }
    if (run.length === 0) run.push([ring[i - 1][0], ring[i - 1][1]]);
    run.push([ring[i][0], ring[i][1]]);
  }
  if (run.length > 1) runs.push(run);
  return runs;
};

export const readPlates = (geojson: GeoJSON.FeatureCollection): Plates => {
  const plates: Plate[] = [];
  const lines: [number, number][][] = [];
  for (const { properties, geometry } of geojson.features) {
    if (geometry.type !== "MultiPolygon" && geometry.type !== "Polygon") continue;
    const plate: Plate = {
      code: String(properties?.code),
      // A province's label, where the vocabulary misspells its term.
      name: String(properties?.label ?? properties?.name),
      lines: [],
      geometry,
    };
    plates.push(plate);
    const polygons =
      geometry.type === "MultiPolygon" ? geometry.coordinates : [geometry.coordinates];
    for (const rings of polygons) for (const ring of rings) plate.lines.push(...boundaryRuns(ring));
    lines.push(...plate.lines);
  }
  plates.sort((a, b) => a.name.localeCompare(b.name));
  return { plates, lines };
};

// --- Labels -----------------------------------------------------------------

const MAX_LABEL_LAT = 80;
const GRID = 16;

/** Even-odd ray casting along the latitude (rings within ±180°). */
const inRing = (lon: number, lat: number, ring: number[][]) => {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const x1 = ring[i][0];
    const y1 = ring[i][1];
    const x2 = ring[j][0];
    const y2 = ring[j][1];
    if (y1 > lat !== y2 > lat && lon < x1 + ((lat - y1) * (x2 - x1)) / (y2 - y1)) inside = !inside;
  }
  return inside;
};
const inPolygons = (lon: number, lat: number, polygons: number[][][][]) => {
  for (const rings of polygons) {
    if (!inRing(lon, lat, rings[0])) continue;
    let hole = false;
    for (let h = 1; h < rings.length && !hole; h++) hole = inRing(lon, lat, rings[h]);
    if (!hole) return true;
  }
  return false;
};

/** A boundary as flat [lon, lat, lon, lat, …] runs, for boundaryDistance. */
const flatLines = (lines: [number, number][][]) =>
  lines.map((line) => Float64Array.from(line.flat()));

/** A longitude difference the shorter way round, in [-180, 180). */
const wrap = (degrees: number) => {
  const d = (degrees + 180) % 360;
  return (d < 0 ? d + 360 : d) - 180;
};

/** The squared distance (in degrees, scaled by the cosine of the latitude
 * across) from a position to the nearest boundary, across the antimeridian;
 * no less than `floor` (the search stops there: it can't beat the best). */
const boundaryDistance = (lon: number, lat: number, lines: Float64Array[], floor: number) => {
  const k = Math.cos((lat * Math.PI) / 180);
  let best = Number.POSITIVE_INFINITY;
  for (const line of lines) {
    for (let i = 2; i < line.length; i += 2) {
      // Each segment from its own start's way round (a run can circle the globe).
      const ax = wrap(line[i - 2] - lon) * k;
      const ay = line[i - 1] - lat;
      const bx = ax + wrap(line[i] - line[i - 2]) * k;
      const by = line[i + 1] - lat;
      const dx = bx - ax;
      const dy = by - ay;
      const length = dx * dx + dy * dy;
      let t = length ? -(ax * dx + ay * dy) / length : 0;
      t = t < 0 ? 0 : t > 1 ? 1 : t;
      const x = ax + t * dx;
      const y = ay + t * dy;
      const d = x * x + y * y;
      if (d < best) {
        best = d;
        if (best <= floor) return best;
      }
    }
  }
  return best;
};

const labels = new WeakMap<Plate, [number, number] | null>();

/**
 * Where to write a plate's or province's name: the point inside it farthest
 * from its boundary (the edges its polygons gained at the antimeridian and
 * over a pole aren't boundaries, so the Pacific's lands mid-ocean), searched
 * on a grid over each polygon and refined around the best; within ±80°,
 * where the maps' fills reach. Null for an outline with no room inside.
 */
export const labelPoint = (plate: Plate): [number, number] | null => {
  const known = labels.get(plate);
  if (known !== undefined) return known;
  const polygons =
    plate.geometry.type === "MultiPolygon"
      ? plate.geometry.coordinates
      : [plate.geometry.coordinates];
  const lines = flatLines(plate.lines);
  // The best so far (none while d < 0).
  const best = { lon: 0, lat: 0, d: -1 };
  const consider = (lon: number, lat: number) => {
    if (Math.abs(lat) > MAX_LABEL_LAT || !inPolygons(lon, lat, polygons)) return;
    const d = boundaryDistance(lon, lat, lines, best.d);
    if (d > best.d) {
      best.lon = lon;
      best.lat = lat;
      best.d = d;
    }
  };
  const cells: number[] = [];
  for (const [outer] of polygons) {
    const lons = outer.map(([lon]) => lon);
    const lats = outer.map(([, lat]) => Math.max(-MAX_LABEL_LAT, Math.min(MAX_LABEL_LAT, lat)));
    const [west, east, south, north] = [
      Math.min(...lons),
      Math.max(...lons),
      Math.min(...lats),
      Math.max(...lats),
    ];
    const [w, h] = [(east - west) / GRID, (north - south) / GRID];
    cells.push(Math.max(w, h));
    for (let i = 0; i < GRID; i++)
      for (let j = 0; j < GRID; j++) consider(west + (i + 0.5) * w, south + (j + 0.5) * h);
  }
  // Refined around the best, at an eighth of the largest cell.
  if (best.d >= 0) {
    const [lon, lat] = [best.lon, best.lat];
    const step = Math.max(...cells) / 8;
    for (let i = -4; i <= 4; i++)
      for (let j = -4; j <= 4; j++) consider(lon + i * step, lat + j * step);
  }
  const point: [number, number] | null = best.d >= 0 ? [best.lon, best.lat] : null;
  labels.set(plate, point);
  return point;
};

/**
 * A list's outlines for the Geospatial filter's map to fill, outline, pick
 * (`shapes`: each one's polygons and its boundary, by `code`) and name
 * (`labels`, at labelPoint). Which are selected is the map's feature state,
 * so selecting one doesn't send them all to the map again. Worked out once
 * per list (the same object every call), so the map gets each list once.
 */
export const regionFeatures = (list: Plates): RegionFeatures => {
  const known = features.get(list);
  if (known) return known;
  const made = makeFeatures(list);
  features.set(list, made);
  return made;
};
export type RegionFeatures = {
  shapes: GeoJSON.FeatureCollection;
  labels: GeoJSON.FeatureCollection;
};
const features = new WeakMap<Plates, RegionFeatures>();

// An outline's area, roughly (square degrees, each ring's longitudes scaled by
// the cosine of its mean latitude): enough to order outlines by size.
export const roughArea = (geometry: GeoJSON.Polygon | GeoJSON.MultiPolygon): number => {
  const polygons = geometry.type === "MultiPolygon" ? geometry.coordinates : [geometry.coordinates];
  let total = 0;
  for (const rings of polygons)
    rings.forEach((ring, i) => {
      const k = Math.cos(
        (ring.reduce((sum, [, lat]) => sum + lat, 0) / ring.length) * (Math.PI / 180),
      );
      let twice = 0;
      for (let j = 1; j < ring.length; j++)
        twice += (ring[j - 1][0] * ring[j][1] - ring[j][0] * ring[j - 1][1]) * k;
      total += (i === 0 ? 1 : -1) * Math.abs(twice / 2);
    });
  return total;
};

// Largest first, so a smaller outline inside or over a larger one is drawn on
// top of it; `area` lets the map pick the smallest outline under the pointer.
const makeFeatures = (list: Plates): RegionFeatures => {
  const shapes: GeoJSON.Feature[] = [];
  const names: GeoJSON.Feature[] = [];
  const sized = list.plates.map((plate) => ({ plate, area: roughArea(plate.geometry) }));
  sized.sort((a, b) => b.area - a.area);
  for (const { plate, area } of sized) {
    const properties = { code: plate.code, name: plate.name, area };
    shapes.push({ type: "Feature", properties, geometry: plate.geometry });
    shapes.push({
      type: "Feature",
      properties,
      geometry: { type: "MultiLineString", coordinates: plate.lines },
    });
    const at = labelPoint(plate);
    if (at)
      names.push({ type: "Feature", properties, geometry: { type: "Point", coordinates: at } });
  }
  return {
    shapes: { type: "FeatureCollection", features: shapes } as GeoJSON.FeatureCollection,
    labels: { type: "FeatureCollection", features: names } as GeoJSON.FeatureCollection,
  };
};
