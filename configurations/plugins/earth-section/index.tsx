// The earth-section plugin's UI: a sidebar filter whose modal draws the top
// half of the Earth in cross-section (earth-section-drawing.tsx). A region
// shows its node of the tree, with everything below it, in the list beside
// the drawing; ticking a node picks it. Picks are `<column>:"<path>"` query
// tokens, OR'd; a record's doc holds its node's path and every ancestor's
// (plugin.py), so a pick matches the node and all below it.
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { type FilterChip, FilterEntry } from "@/components/search-filters";
import { Button } from "@/components/ui/button";
import { Modal } from "@/components/ui/modal";
import { Spinner } from "@/components/ui/spinner";
import { api } from "@/lib/api";
import { useTheme } from "@/lib/theme";
import type { SearchPage } from "@/lib/types";
import { abbreviateNumber, buildQuery, cx, parseQueryTokens, queryWithout } from "@/lib/utils";
import type { PluginFilterContext, PluginModule } from "@/plugins";
import {
  type EarthSectionOptions,
  earthSectionOptions,
  shortName,
  type Tree,
  type TreeNode,
  useTree,
} from "./earth-section-data";
import { EarthSectionDrawing } from "./earth-section-drawing";

/** Facet buckets to ask for (the API's most): every node of a tree of ~1,200. */
const FACET_SIZE = 2000;

/** Each path's count in the search without the filter's own picks. */
function usePathCounts(ctx: PluginFilterContext, column: string, enabled: boolean) {
  const params = ctx.paramsFor(queryWithout(ctx.q, [column]));
  const buckets = useQuery({
    queryKey: ["earth-section", ctx.table, column, params],
    queryFn: () =>
      api<SearchPage>(`/search/${ctx.table}`, {
        params: { ...params, size: 1, facet: [column], facet_size: FACET_SIZE, totals: true },
      }),
    enabled,
    staleTime: 60_000,
  });
  const counts = useMemo(() => {
    const out = new Map<string, number>();
    for (const bucket of buckets.data?.aggregations?.[column] ?? []) {
      const n = (ctx.count?.(bucket) ?? bucket.doc_count) || 0;
      if (n > 0) out.set(bucket.key, n);
    }
    return out;
  }, [buckets.data, column, ctx.count]);
  return { counts, loading: enabled && buckets.isPending, error: buckets.isError };
}

