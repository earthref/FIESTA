// Admin settings API (/v2/admin/..., see docs/api.md "Admin"). Super admins
// (`is_admin`) manage accounts and every node; node admins (`admin_nodes`)
// edit and publish their nodes' configuration and manage their admins.

import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import { useAuth } from "./auth";
import type { GridCellKind, GridShow, LogoStyle, UserOut } from "./types";

export function isAnyAdmin(user: UserOut | null): boolean {
  return !!user && (user.is_admin || user.admin_nodes.length > 0);
}

/** Mirrors the backend's `user.is_node_admin(slug)`. */
export function isNodeAdmin(user: UserOut | null, slug: string | undefined): boolean {
  return !!user && !!slug && (user.is_admin || user.admin_nodes.includes(slug));
}

export interface AdminConfig {
  editing: boolean;
  publish_to: "none" | "files" | "github";
  repository: string | null;
  is_super_admin: boolean;
  admin_nodes: string[];
  /** The nodes this API serves. */
  nodes: { slug: string; key: string; color: string }[];
}

export interface AdminUser {
  id: number;
  email: string;
  name: string;
  handle: string | null;
  orcid: string | null;
  is_admin: boolean;
  admin_nodes: string[];
  created_at: string;
}

export interface NodeRevision {
  id: number;
  number: number;
  state: "draft" | "published" | "superseded" | "discarded";
  source: "ui" | "repo";
  message: string | null;
  lock_version: number;
  tree_hash: string;
  author: string | null;
  created_at: string;
  updated_at: string;
  published_by: string | null;
  published_at: string | null;
  repo_status: "pending" | "written" | "failed" | "skipped" | null;
  repo_ref: string | null;
  repo_error: string | null;
}

export interface AdminNode {
  slug: string;
  key: string;
  title: string | null;
  color: string | null;
  /** The served node tile's drawing (sanitized SVG) and style. */
  logo_svg?: string | null;
  logo_style?: LogoStyle | null;
  served: boolean;
  published: NodeRevision | null;
  draft: NodeRevision | null;
  draft_is_stale: boolean;
  admins: { id: number; name: string; email: string }[];
  revisions?: NodeRevision[];
  /** Every plugin in the code (detail only), for the Plugins tab. */
  plugins?: PluginInfo[];
}

/** A plugin as the code declares it: switched on per node by
 * `features.plugins`, its options (a JSON schema with defaults, from the
 * backend's pydantic Options model) edited under `plugins.<name>`. */
export interface PluginInfo {
  name: string;
  description: string;
  schema: JsonSchema;
  /** The summary grid tiles it adds (FiestaPlugin.grid_tiles); `default`
   * ones show on a level without columns, after Geography. */
  grid_tiles?: { cell: string; label: string; hint: string; default: boolean }[];
}

/** The subset of JSON Schema pydantic v2 emits for an Options model. */
export interface JsonSchema {
  type?: "object" | "array" | "string" | "number" | "integer" | "boolean" | "null";
  title?: string;
  description?: string;
  default?: unknown;
  enum?: unknown[];
  const?: unknown;
  properties?: Record<string, JsonSchema>;
  required?: string[];
  additionalProperties?: JsonSchema | boolean;
  items?: JsonSchema;
  anyOf?: JsonSchema[];
  $ref?: string;
  $defs?: Record<string, JsonSchema>;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
}

export interface FileChange {
  path: string;
  change: "added" | "modified" | "removed";
}

export interface FileList {
  revision: number;
  state: NodeRevision["state"];
  lock_version: number;
  files: { path: string; sha256: string }[];
  changes: FileChange[];
}

export interface FileContent {
  path: string;
  revision: number;
  state: NodeRevision["state"];
  lock_version: number;
  size: number;
  encoding: "utf-8" | "base64";
  content: string;
}

export interface Validation {
  ok: boolean;
  errors: string[];
  protected_changes: string[];
  can_publish: boolean;
  changes: FileChange[];
}

export interface DraftRef {
  revision: number;
  lock_version: number;
}

/** The node YAML, parsed (only the fields the settings form edits are typed). */
export interface NodeSettings {
  node: {
    key: string;
    slug: string;
    title: string;
    subtitle?: string;
    color?: string;
    logo?: string | null;
    logo_style?: LogoStyle;
    logo_label?: string | null;
    links?: { website?: string | null; github_issues?: string | null };
  };
  search: {
    index: string;
    levels: {
      name: string;
      table: string;
      count_field?: string;
      map?: boolean;
      /** The result sub-tab it opens on: Summaries | Data (older YAML: Rows) | Map. */
      default_view?: string | null;
      columns?: SettingsColumn[];
    }[];
    /** The level the quick-launch Map button opens; unset = the first record level with a map. */
    map_level?: string | null;
    /** The quick-launch buttons by name, in order; unset = Map, then every plugin view. */
    quick_launch?: string[] | null;
    /** Filters kept at the top of the sidebar per level and view; unset = none. */
    pinned_filters?: { levels?: string[]; views?: string[]; filters: string[] }[] | null;
    /** Filters in the sidebar's collapsed Specialty Filters group at its foot; unset = none. */
    specialty_filters?: { levels?: string[]; views?: string[]; filters: string[] }[] | null;
    /** Pre-2026-09 shape, still loaded by the API as facet filters. */
    facets?: string[];
    filters?: SettingsFilter[];
  };
  storage: { bucket: string };
  data_model: { versions: string[]; latest: string; dir: string };
  vocabularies: { controlled: string; suggested?: string | null };
  hierarchy: string[];
  doi?: { prefix?: string | null };
  pages?: SettingsPage[];
  features?: { plugins?: string[] };
  /** Whether production serves the node's API and web app (both default on). */
  publish?: { api?: boolean; web?: boolean };
  /** The node's data source and its scheduled sync (docs/data-sources.md). */
  legacy?: { kind?: string; source_id?: string; sync?: { enabled?: boolean; cron?: string } };
  /** Per-plugin options, keyed by plugin name. */
  plugins?: Record<string, Record<string, unknown>>;
  [key: string]: unknown;
}

