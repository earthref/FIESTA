import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../lib/api";
import { useNodeConfig } from "../../lib/config";
import { useSearchSetting } from "../../lib/saved-search";
import type { MapColorOption, SearchLevel, SearchScope } from "../../lib/types";
import { singularize } from "../../lib/utils";
import { Icon } from "../ui/icon";
import { Spinner } from "../ui/spinner";
import { BODIES, type Body, bodiesOf } from "./bodies";
import { defaultArea, type Extent } from "./default-area";
import { encodeLasso, isLasso, type LonLat, lassoOutline } from "./lasso";
import type { MapLine } from "./lines-layer";
import {
  type ColorScale,
  colorPoints,
  colorScale,
  formatValue,
  NO_VALUE_COLOR,
  RAMP,
  valueAt,
} from "./map-colors";
import {
  BODY_PLACES,
  BodyButtons,
  type GeoTool,
  IN_MODE,
  MODE_PLACES,
  ModeButtons,
  mapButtonClass,
  useBody,
  useSavedMode,
} from "./map-mode";
import {
  type ApiMapContribution,
  type ApiMapPoint,
  type Area,
  areaToBbox,
  type MapPoint,
  MODES,
  type Mode,
  pointKey,
  recordsOf,
  toMapPoint,
} from "./map-points";
import { isPlate, isProvince, outlineCenter, usePlates, useProvinces } from "./plates";
import { type RegionFeatures, type RegionSet, regionFeatures } from "./regions";

// MapLibre (~800 KB) loads with the first map.
const MapLibreMap = lazy(() => import("./maplibre-map"));
// No plates filter (a stable default).
const NO_PLATES: string[] = [];
// No search levels yet (a stable default).
const NO_LEVELS: SearchLevel[] = [];

interface MapPointsPage {
  total: number;
  points: ApiMapPoint[];
  truncated?: boolean;
  contributions?: Record<string, ApiMapContribution>;
}

// The field the markers are colored by (a node `map_colors` field, or "" for
// the node's color): a setting of the saved search, so a shared link colors
// its map the same way.
const COLOR_SETTING = "map.color";
const isString = (value: unknown) => typeof value === "string";

function usePoints(
  level: SearchLevel,
  query: string,
  ranges: string[] | undefined,
  filters: string[] | undefined,
  has: string[] | undefined,
  bbox: string | undefined,
  color: string,
  enabled = true,
  colorBy?: string,
  scope?: SearchScope,
  plates?: string[],
) {
  const levels = useNodeConfig().data?.search_levels ?? NO_LEVELS;
  // The same function while its inputs are: React Query runs `select` again
  // whenever it changes, and converting a large search's points took seconds,
  // on every render of the map (switching the Geospatial filter's tools).
  // biome-ignore lint/correctness/useExhaustiveDependencies: level by its table and name
  const select = useCallback(
    (page: MapPointsPage) => {
      const context = {
        table: level.table,
        contributions: page.contributions,
        levelLabel: (table: string) =>
          singularize(levels.find((l) => l.table === table)?.name ?? table).toLowerCase(),
        withSource: true,
      };
      return {
        ...page,
        points: page.points.flatMap(
          (p) =>
            toMapPoint(
              p,
              singularize(level.name).toLowerCase(),
              color,
              level.name.toLowerCase(),
              context,
            ) ?? [],
        ),
      };
    },
    [level.table, level.name, levels, color],
  );
  return useQuery({
    queryKey: [
      "search-points",
      level.table,
      query,
      ranges,
      filters,
      has,
      bbox,
      plates,
      colorBy,
      scope,
    ],
    queryFn: () =>
      api<MapPointsPage>(`/search/${level.table}/points`, {
        params: {
          ...scope,
          query: query || undefined,
          range: ranges,
          filter: filters?.length ? filters : undefined,
          has: has?.length ? has : undefined,
          bbox,
          plate: plates?.length ? plates : undefined,
          color_by: colorBy,
        },
      }),
    select,
    enabled,
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  });
}

