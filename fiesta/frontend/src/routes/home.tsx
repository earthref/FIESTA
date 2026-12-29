import { useQuery } from "@tanstack/react-query";
import { type CSSProperties, type ReactNode, useLayoutEffect, useState } from "react";
import { ErrorMessage } from "../components/error-message";
import { IconButton, type IconButtonProps } from "../components/icon-button";
import { quickLaunchViews } from "../components/quick-launch";
import { readOnlyReason } from "../components/source-mode-notice";
import { SummaryGrid } from "../components/summary-grid";
import { PageSpinner } from "../components/ui/spinner";
import { api } from "../lib/api";
import { nodeUrl } from "../lib/base";
import { casedPath } from "../lib/canonical-path";
import { useNodeConfig } from "../lib/config";
import { sanitizeHtml } from "../lib/sanitize";
import { searchPath } from "../lib/search-state";
import type { HomeCard, HomeNews, NodeConfig, SearchPage } from "../lib/types";
import { usePhone } from "../lib/use-media-query";
import { cx } from "../lib/utils";
import { type PluginHomeCard, pluginHomeCards, pluginResourceCards } from "../plugins";

const RULE = "var(--er-line)";

/** `h2.ui.horizontal.divider.header` (measured): 24px/700 on a 24px line,
 * margin calc(2rem − .14em) 0 1rem (the first one has no bottom margin),
 * centred between two 1px rules. `columnTop` drops the top margin from lg up,
 * where the header opens its own column (News) instead of following content. */
export function DividerHeader({
  children,
  first,
  columnTop,
}: {
  children: ReactNode;
  first?: boolean;
  columnTop?: boolean;
}) {
  return (
    <h2
      className={cx(
        "flex items-center whitespace-nowrap font-bold mt-[calc(2rem-0.14285714em)]",
        columnTop && "lg:mt-0",
      )}
      style={{
        fontSize: "1.71428571rem",
        lineHeight: "1em",
        color: "var(--er-ink)",
        marginBottom: first ? 0 : "1rem",
        gap: "1em",
      }}
    >
      <span aria-hidden="true" className="h-px flex-1" style={{ background: RULE }} />
      <span>{children}</span>
      <span aria-hidden="true" className="h-px flex-1" style={{ background: RULE }} />
    </h2>
  );
}

/** `ui three cards`: wrapper margin −.875em −1em, each card margin .875em 1em
 * and width calc(33.33% − 2em). */
export const threeCards: CSSProperties = { margin: "-0.875em -1em" };
export const threeCard: CSSProperties = { margin: "0.875em 1em" };
/** Full-width on phones, a third of the row from sm up. */
export const threeCardClass = "w-full sm:w-[calc(33.3333%-2em)]";
/** `ui nine cards` (10px cards): wrapper margin 0 −.5em −.875em, cards margin
 * .875em .5em and width calc(11.11% − 1em). */
const nineCards: CSSProperties = { margin: "0 -5px -8.75px" };
const nineCard: CSSProperties = {
  margin: "8.75px 5px",
  width: "calc(11.1111% - 10px)",
  minWidth: 84,
};

/** `ui divider` (margin 1rem 0). */
export function Rule() {
  return (
    <hr
      style={{
        margin: "1rem 0",
        border: 0,
        borderTop: `1px solid ${RULE}`,
        borderBottom: "1px solid rgba(255,255,255,.1)",
      }}
    />
  );
}

/** The quick-launch views as wide cards, in their order: a plugin's own home
 * card where it has one for the view ("Poles / View"), else "<level> / Map" or
 * "<view> / View"; then any plugin card for a view not launched. */
function launchCards(config: NodeConfig): (PluginHomeCard & { icon?: string })[] {
  const pluginCards = pluginHomeCards(config);
  const used = new Set<string>();
  const cards = quickLaunchViews(config).map((view) => {
    const card = pluginCards.find((candidate) => candidate.view === view.name);
    if (card) used.add(card.key);
    return {
      key: `launch-${view.name}`,
      title: view.name === "Map" ? `${view.level}\nMap` : `${view.label}\nView`,
      level: view.level,
      view: view.name,
      ...card,
      icon: view.icon,
    };
  });
  return [...cards, ...pluginCards.filter((card) => !used.has(card.key))];
}

