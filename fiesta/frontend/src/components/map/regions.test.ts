// node --test (npm test): the Geospatial filter's plates and blocks on its map.
import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { labelPoint, readPlates, regionFeatures } from "./regions.ts";

const DATA = new URL("../../../../backend/fiesta/data/", import.meta.url);
const read = (name: string) =>
  readPlates(JSON.parse(fs.readFileSync(new URL(`${name}.json`, DATA), "utf8")));

test("each plate's name is inside it, the Pacific's mid-ocean", () => {
  const { plates } = read("plates");
  const at = (code: string) => {
    const plate = plates.find((each) => each.code === code);
    assert.ok(plate, code);
    const point = labelPoint(plate);
    assert.ok(point, code);
    return point;
  };
  // Across the antimeridian, but nowhere near its split.
  const [lon, lat] = at("PA");
  assert.ok(Math.abs(lat) < 30 && Math.abs(lon) > 140, `${lon}, ${lat}`);
  // Closed over the pole, but labelled where the maps fill (±80°).
  const [, south] = at("AN");
  assert.ok(south <= -60 && south >= -80, `${south}`);
  const [naLon, naLat] = at("NA");
  assert.ok(naLon < -60 && naLon > -130 && naLat > 30, `${naLon}, ${naLat}`);
});

test("a list's features are worked out once, every outline named", () => {
  for (const name of ["plates", "provinces"]) {
    const list = read(name);
    const started = performance.now();
    const features = regionFeatures(list);
    // About 70 ms for the plates on a laptop; well under a second anywhere.
    assert.ok(performance.now() - started < 1000);
    assert.equal(regionFeatures(list), features);
    // A polygon and a boundary per outline, by code (the map's feature ids).
    assert.equal(features.shapes.features.length, 2 * list.plates.length);
    assert.equal(features.labels.features.length, list.plates.length);
    assert.ok(features.shapes.features.every((f) => typeof f.properties?.code === "string"));
  }
});

test("smaller outlines come after (are drawn over) the larger ones they overlap", () => {
  const { shapes } = regionFeatures(read("provinces"));
  const fills = shapes.features.filter((f) => f.geometry.type !== "MultiLineString");
  const areas = fills.map((f) => Number(f.properties?.area));
  assert.ok(areas.every((area, i) => area > 0 && (i === 0 || area <= areas[i - 1])));
  const at = (code: string) => fills.findIndex((f) => f.properties?.code === code);
  // Kaapvaal lies in the Kalahari Craton, Sarmatia in the East European Craton.
  assert.ok(at("kaapvaal-craton") > at("kalahari-craton"));
  assert.ok(at("sarmatian-craton") > at("east-european-craton"));
});