/** Where the search's positioned records are (the Geospatial filter's
 * default area), without fetching them. */
function useExtent(
  level: SearchLevel,
  query: string,
  ranges: string[] | undefined,
  filters: string[] | undefined,
  has: string[] | undefined,
  scope: SearchScope | undefined,
  enabled: boolean,
) {
  return useQuery({
    queryKey: ["search-extent", level.table, query, ranges, filters, has, scope],
    queryFn: () =>
      api<Extent>(`/search/${level.table}/extent`, {
        params: {
          ...scope,
          query: query || undefined,
          range: ranges,
          filter: filters?.length ? filters : undefined,
          has: has?.length ? has : undefined,
        },
      }),
    enabled,
    staleTime: 60_000,
  });
}

/** The colors' key: the ramp from the scale's low to high value, and the
 * color of records without one. */
function ColorLegend({ scale, option }: { scale: ColorScale | null; option: MapColorOption }) {
  return (
    <div className="pointer-events-none absolute bottom-2 left-2 rounded-sm bg-surface/90 px-2 py-1.5 text-[13px] text-gray-700 shadow">
      <div className="font-bold">
        {option.label}
        {option.log && <span className="font-normal text-gray-500"> (log scale)</span>}
      </div>
      {scale ? (
        <>
          <div
            className="mt-1 h-2.5 w-44 rounded-sm"
            style={{ background: `linear-gradient(to right, ${RAMP.join(", ")})` }}
          />
          <div className="mt-0.5 flex w-44 justify-between">
            <span>{formatValue(option, valueAt(scale, 0))}</span>
            {scale.high > scale.low && <span>{formatValue(option, valueAt(scale, 1))}</span>}
          </div>
        </>
      ) : (
        <div className="mt-0.5 text-gray-500">No values in this search</div>
      )}
      <div className="mt-1 flex items-center gap-1.5">
        <span
          className="inline-block h-2.5 w-2.5 rounded-full border border-white"
          style={{ background: NO_VALUE_COLOR }}
        />
        No value
      </div>
    </div>
  );
}

/** An area filter asked for (the Geospatial filter modal on opening without
 * one, or its map's Filter by area button), in a given view (`mode`), and zooming the map to it (`zoomTo`). */
export type AreaRequest = { mode?: Mode; zoomTo?: boolean };

/**
 * The search's map (ported from osu-mgr.org's search map): every positioned
 * record at this level matching the search, on a globe, a Mercator map or a
 * globe over either pole, over Esri's Ocean basemap. With `editArea` (the
 * Geospatial filter's map, in its modal and on the Map tab alike, both the
 * GeoFilterPanel since 2026-12-15) the area filter is a box that can be moved
 * and resized on the map, and the records it leaves out stay on the map in
 * grey. Records on the Moon are on its map (the Earth / Moon buttons); the
 * area is on Earth. So are the filter's `plates`, which the map outlines.
 * With a `tool` (the filter's Box / Lasso / Plates / Blocks, where it offers
 * plates) the map does what it says: the box above; a lasso drawn by
 * dragging (replacing the last one, or added with Shift); or every plate, or
 * every craton, block and terrane, named on the map to click and select or
 * deselect. Lassos, plates and blocks all go to onRegionsChange as the
 * filter's codes (lasso.ts).
 */
