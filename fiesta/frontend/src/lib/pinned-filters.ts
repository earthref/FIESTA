// The search sidebar's order: a node's pinned filters (YAML
// `search.pinned_filters`) first, then applied ones, then the most records,
// and last its specialty filters (`search.specialty_filters`), a group
// collapsed by default.
import type { PinnedFilters } from "./types";

/** The filters a rule list (`search.pinned_filters`, at the top, or
 * `search.specialty_filters`, at the foot) pins on `level` and `view`: those
 * of the most specific rule that applies there (a rule's empty `levels` or
 * `views` means any). Naming views counts 2 and naming levels 1, so a
 * level + view rule beats a view rule, which beats a level rule, which beats a
 * catch-all; between equally specific rules the first wins. */
export function pinnedFilterNames(
  rules: PinnedFilters[] | undefined,
  level: string | undefined,
  view: string | undefined,
): string[] {
  let best: PinnedFilters | undefined;
  let bestScore = -1;
  for (const rule of rules ?? []) {
    const levels = rule.levels ?? [];
    const views = rule.views ?? [];
    if (levels.length > 0 && !(level && levels.includes(level))) continue;
    if (views.length > 0 && !(view && views.includes(view))) continue;
    const score = (views.length > 0 ? 2 : 0) + (levels.length > 0 ? 1 : 0);
    if (score > bestScore) {
      best = rule;
      bestScore = score;
    }
  }
  return best?.filters ?? [];
}

/** What ordering needs of a sidebar entry: its key, label, count (undefined
 * while loading, null uncounted) and applied values. */
export interface OrderableEntry {
  key: string;
  label: string;
  count: number | null | undefined;
  chips: readonly unknown[];
}

/** The sidebar's entries in order, as three lists drawn one after the other:
 * `pinned`, in pin order (a pin matches an entry's key or label, in any case;
 * one matching none is skipped), `rest`: the applied ones, then the others by
 * count, most first, the given order breaking ties, and `specialty`, in its
 * pins' order (an entry pinned at the top too stays there). An entry no record
 * has a value for is left out unless it is pinned, specialty or applied: a
 * pinned filter with nothing to pick shows (disabled) in its place. */
export function orderSidebarEntries<T extends OrderableEntry>(
  entries: T[],
  pinned: string[],
  specialty: string[] = [],
): { pinned: T[]; rest: T[]; specialty: T[] } {
  const indexOf = (names: string[]) => {
    const pins = names.map((name) => name.trim().toLowerCase());
    return (entry: T) => {
      const key = entry.key.toLowerCase();
      const label = entry.label.toLowerCase();
      return pins.findIndex((pin) => pin === key || pin === label);
    };
  };
  const pinOf = indexOf(pinned);
  const specialtyOf = indexOf(specialty);
  const ranked = entries.map((entry, order) => {
    const pin = pinOf(entry);
    return {
      entry,
      order,
      pin,
      special: pin < 0 ? specialtyOf(entry) : -1,
      applied: entry.chips.length > 0,
    };
  });
  return {
    pinned: ranked
      .filter(({ pin }) => pin >= 0)
      .sort((a, b) => a.pin - b.pin || a.order - b.order)
      .map(({ entry }) => entry),
    specialty: ranked
      .filter(({ special }) => special >= 0)
      .sort((a, b) => a.special - b.special || a.order - b.order)
      .map(({ entry }) => entry),
    rest: ranked
      .filter(
        ({ entry, pin, special, applied }) =>
          pin < 0 && special < 0 && (applied || entry.count !== 0),
      )
      .sort(
        (a, b) =>
          Number(b.applied) - Number(a.applied) ||
          (b.entry.count ?? -1) - (a.entry.count ?? -1) ||
          a.order - b.order,
      )
      .map(({ entry }) => entry),
  };
}
