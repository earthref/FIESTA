// The order of the portal bar's repository menu. No imports: `npm test` loads it in Node.

/**
 * Entries with a contribution count first, most contributions first; then
 * those without one (the legacy EarthRef portals, References, Users, or every
 * entry while the counts load) in their given order. Ties keep their order.
 */
export function byContributions<T>(entries: T[], count: (entry: T) => number | undefined): T[] {
  return entries
    .map((entry, index) => ({ entry, index, n: count(entry) }))
    .sort((a, b) => {
      if (a.n === undefined || b.n === undefined) {
        if (a.n === b.n) return a.index - b.index;
        return a.n === undefined ? 1 : -1;
      }
      return b.n - a.n || a.index - b.index;
    })
    .map(({ entry }) => entry);
}