export function SearchMap({
  level,
  query,
  ranges,
  filters,
  has,
  area,
  plates = NO_PLATES,
  editArea = false,
  areaDisabled = false,
  onAreaChange = () => {},
  areaRequest = null,
  onRequestArea = () => {},
  onAreaRequestDone,
  onSelect,
  color,
  scope,
  tool,
  onRegionsChange,
  preloadRegions = true,
}: {
  level: SearchLevel;
  query: string;
  ranges?: string[];
  /** The Summaries grid's column filters ("<column>:<text>"). */
  filters?: string[];
  /** The with/without data filter's entries ("[!]<table>:<column>"). */
  has?: string[];
  /** The search's scope filters (My contributions, Previous versions). */
  scope?: SearchScope;
  area: Area | null;
  /** The Geospatial filter's plates (codes): records on any of them. */
  plates?: string[];
  /** The area is drawn, moved and resized here (the Geospatial filter's map). */
  editArea?: boolean;
  /** No area can be drawn (the filter is by plates): no Filter by area button. */
  areaDisabled?: boolean;
  onAreaChange?: (area: Area | null) => void;
  areaRequest?: AreaRequest | null;
  onRequestArea?: () => void;
  // Called when a request needs no new area (there is one already).
  onAreaRequestDone?: () => void;
  onSelect: (contributionId: string) => void;
  color: string;
  /** What dragging and clicking on the map does (with editArea). */
  tool?: GeoTool;
  /** The filter's plate, block and lasso codes, as picked or drawn on the map. */
  onRegionsChange?: (codes: string[]) => void;
  /** With a tool, the plates and blocks load at once (the modal's), else
   * when their tool is chosen (the Map tab's, which opens with the page). */
  preloadRegions?: boolean;
}) {
  // The view mode, remembered in this browser for every search map.
  const [mode, setMode] = useSavedMode("search-map-mode");
  // An area the map zooms to (see AreaRequest).
  const [zoomTo, setZoomTo] = useState<Area | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: switches once per request
  useEffect(() => {
    if (areaRequest?.mode && areaRequest.mode !== mode) setMode(areaRequest.mode);
  }, [areaRequest]);

  // The level's "Color by" options; one saved for another level is kept for
  // when it is offered again.
  const { data: config } = useNodeConfig();
  const colorOptions = (config?.map_colors ?? []).filter((o) => o.tables.includes(level.table));
  const [colorBy, setColorBy] = useSearchSetting(COLOR_SETTING, "", isString);
  const colorOption = colorOptions.find((o) => o.field === colorBy) ?? null;

  // While the Geospatial filter's default area is drawn (asked for, with no
  // area or plates yet), no records are fetched: the search's extent comes
  // first (one aggregation), the area from it, then only the records inside.
  const drawing = editArea && Boolean(areaRequest) && !area && plates.length === 0;
  const extent = useExtent(level, query, ranges, filters, has, scope, drawing);
  const inArea = usePoints(
    level,
    query,
    ranges,
    filters,
    has,
    area ? areaToBbox(area) : undefined,
    color,
    !drawing,
    colorOption?.field,
    scope,
    plates,
  );
  const geoFiltered = Boolean(area) || plates.length > 0;
  // With an area (or plates), the same search without it, for the grey context
  // points: after the records in the area, which show first.
  const all = usePoints(
    level,
    query,
    ranges,
    filters,
    has,
    undefined,
    color,
    editArea && geoFiltered && inArea.isSuccess,
    undefined,
    scope,
  );
  // The filter's plates outlined on its map (the modal's), in the node color.
  // Its cratons, blocks and terranes the same way.
  // Lassos the same way.
  // With the filter's tools, both lists load with the modal, to be ready; on
  // the Map tab, once their tool is chosen.
  const picking = editArea ? tool : undefined;
  const preload = picking !== undefined && preloadRegions;
  const plateList = usePlates(
    editArea && (plates.some(isPlate) || picking === "plates" || preload),
  );
  const provinceList = useProvinces(
    editArea && (plates.some(isProvince) || picking === "blocks" || preload),
  );
  const plateLines = useMemo<MapLine[]>(
    () =>
      editArea
        ? [
            ...[...(plateList.data?.plates ?? []), ...(provinceList.data?.plates ?? [])]
              .filter((plate) => plates.includes(plate.code))
              .flatMap((plate) => plate.lines),
            ...plates.filter(isLasso).flatMap((code) => {
              const outline = lassoOutline(code);
              return outline ? [outline] : [];
            }),
          ].map((coords) => ({ coords, color, width: 2.5 }))
        : [],
    [editArea, plateList.data, provinceList.data, plates, color],
  );
  // The plates, and the cratons, blocks and terranes, to pick on the map: each
  // list's outlines and names worked out once (regionFeatures keeps them) and
  // sent to the map once, while the browser is idle after the lists load (or
  // at once, when its tool is chosen first), so switching tools only shows
  // one; the map shows the tool's.
  const [warm, setWarm] = useState(false);
  const listsLoaded = Boolean(plateList.data && provinceList.data);
  useEffect(() => {
    if (picking === undefined || !listsLoaded || warm) return;
    const idle = window.requestIdleCallback ?? ((run: () => void) => window.setTimeout(run, 200));
    const cancel = window.cancelIdleCallback ?? window.clearTimeout;
    const id = idle(() => setWarm(true));
    return () => cancel(id);
  }, [picking, listsLoaded, warm]);
  const regionSets = useMemo<Partial<Record<RegionSet, RegionFeatures>>>(
    () => ({
      ...(plateList.data && (warm || picking === "plates")
        ? { plates: regionFeatures(plateList.data) }
        : {}),
      ...(provinceList.data && (warm || picking === "blocks")
        ? { blocks: regionFeatures(provinceList.data) }
        : {}),
    }),
    [plateList.data, provinceList.data, warm, picking],
  );
  const regionsShown: RegionSet | null =
    picking === "plates" || picking === "blocks" ? picking : null;
  // Codes picked or drawn on the map, which it doesn't then move to.
  const pickedOnMap = useRef(new Set<string>());
  const toggleRegion = (code: string) => {
    if (!plates.includes(code)) pickedOnMap.current.add(code);
    onRegionsChange?.(
      plates.includes(code) ? plates.filter((other) => other !== code) : [...plates, code],
    );
  };
  // A new lasso replaces the last one, or, with Shift held, adds to them.
  const addLasso = (vertices: LonLat[], add: boolean) => {
    const code = encodeLasso(vertices);
    pickedOnMap.current.add(code);
    onRegionsChange?.([...(add ? plates : plates.filter((other) => !isLasso(other))), code]);
  };
  // A plate, craton or block added to the filter (from the modal's lists, not
  // the map) is brought to the middle of the map (the globe turned to it, the
  // Mercator map panned), at the same zoom, once its outline has loaded; the
  // last one added when several are.
  const shownPlates = useRef(plates);
  const [addedPlate, setAddedPlate] = useState<string | null>(null);
  useEffect(() => {
    const added = plates.filter(
      (code) => !shownPlates.current.includes(code) && !pickedOnMap.current.has(code),
    );
    shownPlates.current = plates;
    if (editArea && added.length) setAddedPlate(added[added.length - 1]);
  }, [plates, editArea]);
  const [centerOn, setCenterOn] = useState<{ lon: number; lat: number } | null>(null);
  useEffect(() => {
    if (!addedPlate) return;
    const outline = [...(plateList.data?.plates ?? []), ...(provinceList.data?.plates ?? [])].find(
      (plate) => plate.code === addedPlate,
    );
    if (!outline) return;
    setAddedPlate(null);
    const center = outlineCenter(outline.lines);
    if (center) setCenterOn(center);
  }, [addedPlate, plateList.data, provinceList.data]);
  const fetched = inArea.data?.points;
  // Scaled to the values of the search's points (in the area, if any).
  const scale = useMemo(
    () => (colorOption && fetched ? colorScale(colorOption, fetched) : null),
    [colorOption, fetched],
  );
  const colored = useMemo(
    () => (fetched && colorOption ? colorPoints(fetched, scale) : (fetched ?? [])),
    [fetched, colorOption, scale],
  );
  // The bodies with records, most first (an area on Earth leaves the others'
  // out).
  const bodies = useMemo(() => bodiesOf(fetched ?? []), [fetched]);
  const [body, setBody] = useBody(bodies);
  const onEarth = body === "earth";
  // biome-ignore lint/correctness/useExhaustiveDependencies: switches once per request
  useEffect(() => {
    if (areaRequest) setBody("earth");
  }, [areaRequest]);
  const points = useMemo(
    () => colored.filter((p) => (p.body ?? "earth") === body),
    [colored, body],
  );
  const context = useMemo<MapPoint[]>(() => {
    if (!editArea || !geoFiltered || !all.data) return [];
    // A record, or a location's records in a contribution (whose name is their
    // number, which differs between the two searches).
    const key = (p: MapPoint) => `${p.id}|${p.count === undefined ? p.name : ""}|${pointKey(p)}`;
    const plotted = new Set(points.map(key));
    return all.data.points.filter((p) => (p.body ?? "earth") === body && !plotted.has(key(p)));
  }, [geoFiltered, all.data, points, body, editArea]);

  // An area asked for, in the view asked for, once the search's extent has
  // loaded: around its records when they fit in 20° each way, else 20° around
  // where most of them are (defaultArea), and the map zoomed to it. With an
  // area already, the request only zooms to it.
  const unfiltered = !query.trim() && !ranges?.length && !filters?.length && !has?.length;
  const areaPending =
    Boolean(areaRequest) &&
    (!areaRequest?.mode || areaRequest.mode === mode) &&
    (Boolean(area) ||
      (!drawing && !inArea.isFetching) ||
      (drawing && !extent.isFetching && (extent.isSuccess || extent.isError)));
  // biome-ignore lint/correctness/useExhaustiveDependencies: runs when the request can be answered
  useEffect(() => {
    if (!areaPending) return;
    if (area || !drawing) {
      if (area && areaRequest?.zoomTo) setZoomTo(area);
      onAreaRequestDone?.();
      return;
    }
    const next = extent.data ? defaultArea(extent.data) : null;
    // None positioned (or the extent failed): no area; the records load as they are.
    if (!next) return onAreaRequestDone?.();
    setZoomTo(next);
    onAreaChange(next);
  }, [areaPending]);

  // The records on each body, and in each view of the body shown, for their
  // buttons (none until the points load): a contribution is drawn at each of
  // its positions, and a large search's points are locations with a count of
  // records each.
  const counts = useMemo(() => {
    if (!fetched) return undefined;
    const records = (of: MapPoint[]) =>
      level.table === "contribution"
        ? new Set(of.map((p) => p.id)).size
        : of.reduce((sum, p) => sum + recordsOf(p), 0);
    const on = (each: Body) => colored.filter((p) => (p.body ?? "earth") === each);
    return {
      bodies: Object.fromEntries(BODIES.map(([each]) => [each, records(on(each))])),
      modes: Object.fromEntries(
        MODES.map(([each]) => [each, records(points.filter((p) => IN_MODE[each](p.lat)))]),
      ) as Record<Mode, number>,
    };
  }, [fetched, colored, points, level.table]);
  // A disabled button's tooltip: where there are none, and, for a filtered
  // search, that clearing its filters shows more.
  const records = level.name.toLowerCase();
  const noneMapped = (where: string) =>
    unfiltered && !geoFiltered
      ? `No mapped ${records} ${where}`
      : `No mapped ${records} ${where} match this search; clear its filters to see more`;
  const onBody = (each: Body) => BODY_PLACES[each];
  const inMode = (each: Mode) => (each === "globe" ? onBody(body) : MODE_PLACES[each]);

  // The view re-centres on the points for a new search, not for an area edit.
  const focusKey = JSON.stringify([level.table, query, ranges, filters, has]);
  // Only show the loading overlay when a refresh is slow.
  const [showLoading, setShowLoading] = useState(false);
  const loading = inArea.isFetching || (drawing && extent.isFetching);
  useEffect(() => {
    if (!loading) return setShowLoading(false);
    const timer = setTimeout(() => setShowLoading(true), 500);
    return () => clearTimeout(timer);
  }, [loading]);

  const buttonClass = mapButtonClass;

  return (
    <div className="flex h-full flex-col gap-2 py-2">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-[13px]">
        <BodyButtons
          bodies={["earth", ...(config?.bodies ?? [])]}
          body={body}
          setBody={setBody}
          counts={counts?.bodies}
          emptyTitle={(each) => noneMapped(onBody(each))}
        />
        <ModeButtons
          mode={mode}
          setMode={setMode}
          counts={counts?.modes}
          emptyTitle={(each) => noneMapped(inMode(each))}
        />
        {!editArea || areaDisabled || (tool && tool !== "box") ? null : area ? (
          <button
            type="button"
            onClick={() => onAreaChange(null)}
            title="Stop filtering by the area on the map"
            className={`inline-flex items-center gap-1 rounded-sm border px-2 py-1 font-bold ${buttonClass(false)}`}
          >
            <Icon name="close" className="h-3 w-3" />
            Remove area
          </button>
        ) : (
          onEarth && (
            <button
              type="button"
              onClick={onRequestArea}
              title="Filter to an area you can move and resize on the map"
              className={`inline-flex items-center gap-1 rounded-sm border px-2 py-1 font-bold ${buttonClass(false)}`}
            >
              <Icon name="map-marker" className="h-3 w-3" />
              Filter by area
            </button>
          )
        )}
        {colorOptions.length > 0 && (
          <label className="inline-flex items-center gap-1.5 font-bold text-gray-700">
            Color by
            <select
              value={colorOption?.field ?? ""}
              onChange={(event) => setColorBy(event.target.value)}
              className="rounded-sm border border-gray-300 bg-surface px-1.5 py-1 font-normal"
            >
              <option value="">None</option>
              {colorOptions.map((o) => (
                <option key={o.field} value={o.field}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
        )}
        {inArea.data?.truncated && (
          <span className="text-gray-600">
            The first of {inArea.data.total.toLocaleString()} mapped {records}
          </span>
        )}
      </div>
      <div className="relative min-h-[300px] flex-1 overflow-hidden rounded-sm border border-gray-300">
        <Suspense fallback={<Spinner />}>
          <MapLibreMap
            mode={mode}
            body={body}
            points={points}
            onSelect={onSelect}
            area={editArea && onEarth ? area : null}
            onAreaChange={onAreaChange}
            zoomTo={onEarth ? zoomTo : null}
            centerOn={onEarth ? centerOn : null}
            focusKey={focusKey}
            context={context}
            lines={onEarth ? plateLines : undefined}
            regionSets={regionSets}
            regionsShown={onEarth ? regionsShown : null}
            selectedRegions={plates}
            onRegionClick={toggleRegion}
            lasso={onEarth && picking === "lasso"}
            onLasso={addLasso}
          />
        </Suspense>
        {colorOption && inArea.data && points.length > 0 && (
          <ColorLegend scale={scale} option={colorOption} />
        )}
        {showLoading ? (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-surface/40">
            <span className="flex items-center gap-2 rounded-sm bg-surface/90 px-3 py-1.5 text-[13px] shadow">
              <Spinner />
              Loading…
            </span>
          </div>
        ) : (
          !loading &&
          !drawing &&
          points.length === 0 && (
            <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
              <span className="rounded-sm bg-surface/90 px-3 py-1.5 text-[13px] text-gray-500 shadow">
                {inArea.error
                  ? "The map's records could not be loaded"
                  : "No mapped locations match this search"}
              </span>
            </div>
          )
        )}
      </div>
    </div>
  );
}