/** Where a home card links: its search view, else its page. */
function cardTo(card: PluginHomeCard): string | undefined {
  return card.level ? searchPath(card.level, card.view) : card.to;
}

/** Resource cards for a node whose YAML defines none. */
function defaultResources(config: NodeConfig): HomeCard[] {
  const cards: HomeCard[] = [
    {
      title: "Data\nModel",
      icon: "sitemap",
      corner_icon: "table",
      to: `/Data-Models/${config.data_model_latest}`,
      href: null,
    },
    ...pluginResourceCards(config),
  ];
  cards.push({
    title: "Vocabulary\nLists",
    icon: "list",
    corner_icon: "info",
    to: "/Vocabularies",
    href: null,
  });
  cards.push({
    title: `${config.key}/FIESTA\nAPI`,
    icon: "exchange",
    corner_icon: "info",
    to: null,
    href: "https://api.earthref.org/",
  });
  if (config.pages.some((page) => page.slug === "help")) {
    cards.push({
      title: "Help\nPages",
      icon: "question",
      corner_icon: null,
      to: "/Help",
      href: null,
    });
  }
  return cards;
}

function cardProps(card: HomeCard): IconButtonProps {
  return {
    title: card.title,
    icon: card.icon,
    cornerIcon: card.corner_icon ?? undefined,
    // The node YAML's own resources may name a page in lowercase.
    to: card.to ? casedPath(card.to) : undefined,
    href: card.href ?? undefined,
  };
}

function imageUrl(image: string, base: string): string {
  return /^https?:\/\//.test(image) ? image : `${base}${image}`;
}

/** Legacy home_news.jsx: `h3` with a `ui mini image floated left` (35px), then
 * a paragraph (justified in legacy, left-aligned in the news column since 2026-12-15); items separated by `ui divider`s. The HTML is
 * admin-authored (node YAML), so it is sanitized on render. */
export function NewsItem({
  item,
  first,
  imageBase = nodeUrl("/config/assets/"),
  source,
}: {
  item: HomeNews;
  first?: boolean;
  /** Where a relative `image` resolves: this node's config assets by default. */
  imageBase?: string;
  /** The portal home names the node an item comes from above its title. */
  source?: ReactNode;
}) {
  const heading = item.link ? (
    <a href={item.link} target="_blank" rel="noreferrer" style={{ color: "inherit" }}>
      {item.title}
    </a>
  ) : (
    item.title
  );
  return (
    <>
      {source}
      <h3
        className="flex items-center font-bold"
        style={{
          fontSize: "1.28571429em",
          lineHeight: "1.28571429em",
          margin: first || source ? "0 0 1rem" : "calc(2rem - 0.14285714em) 0 1rem",
          color: "var(--er-ink)",
          textAlign: "left",
        }}
      >
        {item.image && (
          <img
            src={imageUrl(item.image, imageBase)}
            alt=""
            className="shrink-0"
            style={{ width: 35, marginRight: "1em" }}
          />
        )}
        <span>{heading}</span>
      </h3>
      <p
        style={{ margin: "0 0 1em" }}
        // biome-ignore lint/security/noDangerouslySetInnerHtml: admin-authored HTML, sanitized by DOMPurify
        dangerouslySetInnerHTML={{ __html: sanitizeHtml(item.html) }}
      />
    </>
  );
}