/** A `search.filters` entry as written in the YAML (unset fields absent). */
export interface SettingsFilter {
  type: "facet" | "range" | "bbox" | "numeric" | "text" | "exists";
  field?: string;
  label?: string;
  levels?: string[];
  views?: string[];
  unit?: string;
  scale?: number;
  min?: number;
  max?: number;
}

/** One line of a fields tile as written in the YAML (GridLine). */
export interface SettingsLine {
  column: string;
  label?: string;
  unit?: string;
  scale?: number;
}

/** A `search.levels[].columns` entry (a summary grid column) as written in the
 * YAML; unset fields take the tile's defaults (fiesta.search.grid). */
export interface SettingsColumn {
  cell?: GridCellKind;
  column?: string;
  /** A fields tile's lines: a column's name, or {column, label?, unit?, scale?}. */
  columns?: (string | SettingsLine)[];
  subtitle_column?: string;
  show?: GridShow;
  label?: string;
  width?: number;
  format?: "bytes";
  sortable?: boolean;
  filterable?: boolean;
  sort_field?: string;
  numeric?: boolean;
  filter_fields?: string[];
  facets?: string[];
}

/** A `pages` entry as written in the YAML. */
export interface SettingsPage {
  slug: string;
  title: string;
  menu?: "left" | "right" | "hidden";
  icon?: string;
}

/** The filters a node YAML defines, whichever shape it uses. */
export function settingsFilters(search: NodeSettings["search"]): SettingsFilter[] {
  const filters = search.filters ?? [];
  const have = new Set(filters.filter((f) => f.type === "facet").map((f) => f.field));
  return [
    ...filters,
    ...(search.facets ?? [])
      .filter((field) => !have.has(field))
      .map((field): SettingsFilter => ({ type: "facet", field })),
  ];
}

export interface SettingsOp {
  path: (string | number)[];
  value: unknown;
}

export const adminKeys = {
  config: ["admin", "config"] as const,
  nodes: ["admin", "nodes"] as const,
  node: (slug: string) => ["admin", "node", slug] as const,
  users: ["admin", "users"] as const,
};

export function useAdminConfig() {
  const { user } = useAuth();
  return useQuery({
    queryKey: [...adminKeys.config, user?.id],
    queryFn: () => api<AdminConfig>("/v2/admin/config"),
    enabled: isAnyAdmin(user),
  });
}

export function useAdminNode(slug: string) {
  return useQuery({
    queryKey: adminKeys.node(slug),
    queryFn: () => api<AdminNode>(`/v2/admin/nodes/${slug}`),
  });
}

/** The lock to send with an edit of content loaded from `loaded`: the draft's
 * version when it came from the draft (so a concurrent edit is refused), none
 * when it came from the published revision (the edit opens the draft). */
export function lockOf(loaded: { state: NodeRevision["state"]; lock_version: number } | undefined) {
  return loaded?.state === "draft" ? loaded.lock_version : null;
}

export function useNodeSettings(slug: string, rev = "current") {
  return useQuery({
    queryKey: [...adminKeys.node(slug), "settings", rev],
    queryFn: () =>
      api<{
        revision: number;
        state: NodeRevision["state"];
        lock_version: number;
        settings: NodeSettings;
      }>(`/v2/admin/nodes/${slug}/settings`, { params: { rev } }),
  });
}

export function readFile(slug: string, path: string, rev = "current") {
  return api<FileContent>(`/v2/admin/nodes/${slug}/file`, { params: { path, rev } });
}

export function putFile(
  slug: string,
  path: string,
  content: string,
  lockVersion: number | null,
  encoding: "utf-8" | "base64" = "utf-8",
) {
  return api<DraftRef>(`/v2/admin/nodes/${slug}/draft/file`, {
    method: "PUT",
    json: { path, content, encoding, lock_version: lockVersion },
  });
}

/** Upload the node logo: sanitized into <slug>/assets/logo.svg, node.logo pointed at it. */
export function putLogo(slug: string, content: string, lockVersion: number | null) {
  return api<DraftRef>(`/v2/admin/nodes/${slug}/draft/logo`, {
    method: "PUT",
    json: { content, lock_version: lockVersion },
  });
}

export function patchSettings(slug: string, ops: SettingsOp[], lockVersion: number | null) {
  return api<DraftRef>(`/v2/admin/nodes/${slug}/draft/settings`, {
    method: "PATCH",
    json: { ops, lock_version: lockVersion },
  });
}

/** Serialize JSON the way the file already is (legacy data models use a
 * one-space indent and a trailing newline), so git diffs stay small. */
export function formatJsonLike(original: string, value: unknown): string {
  const indent = original.match(/^\{\n( +)"/)?.[1].length ?? 1;
  return `${JSON.stringify(value, null, indent)}${original.endsWith("\n") ? "\n" : ""}`;
}

export function formatDate(value: string | null): string {
  return value ? new Date(value).toLocaleString() : "";
}
