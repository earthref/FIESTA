import { Link, useRouterState } from "@tanstack/react-router";
import { useEffect, useRef } from "react";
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
import { type NodeMenuItem, nodeMenuItems } from "./node-menu";
import { PortalEntryLink } from "./portal-select";
import { Icon } from "./ui/icon";

interface MobileDrawerProps {
  open: boolean;
  onClose: () => void;
  /** Focus is restored here when the drawer closes (the hamburger button). */
  returnFocusRef: React.RefObject<HTMLButtonElement | null>;
}

/** Left slide-in navigation drawer for narrow (<1024px) viewports. */
export function MobileDrawer({ open, onClose, returnFocusRef }: MobileDrawerProps) {
  const { data: nodeConfig } = useNodeConfig();
  const panelRef = useRef<HTMLDivElement>(null);
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  // The portal's pages (its home, References, Users) have no node menu and
  // highlight EarthRef.org or the page.
  const portal = usePortalIdentity();
  const config = portal ? undefined : nodeConfig;
  // As the wide bar: EarthRef.org, FIESTA, then the repository menu's entries
  // (hidden nodes left out, most public contributions first).
  const entries = usePortalEntries();
  const { left, right } = config ? nodeMenuItems(config) : { left: [], right: [] };
  const menuItems = [...left, ...right];

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    // Move focus into the drawer, restore it to the hamburger on close.
    const previouslyFocused = returnFocusRef.current;
    panelRef.current?.focus();
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      previouslyFocused?.focus();
    };
  }, [open, onClose, returnFocusRef]);

  if (!open) return null;

  const portalClass =
    "rounded-sm px-3 py-1.5 text-sm hover:bg-gray-100 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-node";

  const menuLink = (item: NodeMenuItem) => {
    const className =
      "flex items-center gap-2 rounded-sm px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-100 " +
      "focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-node " +
      "[&.active]:font-semibold [&.active]:text-node-ink";
    return item.href ? (
      <a
        key={item.key}
        href={item.href}
        target="_blank"
        rel="noreferrer"
        className={className}
        onClick={onClose}
      >
        {item.icon && <Icon name={item.icon} size="small" className="text-ink-secondary" />}
        {item.label}
      </a>
    ) : (
      <Link
        key={item.key}
        to={item.to ?? "/"}
        className={className}
        activeOptions={item.exact ? { exact: true } : undefined}
        onClick={onClose}
      >
        {item.icon && <Icon name={item.icon} size="small" className="text-ink-secondary" />}
        {item.label}
      </Link>
    );
  };

  return (
    <div className="fixed inset-0 z-50 lg:hidden">
      {/* Translucent backdrop */}
      <button
        type="button"
        aria-label="Close menu"
        className="absolute inset-0 cursor-default bg-backdrop"
        onClick={onClose}
        tabIndex={-1}
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label="Navigation menu"
        tabIndex={-1}
        className="absolute inset-y-0 left-0 flex w-[280px] max-w-[85vw] flex-col overflow-y-auto bg-surface shadow-xl outline-none"
      >
        <div className="flex items-center justify-between border-b border-gray-200 px-3 py-2">
          <span className="text-sm font-semibold text-gray-900">Menu</span>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close menu"
            className="rounded-sm p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-node"
          >
            <Icon name="close" size="small" />
          </button>
        </div>

        {/* EarthRef.org and FIESTA, then every repository with its icon and
            contribution count, as the wide bar's menu orders them (active bold) */}
        <nav aria-label="EarthRef portals" className="flex flex-col p-2">
          <a
            href={EARTHREF.url}
            className={portalClass}
            style={{ color: inkColor(EARTHREF.color), fontWeight: 500 }}
          >
            {EARTHREF.label}
          </a>
          {isFiestaActive(pathname) ? (
            <Link
              to="/"
              aria-current="page"
              className={portalClass}
              style={{ color: inkColor(FIESTA_BLUE), fontWeight: 700 }}
              onClick={onClose}
            >
              {FIESTA_PORTAL.key}
            </Link>
          ) : (
            <a
              href={fiestaHomeUrl()}
              className={portalClass}
              style={{ color: inkColor(FIESTA_BLUE), fontWeight: 500 }}
            >
              {FIESTA_PORTAL.key}
            </a>
          )}
          <div className="px-3 pb-1 pt-3 text-xs font-semibold uppercase tracking-wide text-ink-muted">
            Repositories
          </div>
          {entries.map((entry) => {
            const active = isActivePortal(entry, pathname, config?.key);
            return (
              <PortalEntryLink
                key={entry.label}
                entry={entry}
                active={active}
                deploymentNodes={nodeConfig?.deployment_nodes}
                className={`flex items-center ${portalClass} ${active ? "[&_span]:font-bold" : ""}`}
                onClick={active ? onClose : undefined}
              />
            );
          })}
        </nav>

        {menuItems.length > 0 && (
          <>
            <div className="mx-2 border-t border-gray-200" />

            {/* Node menu items */}
            <nav aria-label="Node" className="flex flex-col p-2">
              {menuItems.map(menuLink)}
            </nav>
          </>
        )}
      </div>
    </div>
  );
}
