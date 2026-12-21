import { useQuery } from "@tanstack/react-query";
import { useRouterState } from "@tanstack/react-router";
import { api } from "./api";
import { BASE_PATH, BUILD_BASE, NODES, PORTAL, siteUrl } from "./base";
import { useNodeConfig } from "./config";
import { byContributions } from "./portal-order";
import { showsPortalIdentity } from "./portal-paths";
import type { LogoStyle } from "./types";

/** EarthRef portal registry rendered in the fixed top portal bar: EarthRef.org
 * first, the rest in its repository menu (usePortalEntries), with every node
 * the API serves that is not listed here. */
export interface Portal {
  label: string;
  url: string;
  color: string;
  /** A FIESTA page standing in for the portal (routes/portal-pages.tsx),
   * served at the portal (portalPageUrl). */
  path?: "/References" | "/Users";
}

export const PORTALS: Portal[] = [
  { label: "EarthRef.org", url: "https://earthref.org/", color: "#006600" },
  { label: "MagIC", url: "https://earthref.org/MagIC", color: "#800080" },
  { label: "KdD", url: "https://earthref.org/KdD", color: "#bb4b1c" },
  { label: "CDR", url: "https://earthref.org/CDR", color: "#e09f00" },
  { label: "KArAr", url: "https://earthref.org/KArAr", color: "#3030bb" },
  { label: "OSU-MGR", url: "https://osu-mgr.org", color: "#D73F09" },
  { label: "GERM", url: "https://earthref.org/GERM/", color: "#bb4b1c" },
  { label: "SBN", url: "https://earthref.org/SBN/", color: "#005b87" },
  { label: "FeMO", url: "https://earthref.org/FeMO/", color: "#9f0202" },
  { label: "SCC", url: "https://earthref.org/SCC/", color: "#8b216a" },
  { label: "ERESE", url: "https://earthref.org/ERESE/", color: "#3030bb" },
  { label: "ERDA", url: "https://earthref.org/ERDA/", color: "#006600" },
  { label: "References", url: "https://earthref.org/ERR/", color: "#006600", path: "/References" },
  { label: "Users", url: "https://earthref.org/ERML/", color: "#006600", path: "/Users" },
];

/** The EarthRef.org entry: the FIESTA portal home stands in for it. */
export const EARTHREF: Portal = PORTALS[0] as Portal;

/** The FIESTA blue (the fireworks logo's, public/FIESTA.png): the portal
 * bar's FIESTA entry. */
export const FIESTA_BLUE = "#0467d3";

/** Identity of the FIESTA portal home (base.ts PORTAL), in EarthRef.org green. */
export const FIESTA_PORTAL = {
  key: "FIESTA",
  title: "FIESTA",
  subtitle: "Framework for Integrated Earth Science and Technology Applications",
  color: EARTHREF.color,
};

/**
 * The current page shows the FIESTA identity (FIESTA_PORTAL: header, theme
 * color, favicon; no node menu): the portal home, and References, Users and
 * Admin wherever they are served. Follows the route, not the load-time PORTAL: in a
 * per-node build (dev.earthref.org/MagIC/references) those pages live under
 * the node's base path, where PORTAL is false, and the router can move between
 * them and the node's pages without a reload (portal-paths.ts).
 */
export function usePortalIdentity(): boolean {
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  return showsPortalIdentity(PORTAL, pathname);
}

// Hosts the production URLs above live on: a page served from one of them
// links every portal to production.
const productionHosts = new Set(PORTALS.map((portal) => new URL(portal.url).hostname));

// Where this deployment serves its nodes, each under /<Key>/: the build base
// in the multi-node layout (http://localhost:8080/MagIC/), the parent of the
// node's own prefix with one build per node (dev.earthref.org/MagIC/). A
// build at "/" on a hostname of its own has no siblings on this origin.
const siblingBase: string | null = NODES.length
  ? BUILD_BASE
  : BASE_PATH === "/"
    ? null
    : BASE_PATH.replace(/[^/]+\/$/, "");

/**
 * Where a FIESTA page (References, Users, Admin: portal-paths.ts) lives: the
 * portal at the root of this origin, wherever the link is shown. The
 * multi-node layout serves it at the build base (http://localhost:8080/admin);
 * with one build per node, a FIESTA build at the parent of the node prefixes
 * does (dev.earthref.org/admin). null: this app is the portal (base.ts PORTAL)
 * or a build at "/" with no other nodes on its origin -- link with the router.
 */
export function portalPageUrl(path: string): string | null {
  if (PORTAL || siblingBase === null) return null;
  return `${siblingBase}${path.replace(/^\//, "")}`;
}

/**
 * Where a node's own page ("/Admin") lives on this origin: under its /<Key>/
 * prefix beside this app (http://localhost:8080/CDR/Admin,
 * dev.earthref.org/CDR/Admin). null: this origin serves no other nodes.
 */
export function nodePageUrl(key: string, path: string): string | null {
  return siblingBase === null ? null : `${siblingBase}${key}${path}`;
}