function escapeHtml(text: string): string {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/**
 * The news items a node's home shows: its YAML's `features.home.news`, or for
 * a node with none yet (a new repository) a default welcome item from its
 * title and subtitle (2026-12-15, Anthony Koppers). A node replaces it by
 * writing its own first item.
 */
export function homeNews(config: NodeConfig): HomeNews[] {
  const news = config.features.home?.news ?? [];
  if (news.length > 0) return news;
  return [
    {
      title: `Welcome to ${config.key}`,
      html:
        `Welcome to the ${escapeHtml(config.title)}, a FIESTA data repository on EarthRef.org. ` +
        `${escapeHtml(config.subtitle.trim())} Use the <b>Search Interface</b> to browse ` +
        "its contributions, and watch this column for news.",
      image: null,
      link: null,
    },
  ];
}

const NEWS_OPEN_KEY = "fiesta.news.open";

function readNewsOpen(): boolean {
  try {
    return localStorage.getItem(NEWS_OPEN_KEY) !== "0";
  } catch {
    return true;
  }
}

/**
 * The home pages' news panel (FIESTA deviation, 2026-12-15 and 2026-12-27,
 * Anthony Koppers). From 1024px it is a side panel fixed to the page's right
 * edge, from right under the top bar down to the footer, on the node's soft
 * tint; the layout's content (node header, menu and page) makes room for it
 * through `--news-w`, so the bar and the footer stay page wide. It can be
 * collapsed to a narrow strip; it opens by default and the choice is kept in
 * localStorage. On narrower screens it is stacked below the main column and
 * always open. Left-aligned, and long words (an email address) wrap.
 */
export function NewsColumn({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(readNewsOpen);

  useLayoutEffect(() => {
    const root = document.documentElement;
    root.style.setProperty("--news-w", open ? NEWS_WIDTH : NEWS_COLLAPSED_WIDTH);
    return () => {
      root.style.removeProperty("--news-w");
    };
  }, [open]);

  // The panel starts right under the fixed top bar, whose height grows when
  // its items wrap.
  const [top, setTop] = useState<number | null>(null);
  useLayoutEffect(() => {
    const bar = document.querySelector<HTMLElement>("[data-portal-bar]");
    if (!bar) return;
    const measure = () => setTop(bar.offsetHeight);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(bar);
    return () => observer.disconnect();
  }, []);

  const toggle = () => {
    const next = !open;
    setOpen(next);
    try {
      localStorage.setItem(NEWS_OPEN_KEY, next ? "1" : "0");
    } catch {
      // Private browsing: the choice lasts for this page only.
    }
  };

  return (
    <aside
      className={cx(
        "mt-[1rem] bg-node-soft px-[1rem] pb-[1rem] [overflow-wrap:anywhere]",
        "lg:fixed lg:right-0 lg:top-[var(--news-top,4em)] lg:bottom-[var(--footer-h,3.5em)] lg:z-30 lg:mt-0 lg:w-[var(--news-w)] lg:overflow-y-auto lg:border-l lg:border-[var(--er-line)] lg:pt-[1rem]",
        !open && "lg:overflow-hidden lg:px-0",
      )}
      aria-label="News"
      style={top === null ? undefined : ({ "--news-top": `${top}px` } as CSSProperties)}
    >
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        aria-controls="news-panel-content"
        title={open ? "Hide the news panel" : "Show the news panel"}
        className={cx(
          "hidden items-center justify-center rounded text-node-ink hover:bg-black/10 lg:flex dark:hover:bg-white/10",
          open
            ? "absolute left-[0.5rem] top-[0.875rem] h-[1.75rem] w-[1.75rem] border border-[var(--er-line)] bg-node-soft"
            : "h-full w-full flex-col gap-[0.75rem]",
        )}
      >
        <span aria-hidden="true" className="text-[1.25rem] leading-none">
          {open ? "\u203a" : "\u2039"}
        </span>
        {!open && (
          <span
            className="font-bold [writing-mode:vertical-rl]"
            style={{ letterSpacing: "0.05em" }}
          >
            News
          </span>
        )}
        <span className="sr-only">{open ? "Hide the news panel" : "Show the news panel"}</span>
      </button>
      <div id="news-panel-content" className={cx(!open && "lg:hidden")}>
        {children}
      </div>
    </aside>
  );
}

/** The open panel's width (15% of the page, about 60% of legacy's four of
 * sixteen columns) and the collapsed strip's. */
const NEWS_WIDTH = "clamp(13rem, 15vw, 22rem)";
const NEWS_COLLAPSED_WIDTH = "2.25rem";

/** Both home pages' grid: the main column, then the news panel, which from
 * 1024px is fixed to the page's right edge and out of this flow. */
export const homeGrid = "-mx-[1rem] flex flex-col";
export const homeMain = "min-w-0 lg:flex-1";

export function HomePage() {
  const { data: config } = useNodeConfig();
  // Phones: the quick launch cards one above another and the recent
  // contributions as cards (side by side and as a grid they ran off the screen).
  const phone = usePhone();

  const recent = useQuery({
    queryKey: ["search", "contribution", "", "recent-7"],
    queryFn: () => api<SearchPage>("/search/contribution", { params: { size: 7 } }),
    staleTime: 60_000,
  });

  if (!config) return <PageSpinner />;

  const contributionLevel = config.search_levels.find(
    (level) => level.table === "contribution",
  ) ?? {
    name: "Contributions",
    table: "contribution",
    count_field: null,
  };

  const home = config.features.home ?? { resources: [], news: [] };
  const resources = home.resources.length > 0 ? home.resources : defaultResources(config);
  const news = homeNews(config);

  return (
    /* Legacy `ui grid divided` (12/4 columns, 1rem side padding); the news
       column is FIESTA's own since 2026-12-15 (NewsColumn). */
    <div className="lg:-mt-[1rem]">
      <div className={homeGrid}>
        <div className={homeMain} style={{ padding: "1rem" }}>
          <div className="flex flex-wrap" style={threeCards}>
            <div className={threeCardClass} style={threeCard}>
              <IconButton
                to="/Search"
                icon="database"
                cornerIcon="search"
                title="Search Interface"
                subtitle="Browse, combine, and save datasets."
              />
            </div>
            {/* A read-only (data-source mode) node shows both disabled, with why */}
            <div className={threeCardClass} style={threeCard}>
              <IconButton
                to="/Upload"
                icon="table"
                cornerIcon="add"
                title="Upload Tool"
                subtitle="Import data into your private workspace."
                disabledReason={readOnlyReason(config)}
              />
            </div>
            <div className={threeCardClass} style={threeCard}>
              <IconButton
                to="/Private"
                icon="file text outline"
                cornerIcon="checkmark"
                title="Private Workspace"
                subtitle={`Manage your contributions to ${config.key}.`}
                disabledReason={readOnlyReason(config)}
              />
            </div>
          </div>

          {/* Quick launch (2026-11 decision): the node's main search views as
              legacy's full-width "Poles / View" tiny cards, with their icons,
              side by side when a node has several */}
          {launchCards(config).length > 0 && (
            <div
              className="flex flex-col gap-[0.875em] sm:flex-row"
              style={{ marginTop: "0.875em" }}
            >
              {launchCards(config).map((card) => (
                <div key={card.key} className="min-w-0 flex-1">
                  <IconButton
                    variant="wide"
                    title={card.title}
                    subtitle={card.subtitle}
                    icon={card.icon}
                    to={cardTo(card)}
                  />
                </div>
              ))}
            </div>
          )}

          <DividerHeader first>{config.key} Resources</DividerHeader>
          <div className="flex flex-wrap justify-center" style={nineCards}>
            {resources.map((card) => (
              <div key={card.title} style={nineCard}>
                <IconButton variant="small" {...cardProps(card)} />
              </div>
            ))}
          </div>

          <DividerHeader>Recent Contributions</DividerHeader>
          {recent.isPending && <PageSpinner label="Loading recent contributions…" />}
          {recent.error && <ErrorMessage error={recent.error} />}
          {recent.data && (
            <>
              <div className="overflow-x-auto" style={{ margin: "1em 0" }}>
                <SummaryGrid
                  level={contributionLevel}
                  hits={recent.data.results}
                  stacked={phone && "brief"}
                />
              </div>
              <IconButton
                variant="wide"
                fontSize={15}
                titleEm={1}
                to="/Search"
                title={`View More Contributions in the ${config.key} Search Interface`}
              />
            </>
          )}
        </div>

        <NewsColumn>
          <DividerHeader columnTop>News</DividerHeader>
          {news.map((item, index) => (
            <div key={item.title}>
              {index > 0 && <Rule />}
              <NewsItem item={item} first={index === 0} />
            </div>
          ))}
        </NewsColumn>
      </div>
    </div>
  );
}
