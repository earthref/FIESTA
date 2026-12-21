import { Link, useRouterState } from "@tanstack/react-router";
import { type CSSProperties, type KeyboardEvent, useEffect, useRef, useState } from "react";
import { inkColor } from "../lib/config";
import { letterLogoUrl } from "../lib/node-logo";
import { type PortalEntry, portalUrl } from "../lib/portals";
import { NodeMark } from "./node-mark";
import { Icon } from "./ui/icon";

/** A repository's icon: its node tile (drawing only), or for a legacy portal
 * without one the letter logo the EarthRef portals had, in its color. */
export function PortalMark({ entry, size = 20 }: { entry: PortalEntry; size?: number }) {
  const node = entry.node;
  return node ? (
    <NodeMark
      size={size}
      color={node.color}
      label={node.logo_label || node.key}
      named={false}
      svg={node.logo_svg}
      style={node.logo_style}
    />
  ) : (
    <img
      src={letterLogoUrl(entry.label, entry.color)}
      alt=""
      width={size}
      height={size}
      className="shrink-0"
    />
  );
}

/** One menu entry or drawer row: the icon, the name in its color, and the
 * public contribution count when it has one. */
export function PortalEntryLabel({ entry }: { entry: PortalEntry }) {
  return (
    <>
      <PortalMark entry={entry} />
      <span className="ml-[0.6em] font-medium" style={{ color: inkColor(entry.color) }}>
        {entry.label}
      </span>
      {entry.contributions !== undefined && (
        <span
          className="ml-auto pl-[1.5em] text-xs tabular-nums text-ink-muted"
          title={`${entry.contributions.toLocaleString()} public contributions`}
        >
          {entry.contributions.toLocaleString()}
        </span>
      )}
    </>
  );
}

/** Links an entry: the router for the page being shown, else its URL. */
export function PortalEntryLink({
  entry,
  active,
  deploymentNodes,
  className,
  style,
  role,
  onClick,
}: {
  entry: PortalEntry;
  active: boolean;
  deploymentNodes?: string[];
  className: string;
  style?: CSSProperties;
  role?: string;
  onClick?: () => void;
}) {
  const title = entry.node?.title;
  return active ? (
    <Link
      to={entry.path ?? "/"}
      role={role}
      aria-current="page"
      title={title}
      className={className}
      style={style}
      onClick={onClick}
    >
      <PortalEntryLabel entry={entry} />
    </Link>
  ) : (
    <a
      href={portalUrl(entry, deploymentNodes)}
      role={role}
      title={title}
      className={className}
      style={style}
      onClick={onClick}
    >
      <PortalEntryLabel entry={entry} />
    </a>
  );
}

const entryClass =
  "flex w-full items-center whitespace-nowrap px-4 py-[0.45em] text-left text-ink " +
  "hover:bg-shade/5 focus-visible:bg-shade/5 focus-visible:outline-hidden " +
  "aria-[current=page]:bg-shade/5";

/**
 * The portal bar's repository menu (2026-12-15, Anthony Koppers): every node
 * and EarthRef portal in one drop-down, most public contributions first
 * (lib/portals.ts usePortalEntries). The button names the node or portal page
 * being shown, in its color with its tile, else "Repositories". A menu button
 * like the user menu: Enter, Space or the arrow keys open it on the current
 * entry, the arrows, Home and End move, a letter jumps to the next entry
 * starting with it, Escape or a click outside closes it.
 */
export function PortalSelect({
  entries,
  active,
  deploymentNodes,
  className,
  style,
}: {
  entries: PortalEntry[];
  active: PortalEntry | undefined;
  deploymentNodes?: string[];
  className: string;
  style: CSSProperties;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const pathname = useRouterState({ select: (state) => state.location.pathname });

  // biome-ignore lint/correctness/useExhaustiveDependencies: intentionally keyed on route change only
  useEffect(() => {
    setOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    const menu = menuRef.current;
    (
      menu?.querySelector<HTMLElement>("[aria-current=page]") ??
      menu?.querySelector<HTMLElement>("[role=menuitem]")
    )?.focus();
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const onButtonKey = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setOpen(true);
    }
  };

  const onMenuKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Tab") {
      setOpen(false);
      return;
    }
    const items = [...(menuRef.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? [])];
    const at = items.indexOf(document.activeElement as HTMLElement);
    let next: number | undefined;
    if (event.key === "Home") next = 0;
    else if (event.key === "End") next = items.length - 1;
    else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      next = (at + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    } else if (/^[a-z0-9]$/i.test(event.key) && !event.altKey && !event.ctrlKey && !event.metaKey) {
      const letter = event.key.toLowerCase();
      for (let step = 1; step <= items.length; step++) {
        const index = (at + step) % items.length;
        if (entries[index]?.label.toLowerCase().startsWith(letter)) {
          next = index;
          break;
        }
      }
    }
    if (next === undefined) return;
    event.preventDefault();
    items[next]?.focus();
  };

  const close = () => setOpen(false);

  return (
    <div ref={rootRef} className="relative flex items-stretch">
      <button
        ref={buttonRef}
        type="button"
        onClick={() => setOpen((value) => !value)}
        onKeyDown={onButtonKey}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Repositories${active ? `: ${active.label}` : ""}`}
        className={className}
        style={{
          ...style,
          ...(active ? { borderBottomColor: active.color } : {}),
        }}
      >
        {active ? (
          <>
            <PortalMark entry={active} size={18} />
            <span className="ml-[0.5em]" style={{ color: inkColor(active.color) }}>
              {active.label}
            </span>
          </>
        ) : (
          <>
            <Icon name="database" style={{ marginRight: "0.35714286em" }} />
            Repositories
          </>
        )}
        <Icon name="caret-down" style={{ marginLeft: "0.35714286em", width: "0.75em" }} />
      </button>
      {open && (
        <div
          ref={menuRef}
          role="menu"
          aria-label="Repositories"
          onKeyDown={onMenuKey}
          className="absolute left-0 top-full z-50 mt-[2px] max-h-[calc(100vh-3.5rem)] min-w-[15rem] overflow-y-auto rounded-b-sm border border-edge bg-surface py-1 text-sm shadow-lg"
        >
          {entries.map((entry) => (
            <PortalEntryLink
              key={entry.label}
              entry={entry}
              active={entry === active}
              deploymentNodes={deploymentNodes}
              role="menuitem"
              className={entryClass}
              onClick={close}
            />
          ))}
        </div>
      )}
    </div>
  );
}