/**
 * The URL a portal links to (EarthRef.org: always the production site; the
 * FIESTA portal home is fiestaHomeUrl). Off the production hosts (a local stack, the dev
 * server), a node this deployment also serves -- listed in fiesta-env.js for
 * the multi-node layout, else the API's `deployment_nodes` -- links to its
 * instance next to this one; everything else keeps its production URL.
 */
export function portalUrl(portal: Portal, deploymentNodes: string[] = []): string {
  // References and Users are FIESTA pages at the portal wherever FIESTA serves
  // them; production keeps the legacy ones until the cutover.
  if (portal.path && !productionHosts.has(location.hostname)) {
    return portalPageUrl(portal.path) ?? siteUrl(portal.path);
  }
  if (siblingBase === null || productionHosts.has(location.hostname)) return portal.url;
  const slug = portal.label.toLowerCase();
  const served = NODES.length ? NODES : deploymentNodes.map((key) => key.toLowerCase());
  return served.includes(slug) ? `${siblingBase}${portal.label}/` : portal.url;
}

/**
 * The FIESTA portal home the bar's FIESTA entry links to: the build base in
 * the multi-node layout, the root of this origin with one build per node
 * (dev.earthref.org/), else EarthRef.org (production until the cutover).
 */
export function fiestaHomeUrl(): string {
  if (NODES.length) return BUILD_BASE;
  return portalPageUrl("/") ?? EARTHREF.url;
}

/** The References or Users page being shown, if any. */
function portalPage(pathname: string): Portal | undefined {
  return PORTALS.find(
    (entry) => entry.path && (pathname === entry.path || pathname.startsWith(`${entry.path}/`)),
  );
}

/** The bar's FIESTA entry is highlighted: the portal's own pages (its home,
 * Admin), not References or Users, which have entries of their own. */
export function isFiestaActive(pathname: string): boolean {
  return PORTAL && !portalPage(pathname);
}

/** The portal the bar highlights: the References or Users page being shown,
 * else the node `nodeKey` (on the portal home, FIESTA: isFiestaActive). */
export function isActivePortal(portal: Portal, pathname: string, nodeKey?: string): boolean {
  const page = portalPage(pathname);
  if (page) return portal === page;
  return !PORTAL && portal.label === nodeKey;
}

/** `/v2/portal/nodes` (routers/portal.py): a node the API serves a web app for. */
export interface PortalNode {
  slug: string;
  key: string;
  title: string;
  color: string;
  logo_svg: string | null;
  logo_style: LogoStyle;
  logo_label: string | null;
  url: string;
}

/** `/v2/portal/stats` per node (routers/portal.py). */
export interface NodeStatsOut {
  contributions: number;
  contributors: number;
  /** Created or revised in the last six months, private workspace ones included. */
  active: number;
}

/** A repository menu entry: a portal, with its node's tile and its public
 * contribution count when it is a node the API serves. */
export interface PortalEntry extends Portal {
  node?: PortalNode;
  contributions?: number;
}

/** Shared with the portal home's node cards (routes/portal-home.tsx). */
export const portalStatsQuery = {
  queryKey: ["portal", "stats"] as const,
  queryFn: () => api<{ nodes: Record<string, NodeStatsOut> }>("/v2/portal/stats"),
  staleTime: 60_000,
};

/**
 * Every portal but EarthRef.org for the bar's repository menu: the PORTALS
 * entries, then any node the API serves that PORTALS lacks, leaving out the
 * nodes production does not serve a web app for (`hidden_nodes`), sorted by
 * public contributions (most first) with the uncounted entries after them in
 * that order (lib/portal-order.ts).
 */
export function usePortalEntries(): PortalEntry[] {
  const { data: config } = useNodeConfig();
  const nodes = useQuery({
    queryKey: ["portal", "nodes"],
    queryFn: () => api<{ nodes: PortalNode[] }>("/v2/portal/nodes"),
    staleTime: Number.POSITIVE_INFINITY,
  });
  const stats = useQuery(portalStatsQuery);
  const hidden = new Set(config?.hidden_nodes ?? []);
  const served = nodes.data?.nodes ?? [];
  const nodeOf = (label: string) =>
    served.find((node) => node.key.toLowerCase() === label.toLowerCase());
  const listed: PortalEntry[] = PORTALS.filter((portal) => portal !== EARTHREF).map((portal) => {
    const node = nodeOf(portal.label);
    return node ? { ...portal, color: node.color, node } : portal;
  });
  const extra: PortalEntry[] = served
    .filter(
      (node) => !PORTALS.some((portal) => portal.label.toLowerCase() === node.key.toLowerCase()),
    )
    .map((node) => ({ label: node.key, url: node.url, color: node.color, node }));
  const entries = [...listed, ...extra]
    .filter((entry) => !hidden.has(entry.label))
    .map((entry) => {
      const contributions = entry.node && stats.data?.nodes[entry.node.slug]?.contributions;
      return contributions === undefined ? entry : { ...entry, contributions };
    });
  return byContributions(entries, (entry) => entry.contributions);
}