function EarthSectionFilter({
  ctx,
  options,
}: {
  ctx: PluginFilterContext;
  options: EarthSectionOptions;
}) {
  const { column, label, separator } = options;
  const [open, setOpen] = useState(false);
  const picked = parseQueryTokens(ctx.q)
    .tokens.filter(([field]) => field === column)
    .map(([, value]) => value);
  const active = open || picked.length > 0;
  const tree = useTree(separator, active);
  const { counts, loading, error } = usePathCounts(ctx, column, active);

  const chips: FilterChip[] = picked.map((path) => {
    const n = counts.get(path);
    return {
      key: path,
      label: (
        <>
          {shortName(path, separator, tree.data)}
          {n !== undefined && <span className="ml-1 font-normal">{abbreviateNumber(n)}</span>}
        </>
      ),
      title: path,
      onRemove: () => {
        const { tokens, freeText } = parseQueryTokens(ctx.q);
        ctx.setQuery(
          buildQuery(
            freeText,
            tokens.filter(([field, v]) => field !== column || v !== path),
          ),
        );
      },
    };
  });

  return (
    <>
      <FilterEntry
        label={label}
        count={"filterCount" in ctx ? ctx.filterCount : null}
        chips={chips}
        onOpen={() => setOpen(true)}
      />
      {open && (
        <EarthSectionModal
          options={options}
          ctx={ctx}
          picked={picked}
          tree={tree.data}
          counts={counts}
          loading={loading || tree.isPending}
          error={error || tree.isError}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}

function EarthSectionModal({
  options,
  ctx,
  picked,
  tree,
  counts,
  loading,
  error,
  onClose,
}: {
  options: EarthSectionOptions;
  ctx: PluginFilterContext;
  picked: string[];
  tree?: Tree;
  counts: Map<string, number>;
  loading: boolean;
  error: boolean;
  onClose: () => void;
}) {
  const { column, label, separator, regions, shortcuts } = options;
  const { theme } = useTheme();
  const [draft, setDraft] = useState<Set<string>>(() => new Set(picked));
  const [focused, setFocused] = useState<string | undefined>();
  const [hovered, setHovered] = useState<string | undefined>();
  const changed = draft.size !== picked.length || picked.some((p) => !draft.has(p));

  /** A node picked itself, or through an ancestor. */
  const pickedAbove = (node: TreeNode): string | undefined => {
    for (let at = node.parent; at; at = at.parent) if (draft.has(at.path)) return at.path;
    return undefined;
  };
  const toggle = (node: TreeNode) => {
    const next = new Set(draft);
    if (next.has(node.path)) next.delete(node.path);
    else {
      // A pick covers everything below it: drop the picks it now holds.
      for (const path of next) if (path.startsWith(`${node.path}${separator}`)) next.delete(path);
      next.add(node.path);
    }
    setDraft(next);
  };
  const apply = () => {
    const { tokens, freeText } = parseQueryTokens(queryWithout(ctx.q, [column]));
    for (const path of draft) tokens.push([column, path]);
    ctx.setQuery(buildQuery(freeText, tokens));
    onClose();
  };

  const nameOf = (path: string) => tree?.byPath.get(path)?.name ?? path.split(separator).pop();
  const countOf = (path: string) => (loading ? undefined : (counts.get(path) ?? 0));
  const status = hovered ?? focused;

  return (
    <Modal
      open
      full
      onClose={onClose}
      title={label}
      footer={
        <>
          <Button
            variant="ghost"
            className="mr-auto"
            onClick={() => setDraft(new Set())}
            disabled={draft.size === 0}
          >
            Clear
          </Button>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={apply} disabled={!changed}>
            Apply
          </Button>
        </>
      }
    >
      <div className="flex min-h-[60vh] flex-col gap-3 text-[13px] text-ink">
        <p className="text-ink-muted">
          Click a part of the Earth to list its {label.toLowerCase()} hierarchy beside it, then tick
          any to show the records at or below it; each count is the records in the search.
          {draft.size > 0 && (
            <span className="ml-1 font-bold text-node-ink">{draft.size} picked.</span>
          )}
        </p>
        {error ? (
          <p className="text-red-700">The {label.toLowerCase()} hierarchy could not be loaded.</p>
        ) : loading || !tree ? (
          <div className="flex grow items-center justify-center">
            <Spinner className="h-6 w-6" label="Counting…" />
          </div>
        ) : (
          <div className="flex min-h-0 grow flex-col gap-4 xl:flex-row">
            <div className="min-w-0 xl:w-[64%]">
              <EarthSectionDrawing
                theme={theme}
                regions={regions}
                nameOf={(path) => nameOf(path) ?? path}
                countOf={countOf}
                picked={draft}
                focused={focused}
                hovered={hovered}
                onHover={setHovered}
                onSelect={setFocused}
              />
              <p className="mt-1 min-h-[1.5em] text-center text-ink-muted" aria-live="polite">
                {status ? (
                  <>
                    <span className="font-bold text-ink">{status}</span>
                    {" — "}
                    {(countOf(status) ?? 0).toLocaleString()} in the search
                  </>
                ) : (
                  "Hover over a region to name it; click it to list what it holds."
                )}
              </p>
              {shortcuts.length > 0 && (
                <div className="mt-2 flex flex-wrap items-center justify-center gap-1.5">
                  <span className="text-ink-muted">Beyond the drawing:</span>
                  {shortcuts.map((path) => (
                    <button
                      key={path}
                      type="button"
                      onClick={() => setFocused(path)}
                      className={cx(
                        "rounded-sm border px-2 py-0.5",
                        focused === path
                          ? "border-node bg-node text-white"
                          : draft.has(path)
                            ? "border-node text-node-ink"
                            : "border-gray-300 hover:border-node",
                      )}
                    >
                      {shortName(path, separator, tree)}
                      <span className="ml-1 opacity-75">
                        {abbreviateNumber(countOf(path) ?? 0)}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            <NodePanel
              tree={tree}
              focused={focused}
              onFocus={setFocused}
              countOf={countOf}
              draft={draft}
              pickedAbove={pickedAbove}
              toggle={toggle}
            />
          </div>
        )}
      </div>
    </Modal>
  );
}

/** The focused node (or the whole tree) as an expandable list of checkboxes. */
function NodePanel({
  tree,
  focused,
  onFocus,
  countOf,
  draft,
  pickedAbove,
  toggle,
}: {
  tree: Tree;
  focused?: string;
  onFocus: (path: string | undefined) => void;
  countOf: (path: string) => number | undefined;
  draft: Set<string>;
  pickedAbove: (node: TreeNode) => string | undefined;
  toggle: (node: TreeNode) => void;
}) {
  const node = focused ? tree.byPath.get(focused) : undefined;
  const crumbs: TreeNode[] = [];
  for (let at = node?.parent; at; at = at.parent) crumbs.unshift(at);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const flip = (path: string) => {
    const next = new Set(expanded);
    if (next.has(path)) next.delete(path);
    else next.add(path);
    setExpanded(next);
  };

  const row = (item: TreeNode, depth: number, header = false) => {
    const n = countOf(item.path) ?? 0;
    const own = draft.has(item.path);
    const above = pickedAbove(item);
    const open = header || expanded.has(item.path);
    return (
      <li key={item.path}>
        <div
          className={cx(
            "flex items-center gap-1.5 rounded-sm py-0.5 pr-1",
            header ? "border-b border-gray-200 pb-1.5 font-bold" : "hover:bg-gray-50",
          )}
          style={{ paddingLeft: header ? 0 : `${depth * 1.1}rem` }}
        >
          {!header &&
            (item.children.length > 0 ? (
              <button
                type="button"
                onClick={() => flip(item.path)}
                aria-expanded={open}
                aria-label={`${open ? "Collapse" : "Expand"} ${item.name}`}
                className="w-4 shrink-0 text-ink-muted hover:text-node-ink"
              >
                {open ? "▾" : "▸"}
              </button>
            ) : (
              <span className="w-4 shrink-0" />
            ))}
          <label
            className={cx(
              "flex min-w-0 grow items-center gap-1.5",
              n === 0 && !own && !above ? "text-ink-faint" : "cursor-pointer",
            )}
            title={above ? `Picked with ${above}` : item.path}
          >
            <input
              type="checkbox"
              checked={own || above !== undefined}
              disabled={above !== undefined || (n === 0 && !own)}
              onChange={() => toggle(item)}
            />
            <span className="truncate">{item.name}</span>
          </label>
          {!header && item.children.length > 0 && (
            <button
              type="button"
              onClick={() => onFocus(item.path)}
              className="shrink-0 text-[12px] text-ink-muted hover:text-node-ink"
              title={`Show ${item.name} on its own`}
            >
              ›
            </button>
          )}
          <span
            className={cx("shrink-0 tabular-nums", n === 0 ? "text-ink-faint" : "text-ink-muted")}
          >
            {abbreviateNumber(n)}
          </span>
        </div>
        {open && item.children.length > 0 && (
          <ul>{item.children.map((child) => row(child, header ? 0 : depth + 1))}</ul>
        )}
      </li>
    );
  };

  return (
    <section
      className="flex min-h-0 flex-col rounded-sm border border-gray-300 bg-surface xl:w-[36%]"
      aria-label="Hierarchy"
    >
      <header className="flex flex-wrap items-center gap-x-1 border-b border-gray-200 px-3 py-2 text-[12px] text-ink-muted">
        <button
          type="button"
          onClick={() => onFocus(undefined)}
          className={cx("hover:text-node-ink", !node && "font-bold text-ink")}
        >
          All
        </button>
        {crumbs.map((crumb) => (
          <span key={crumb.path} className="flex items-center gap-x-1">
            <span aria-hidden="true">›</span>
            <button
              type="button"
              onClick={() => onFocus(crumb.path)}
              className="hover:text-node-ink"
            >
              {crumb.name}
            </button>
          </span>
        ))}
        {node && (
          <span className="flex items-center gap-x-1">
            <span aria-hidden="true">›</span>
            <span className="font-bold text-ink">{node.name}</span>
          </span>
        )}
      </header>
      <ul className="max-h-[62vh] min-h-[12rem] overflow-y-auto px-3 py-2">
        {node ? row(node, 0, true) : tree.roots.map((root) => row(root, 0))}
      </ul>
      {node && node.children.length === 0 && (
        <p className="px-3 pb-2 text-[12px] text-ink-muted">
          Nothing below {node.name} in the hierarchy.
        </p>
      )}
    </section>
  );
}

const plugin: PluginModule = {
  sidebarFilters: (levelName, _subTabName, config) => {
    if (!config.plugins["earth-section"]) return [];
    const options = earthSectionOptions(config);
    if (options.levels.length > 0 && !options.levels.includes(levelName)) return [];
    return [
      {
        key: "earth-section",
        label: options.label,
        fields: [options.column],
        render: (ctx) => <EarthSectionFilter ctx={ctx} options={options} />,
      },
    ];
  },
};

export default plugin;
