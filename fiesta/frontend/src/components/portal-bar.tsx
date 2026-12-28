import { Link, useRouterState } from "@tanstack/react-router";
import { type CSSProperties, useEffect, useRef, useState } from "react";
import { useAuth } from "../lib/auth";
import { PORTAL } from "../lib/base";
import { inkColor, useNodeConfig } from "../lib/config";
import {
  EARTHREF,
  FIESTA_BLUE,
  FIESTA_PORTAL,
  fiestaHomeUrl,
  isActivePortal,
  isFiestaActive,
  usePortalEntries,
  usePortalIdentity,
} from "../lib/portals";
import { useTheme } from "../lib/theme";
import { useLoginModal } from "./login-modal";
import { MobileDrawer } from "./mobile-drawer";
import { PortalSelect } from "./portal-select";
import { Icon } from "./ui/icon";
import { UserMenu } from "./user-menu";

/**
 * Legacy `ui top fixed secondary pointing menu top-menu` (layout.jsx:89-160,
 * measured): 40px tall, bg #F8F8F8, 2px bottom border; every item 14px/400,
 * padding .857em 1.143em, line-height 1em, rgba(0,0,0,.87), aligned to the
 * bottom edge with a 2px transparent border. The active portal is node-colored
 * with a node-colored border. A sidebar (hamburger) item comes first below
 * 1024px; wide screens show the full portal bar instead, so it is hidden there.
 *
 * FIESTA deviation (2026-12-15, Anthony Koppers): the wide bar is EarthRef.org
 * (green), FIESTA (the FIESTA blue, its portal home), then one repository
 * menu over every node and portal (components/portal-select.tsx) instead of
 * a link per portal.
 */
const itemClass =
  "flex items-center self-end whitespace-nowrap text-ink " +
  "hover:bg-shade/5 hover:text-ink-strong focus-visible:outline-hidden " +
  "focus-visible:ring-2 focus-visible:ring-node";

const itemStyle: CSSProperties = {
  padding: "0.85714286em 1.14285714em",
  lineHeight: "1em",
  margin: "0 0 -2px",
  borderBottom: "2px solid transparent",
};

/** Fixed thin EarthRef portal bar across the very top of every page. */
export function PortalBar() {
  const { data: nodeConfig } = useNodeConfig();
  // The portal's pages (its home, References, Users) are no node's: the bar
  // names FIESTA and highlights EarthRef.org or the page instead.
  const portal = usePortalIdentity();
  const config = portal ? undefined : nodeConfig;
  // Nodes whose web app production does not serve are left out (node YAML
  // `publish.web`); the rest by public contributions, most first.
  const entries = usePortalEntries();
  const { user } = useAuth();
  const { openLogin } = useLoginModal();
  const { theme, toggle: toggleTheme } = useTheme();

  const [drawerOpen, setDrawerOpen] = useState(false);
  const hamburgerRef = useRef<HTMLButtonElement>(null);
  const pathname = useRouterState({ select: (state) => state.location.pathname });

  // Close the drawer on navigation.
  // biome-ignore lint/correctness/useExhaustiveDependencies: intentionally keyed on route change only
  useEffect(() => {
    setDrawerOpen(false);
  }, [pathname]);

  return (
    <div
      data-portal-bar=""
      className="fixed inset-x-0 top-0 z-40 bg-bar"
      style={{ borderBottom: "2px solid var(--er-line)", minHeight: 40 }}
    >
      <div className="flex items-stretch" style={{ minHeight: 38 }}>
        {/* Sidebar button (legacy `a.item.sidebar-button` with `i.sidebar.icon`), narrow only */}
        <button
          ref={hamburgerRef}
          type="button"
          aria-label="Open menu"
          aria-expanded={drawerOpen}
          onClick={() => setDrawerOpen(true)}
          className={`${itemClass} lg:hidden`}
          style={itemStyle}
        >
          <Icon name="sidebar" style={{ width: "1.18em", height: "1em", marginRight: 5 }} />
        </button>
        {/* Narrow (<1024px): active portal label next to the sidebar button */}
        {portal && !PORTAL ? (
          // References or Users under a node: FIESTA's home is the EarthRef entry.
          <a
            href={fiestaHomeUrl()}
            className={`${itemClass} font-bold lg:hidden`}
            style={{ ...itemStyle, color: inkColor(FIESTA_BLUE) }}
          >
            {FIESTA_PORTAL.key}
          </a>
        ) : (
          <Link
            to="/"
            className={`${itemClass} font-bold lg:hidden`}
            style={{ ...itemStyle, color: inkColor(config?.color ?? FIESTA_BLUE) }}
          >
            {(config ?? FIESTA_PORTAL).key}
          </Link>
        )}

        {/* Wide (≥1024px): EarthRef.org, FIESTA, and the repository menu */}
        <nav aria-label="EarthRef portals" className="hidden items-stretch lg:flex">
          <a
            href={EARTHREF.url}
            className={itemClass}
            style={{ ...itemStyle, color: inkColor(EARTHREF.color) }}
          >
            {EARTHREF.label}
          </a>
          {isFiestaActive(pathname) ? (
            <Link
              to="/"
              aria-current="page"
              className={itemClass}
              style={{ ...itemStyle, color: inkColor(FIESTA_BLUE), borderBottomColor: FIESTA_BLUE }}
            >
              {FIESTA_PORTAL.key}
            </Link>
          ) : (
            <a
              href={fiestaHomeUrl()}
              className={itemClass}
              style={{ ...itemStyle, color: inkColor(FIESTA_BLUE) }}
            >
              {FIESTA_PORTAL.key}
            </a>
          )}
          <PortalSelect
            entries={entries}
            active={entries.find((entry) => isActivePortal(entry, pathname, config?.key))}
            deploymentNodes={nodeConfig?.deployment_nodes}
            className={itemClass}
            style={itemStyle}
          />
        </nav>

        {/* User / login menu (always visible, right) */}
        <div className="ml-auto flex shrink-0 items-stretch">
          {user ? (
            // Workspace, account, admin, light/dark and log out live in its menu.
            <UserMenu
              user={user}
              config={PORTAL ? undefined : nodeConfig}
              className={itemClass}
              style={itemStyle}
            />
          ) : (
            <>
              <button
                type="button"
                onClick={toggleTheme}
                className={itemClass}
                style={itemStyle}
                aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
                title={theme === "dark" ? "Light mode" : "Dark mode"}
              >
                <Icon name={theme === "dark" ? "sun" : "moon"} />
              </button>
              <button
                type="button"
                onClick={openLogin}
                className={itemClass}
                style={{ ...itemStyle, color: "var(--node-ink)" }}
              >
                <Icon name="user" style={{ marginRight: "0.35714286em" }} />
                <span className="hidden sm:inline">Log In / Register</span>
                <span className="sm:hidden">Log In</span>
              </button>
            </>
          )}
        </div>
      </div>

      <MobileDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        returnFocusRef={hamburgerRef}
      />
    </div>
  );
}
