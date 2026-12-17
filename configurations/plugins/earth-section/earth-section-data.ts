// The earth-section plugin's data: its options, the tree from
// GET /plugins/earth-section, and the node paths ("Earth > Solid Earth >
// Core") its picks and counts are keyed by.
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { NodeConfig } from "@/lib/types";

export interface EarthSectionOptions {
  column: string;
  label: string;
  levels: string[];
  /** Drawn region -> the path of the node it stands for. */
  regions: Record<string, string>;
  shortcuts: string[];
  separator: string;
}

export function earthSectionOptions(config: NodeConfig): EarthSectionOptions {
  const raw = (config.plugins["earth-section"] ?? {}) as Record<string, unknown>;
  const regions =
    raw.regions && typeof raw.regions === "object"
      ? Object.fromEntries(
          Object.entries(raw.regions as Record<string, unknown>).map(([k, v]) => [k, String(v)]),
        )
      : {};
  return {
    column: typeof raw.column === "string" ? raw.column : "hierarchy_path",
    label: typeof raw.label === "string" ? raw.label : "Reservoir",
    levels: Array.isArray(raw.levels) ? raw.levels.map(String) : [],
    regions,
    shortcuts: Array.isArray(raw.shortcuts) ? raw.shortcuts.map(String) : [],
    separator: typeof raw.separator === "string" ? raw.separator : " > ",
  };
}

/** A node of the file as served. */
interface RawNode {
  name: string;
  ids?: (number | string)[];
  children?: RawNode[];
}

/** A node with its path, its parent and how many contributions sit at or below it. */
export interface TreeNode {
  name: string;
  path: string;
  depth: number;
  parent?: TreeNode;
  children: TreeNode[];
  /** Contributions placed here (the file's `ids`). */
  own: number;
  /** Contributions placed here or below. */
  total: number;
}

export interface Tree {
  roots: TreeNode[];
  byPath: Map<string, TreeNode>;
  /** Names used by more than one node (a chip then names the parent too). */
  repeated: Set<string>;
}

function buildTree(raw: RawNode[], separator: string): Tree {
  const byPath = new Map<string, TreeNode>();
  const seen = new Map<string, number>();
  const make = (item: RawNode, parent: TreeNode | undefined): TreeNode => {
    const path = parent ? `${parent.path}${separator}${item.name}` : item.name;
    const node: TreeNode = {
      name: item.name,
      path,
      depth: parent ? parent.depth + 1 : 0,
      parent,
      children: [],
      own: item.ids?.length ?? 0,
      total: 0,
    };
    byPath.set(path, node);
    seen.set(item.name, (seen.get(item.name) ?? 0) + 1);
    node.children = (item.children ?? []).map((child) => make(child, node));
    node.total = node.own + node.children.reduce((sum, c) => sum + c.total, 0);
    return node;
  };
  const roots = raw.map((item) => make(item, undefined));
  const repeated = new Set([...seen].filter(([, n]) => n > 1).map(([name]) => name));
  return { roots, byPath, repeated };
}

/** The tree (GET /plugins/earth-section), fetched once per node. */
export function useTree(separator: string, enabled: boolean) {
  return useQuery({
    queryKey: ["plugin", "earth-section", "tree"],
    queryFn: async () => {
      const data = await api<{ separator: string; tree: RawNode[] }>("/plugins/earth-section");
      return buildTree(data.tree, data.separator || separator);
    },
    enabled,
    staleTime: Number.POSITIVE_INFINITY,
  });
}

/** A path's last name, or "parent › name" when the name is not unique. */
export function shortName(path: string, separator: string, tree?: Tree): string {
  const names = path.split(separator);
  const name = names[names.length - 1];
  if (names.length > 1 && (!tree || tree.repeated.has(name)))
    return `${names[names.length - 2]} › ${name}`;
  return name;
}
