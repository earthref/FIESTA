# FIESTA - Development

Most workflows are wrapped in the root [Makefile](../Makefile) — run `make` to
list targets (`make up`, `make test`, `make lint`, `make e2e`, `make rebuild`,
`make backend-dev`, `make frontend-dev`, ...). The sections below show what
each wraps.

## Prerequisites

- Docker + Docker Compose (for the full stack)
- [uv](https://docs.astral.sh/uv/) (backend), Node 22 + npm (frontend — `.nvmrc`
  is provided, so `nvm use` in the repo root selects the right version)

## Full stack

```sh
cp .env.example .env      # FIESTA_NODE selects the node(s); ports overridable
make up                   # hot reload: Vite dev server + uvicorn --reload + watchfiles worker
make up PROD=1            # the built images, exactly as CI e2e and a deployment run them
make up ENV_FILE=.env.prod FIESTA_NODE=magic   # local code against that file's Postgres/OpenSearch/S3
```

Without `ENV_FILE` the stack needs no credentials: accounts and data live in the
local containers. With `ENV_FILE`, `docker-compose.remote.yml` points the API at
the Postgres, OpenSearch and S3 named in that file, so login uses the real
EarthRef accounts and the pages show the deployment's contributions. That mode
skips `fiesta init` (this branch's migrations must not run against a shared
database) and starts no worker (it would take the deployment's jobs); uploads
and edits write to the remote. Values in the file are compose-interpolated, so
single-quote a secret containing `$`. `FIESTA_NODE` on the command line beats
the file's.

`ENV_FILE=.env.prod` in `.env` makes that the default for the stack targets
(`up`, `down`, `ps`, `logs`, `build`, `infra`), so a plain `make up` runs
against the remote; `make up ENV_FILE=` runs a local stack for once. The
targets that write (`init`, `user`, `rebuild`, `seed`, `fiesta`) ignore an
`ENV_FILE` from `.env` and reach the remote only when it is given on the
command line.

`make up` layers `docker-compose.dev.yml` over `docker-compose.yml`: the
backend package is bind-mounted into the image and uvicorn reloads on change,
the worker restarts via `watchfiles`, and the frontend container runs the
Vite dev server (HMR, `/v2/` proxied to the API) on the same host port as the
nginx image would. `make up` returns only once every service is healthy
(`--wait`), so the first start blocks for the ~30 s `npm install` into the
empty `node_modules` volume; later starts are ready in about a second.
A `git pull` is therefore live without a rebuild. Two things still need a `make up`: a change to a node YAML (config
loads at startup) and a dependency change (`npm install` runs on container
start; the backend image is rebuilt by `--build`). Frontend `node_modules`
live in a named volume (`node-modules`), removed by `make clean`.

Local S3 is RustFS (console at `http://localhost:9001/rustfs/console/`, login
`fiesta` / `fiesta-secret`). It replaced MinIO in Sept 2026, when MinIO stopped
publishing public images. A stack created before the switch has contribution
files in the old `fiesta_minio-data` volume that RustFS does not read, so run
`make clean && make up` once, then `docker volume rm fiesta_minio-data`, and
rename any `MINIO_*` overrides in `.env` to `RUSTFS_ACCESS_KEY`,
`RUSTFS_SECRET_KEY`, `RUSTFS_API_PORT`, `RUSTFS_CONSOLE_PORT`.

`FIESTA_NODE` defaults to `all`, every node `configurations/fiesta.yaml` lists (also
when it is empty), so a node added there is served without touching `.env`.
A comma-separated list narrows the stack:

```sh
make up FIESTA_NODE=magic,karar,cdr
```

One API (`API_PORT`, default 8000), one worker and one frontend
(`FRONTEND_PORT`, default 8080) serve every listed node. The frontend
publishes each node under its key — `http://localhost:8080/MagIC/`,
`/KArAr/`, `/CDR/` (any case works) — the layout `earthref.org/MagIC/` uses,
and sends `http://localhost:8080/` (or any path outside a node prefix) to the
same path under the first listed node. Infrastructure is shared; isolation
comes from a per-node OpenSearch index, S3 prefix, procrastinate queue, and
a Postgres schema per node (`magic`, `cdr`, ...) for the workflow tables.
Accounts are shared across nodes (one EarthRef login, in the `public`
schema). If your local database predates the per-node schemas, `make clean`
once.

The top portal bar links every node this deployment serves to its instance
next to the current one (`http://localhost:8080/CDR/`, `dev.earthref.org/CDR/`)
and every other node to its production `earthref.org` URL. The SPA works this
out from where it is loaded (`portalUrl` in `fiesta/frontend/src/lib/portals.ts`): the
served nodes are `fiesta-env.js`'s list in the multi-node layout, else the
config route's `deployment_nodes`; on a production host (any host in the
portal list) every link stays on production.

SPA paths are PascalCase: `/<Key>/Search/<Level>/<View>?q=<saved search>`
(api.md "Saved searches"), `/<Key>/<id>/<Tab>` (a contribution's modal:
`/CDR/667/Contribution`), `/Upload`, `/Private`, `/Data-Models/3.0`, content
pages and plugin pages as their slugs capitalized word by word (`about` →
`/About`, `grand-challenges` → `/Grand-Challenges`, `/method-codes` →
`/Method-Codes`; a node YAML and a plugin keep writing lowercase slugs). Any
spelling works and is replaced by the canonical one
(`fiesta/frontend/src/lib/canonical-path.ts`): the root layout fixes a
route's static segments, each page its own names (level, view, tab, admin
section, content page), and in the multi-node layout a lowercase node prefix
(`/magic/`) reloads as `/MagIC/`. Older links (`/MagIC/search?level=Sites&sort=…`,
`?contribution=667&tab=sites`, `/contributions/667`, `/admin?tab=users`,
`/admin/nodes/magic?section=files`) redirect (`fiesta/frontend/src/router.tsx`).
The API's sitemap, canonical links and llms.txt use the same spellings
(`seo.py` `path_segment`).

References, Users and Admin (`/Admin`, `/Admin/Nodes`, `/Admin/Accounts`)
belong to no node: they are FIESTA pages at the portal, the root of the origin
(`http://localhost:8080/Admin`), and wear the FIESTA identity
(`fiesta/frontend/src/lib/portal-paths.ts`). Links to them from a node's pages
(the portal bar, the user menu's Admin entry) go through `portalPageUrl` in
`portals.ts`; with one build per node that needs a FIESTA build at the parent
of the node prefixes (`dev.earthref.org/`). Typed under a node
(`/MagIC/Admin/Nodes`) they still load, FIESTA-branded. A node's own settings
are under the node, in its identity: `/MagIC/Admin`, `/MagIC/Admin/Data-Source`
(the user menu's Admin entry for that node's admins); a node no app serves yet
(just created) has them at the portal's `/Admin/Nodes/<slug>/<section>`.

## Seed data and local login

`make up` starts Docker infrastructure, the API, the worker and the frontend,
then runs `make seed`, which seeds every node in `FIESTA_NODE`. `make up` skips
the seed with `SEED=0`, with `ENV_FILE` (remote data) and in CI (`CI` set, so the
e2e stack never depends on dev.earthref.org); a seed that fails (dev unreachable)
leaves the stack up with a warning, and `make seed` retries. It creates the accounts, the
workspace and the private fixtures (a draft with revision history and an invalid
draft) from the manifest the node's YAML selects under `development.seed_manifest`
(`configurations/<node>/seeds/`). It also copies the node's 50 most recent public
contributions from `dev.earthref.org` that the stack does not have yet; they keep
their public IDs, versions and DOIs, and each is owned by a local copy of its
dev.earthref.org contributor: name, handle, ORCID and (when not already taken
locally) user ID, read from the public `GET /v2/portal/users`. These accounts
have an address `user-<id>@dev.earthref.org.invalid` and no password, so they
cannot sign in; a contributor whose ORCID or handle an account here already has
reuses that account. Contributions an earlier seed gave to Local Developer are
reassigned the next time the seed runs (re-downloaded once). Local Developer
keeps the fixtures, uploads and private workspaces. A node
dev.earthref.org has no public data for (today every node but MagIC and KArAr)
gets no public contributions. `FIESTA_SEED_PUBLIC=10` in `.env` changes the
default count (`make seed FIESTA_SEED_PUBLIC=10` for one run; `0` skips the
import), `ARGS="--public 10"` overrides both, `ARGS="--source https://…"` reads another FIESTA deployment, and
`ARGS=--fixtures` loads the manifest's hand-made public examples instead,
offline; the integration test uses that mode. Re-running the seed
fetches only contributions published on the source since the last run. On page load, local development
automatically signs in as Local Developer (`developer@example.test`), creating
the manifest's two accounts first if `make seed` has not run yet;
the account is a super admin (`admin: true` in the manifests), so `/admin` works.
Sign-out lasts until the next page refresh. An existing valid login is preserved;
you can sign in as `viewer@example.test`, password `local-fiesta-only`, to test sharing.
Automatic login is disabled outside development mode or with remote infrastructure.
The viewer can read shared
workspace contributions but cannot edit them. Repeated seeds preserve developer
edits and settings. No production credentials, MARFIK, or AWS are needed.

`make import-public NODE=magic IDS="20818 20848"` copies particular public
contributions the same way (`ARGS="--source https://…"` for another FIESTA
deployment); `ARGS=--versions` also imports each ID's earlier published versions.
Re-running is a no-op, and it also needs no credentials. The seed's private
fixtures take IDs above the imported ones, but an ID a fixture already holds
cannot be imported later, so import IDs below that before `make seed`, or after a
`make clean`.

A local stack runs every node in **public contributions** mode (upload, publish,
new versions), although `configurations/fiesta.yaml` puts deployments in **data-source**
mode until the cutover from Meteor. To try a node in data-source mode, set
`FIESTA_CONTRIBUTIONS_MODE=public,kdd=source` in `.env` (or on the `make up`
line): the SPA stops offering uploads for KdD, `/KdD/Admin/Data-Source`
shows its sync, and `configurations/sources/kdd.py` can sync it from Meteor KdD. See
[data-sources.md](data-sources.md).

`make test-integration` builds and runs all-node seed, revision and migration checks in
an isolated Docker network without external runtime connectivity. Image/dependency
downloads occur during setup. See [storage and migration](storage-and-migration.md).

## Base paths and the multi-node layout

The SPA is built for one **build base** — Vite's `base`, `/` by default —
where its assets, `fiesta-env.js` and the `/v2/` proxy live, and runs its
routes under a **base path**. Two layouts:

- **One node per build.** The base path is the build base. `BASE_PATH=/MagIC/`
  (a build arg of the frontend image; `VITE_BASE_PATH` for a build outside
  Docker) publishes a single node under a prefix, which is how
  `deploy-fiesta.sh` builds one static bundle per node for
  `earthref.org/MagIC/`, `/KdD/`, … The value must start and end with `/`,
  and the nginx location blocks derive from it, so a change means a rebuild.
- **Every node on one origin.** The build sits at `/` and `fiesta-env.js`
  lists the served nodes (`FIESTA_NODES=magic,cdr` on the nginx image or the
  Vite dev server; compose sets it from `FIESTA_NODE`). The first path segment
  then picks the node and becomes the base path at load time, so one
  container serves `/MagIC/`, `/CDR/`, … This is what `make up` runs, and a
  reverse proxy that forwards a whole hostname to it (`location / {
  proxy_pass http://10.10.10.115:8080; }`) gives the `dev.earthref.org/MagIC/`
  shape without per-node images.

The single API is unaffected by either: nginx or the Vite proxy forwards
`<build base>v2/` to it, so its routes stay at `/v2/{node}/...`.

Everything inside the SPA goes through `fiesta/frontend/src/lib/base.ts`: `siteUrl()`
for links into this node (the `api()` helper and the router apply it for
you), `assetUrl()` for files from `public/`, `apiUrl()` / `nodeUrl()` for the
API. A new root-absolute `href` or `fetch("/v2/...")` that bypasses them will
break under a prefix. For a build outside Docker, `VITE_BASE_PATH=/MagIC/
npm run build` builds one node under a prefix; `make frontend-dev` (or
`FIESTA_NODES=magic,cdr npm run dev`) serves the multi-node layout at
`http://localhost:5173/MagIC/`.

## Backend only (against the compose infra)

```sh
make backend-dev                        # make infra (waits until healthy) + fiesta init + uvicorn --reload on API_PORT
make worker-dev                         # in another shell
make fiesta ARGS=seed                   # the seed, run on the host (or `make seed` in a container)
make frontend-dev                       # optional: Vite on :5173, proxied to the host-run API
```

These targets give the host processes what `docker-compose.yml` gives the
containers: `FIESTA_ENVIRONMENT=development`, the shared `fiesta-local` bucket,
and the infrastructure's host ports and credentials from `.env`
(`POSTGRES_PORT`, `OPENSEARCH_PORT`, `RUSTFS_API_PORT`, `MAILPIT_SMTP_PORT`, …).
So the host-run API reads the same data as `make up`, local login works, and the
seed's local-only guard passes. `make fiesta` does the same unless `ENV_FILE` is
given on the command line, when it reads only that file. Run by hand, the
equivalent is:

```sh
cd fiesta/backend && uv sync
export FIESTA_ENVIRONMENT=development FIESTA_CONFIG_FILE=../../configurations/fiesta.yaml
export FIESTA_NODE=magic                 # comma-separated list, or unset for all nodes
export FIESTA_S3_BUCKET=fiesta-local     # plus FIESTA_DATABASE_URL etc. if you moved the ports
uv run fiesta init                      # migrations + job schema + bucket + index (per node)
uv run uvicorn fiesta.apps.api:create_app --factory --reload   # http://localhost:8000/v2/docs
uv run fiesta worker                    # in another shell
```

Point `FIESTA_CONFIG_FILE` at a single node YAML (e.g. `../../configurations/magic.yaml`)
to run that node as a one-node deployment instead.

Tests and linting:

```sh
uv run pytest
uv run ruff check .
```

## Frontend only

```sh
cd fiesta/frontend
npm ci
VITE_NODE=magic npm run dev   # http://localhost:5173, proxies /v2 to localhost:8000
npm run lint       # biome
npm run build      # tsc + vite build
```

`VITE_NODE` picks which node's `/v2/{node}` routes the SPA uses. With no
`VITE_API_URL` the SPA calls same-origin `<base>v2/...` and the dev server
proxies it to the API; re-point that proxy with
`VITE_API_TARGET=http://localhost:18000 npm run dev`.

## Adding or changing a node

A node is configuration: `configurations/<slug>.yaml` plus `configurations/<slug>/**`. There
are two ways to change it, and both end up in both places:

- **Admin UI** (`/<Key>/admin`, super admins and node admins). Edits go into
  a draft in Postgres. Publishing validates the draft, serves it at once and
  writes the files to the repository: in production a PR from
  `node-config/<slug>`; locally, with `FIESTA_CONFIG_PUBLISH=files` (the
  compose dev overlay sets it), straight into your checkout's `configurations/`, to
  commit like any other change. A new node is created there too, copied from
  a template node. Its first publication creates its schema, index and prefix.
- **Git**, as before:
  1. Copy an existing YAML in `configurations/` and adjust identity, colors, index,
     bucket, hierarchy, levels, facets.
  2. Drop the data model JSON(s) in `configurations/<node>/data_models/{version}.json`
     and vocabularies alongside (the legacy Meteor JS configs convert directly —
     they are plain `export const` objects).
  3. Set `FIESTA_NODE=<node>` in `.env` and `docker compose up`. `fiesta init`
     imports any tree Postgres has not published before, so the change goes
     live on the next deploy.

The config loader validates the YAML on startup and before any publication
(e.g. every `hierarchy` table must exist in the latest data model). To run
this checkout's YAML against a database whose published config differs, set
`FIESTA_NODE_CONFIG_SOURCE=files`. `make up ENV_FILE=…` does that by default,
so the admin UI's Nodes tab is read-only there. `make up ENV_FILE=.env.prod
FIESTA_NODE_CONFIG_SOURCE=db` edits that deployment's nodes instead:
publications go live there, and are not written to git from your stack.

Grant yourself admin rights locally with `fiesta create-user EMAIL NAME --admin`
(super admin); super admins grant node admins in the UI.

A node's logo is `node.logo` (an SVG in `configurations/<slug>/assets/`, by
convention `logo.svg`), `node.logo_style` (`tile`, the default, or `full`) and
`node.logo_label` (the name on the tile, at most 12 characters; the key when
unset). The SPA draws it as the node tile (`components/node-mark.tsx`) in the
header, on the portal home's node cards, in the admin node list and as the
favicon; the FIESTA portal keeps its own mark. A `tile` logo is a one-color
drawing in `currentColor` with no per-shape stroke-width, its viewBox cropped
to the drawing: the tile frames it, colors it with the node color (darkened
until it reads at 4.5:1 on white) and scales the stroke width with the size.
The Logo fieldset on the admin Settings tab uploads one (sanitized into
`assets/logo.svg`, so publication writes it to git with the YAML) and previews
the tile at 128, 58 and 24 px and on a portal home card; [api.md](api.md)
"Node logo" lists what the sanitizer keeps.

Content pages are YAML plus HTML: the top-level `pages` list (`slug`, `title`,
`menu`: left / right / hidden, optional `icon`), in menu order, and each page's
HTML in `configurations/<slug>/pages/<page>.html`, served at `/<page>` by one SPA route
(`/about`, `/help`, ...). The Pages tab of the node admin page creates, reorders
and edits them with a live preview; the HTML is sanitized on render (DOMPurify),
so scripts and event handlers never reach visitors. Page HTML writes paths
node-relative so it works under any base path: `href="/search"` is this node's
SPA route, and a relative `src="people/x.jpg"` is a file in
`configurations/<slug>/assets/`. Tailwind does not scan `configurations/`, so layout uses the
plain classes `.er-content` defines in `fiesta/frontend/src/index.css` (`er-justify`,
`er-people` portrait cards, `er-logos` tiles, `er-media` image-beside-text
rows). The search filter sidebar
is `search.filters` (facet / range / bbox / numeric / text / exists, each
with the search `levels` and result `views` it applies to), edited in the
Search Filters tab with a column picker from the data model. Every node lists
`text`, `numeric` and `exists`, which make every text and number column with
data a filter of its own (found with the sidebar's "Find a filter" box), so
configure a facet or range only for what no single column gives: a converted
unit or time scale (MagIC's Age), a non-data field (Publication Year, the
contribution filters) or a plugin view (Poles, Rock Magnetism), not one
filter per column (2026-11-13). A range needs a field
indexed as a number (row values are text): a data-model number column's
`summary._num.<column>`, an age interval `summary._interval.<name>.range`
(a unit conversion's `interval`: matches on overlap, see api.md), or one a
plugin indexes, e.g. `summary.rock_mag.bc`.
`numeric` picks any other number column, `exists` columns with or without data
per table (`summary._has.<table>`, see api.md). Each search level's
Summaries grid is its `columns` (tiles such as `citation`, `counts`, `map`,
`age`, `{ column, label, width }` for a data column, or `{ cell: fields,
label, columns: [...] }` for up to 5 data columns stacked in one tile, each
line a column name or `{ column, label, unit, scale }`; `show: values` /
`range` on a data tile shows every value / the least–greatest number of a
record, on Contributions of the whole contribution; each with its own
header, width, sort and filter, defaults in `fiesta.search.grid`), edited in
the Summary Grid tab; a level without `columns` shows the default tiles. Pick
the tiles a level's data can fill: the defaults are MagIC's, and on another
node or a leaf level most of them are always "No … Data" (every node's YAML
names its levels' tiles since 2026-11-13).

The quick-launch buttons (an icon and a label each, on the home page under
the Search Interface card and on the search page beside the search box)
open the node's main views in one click: Map, then each plugin search view
the node has (Poles, Rock Magnetism, Kd Plots, Age Distribution, ...), each on
the first level offering it. Three YAML fields tune them, all optional and
edited on the admin Settings tab's Quick launch fieldset:

- `search.map_level`: the level the Map button opens on its Map tab. It must
  name a level whose rows have positions and no `map: false`. Unset, it is
  the first such record level (Contributions only when no other level has a
  map), and a node with no map gets no Map button. MagIC sets `Sites`.
- `search.quick_launch`: the buttons by name, in order, e.g. `[Map, Poles]`.
  Unset, every button shows; `[]` shows none. A name the node has no view for
  (a plugin it does not activate) shows no button, so the list can never
  invent a view.
- `search.levels[].default_view`: the result sub-tab a level opens on:
  `Summaries`, `Data` (its raw rows; the older name `Rows` loads as `Data`) or
  `Map` (only on a level with a map). A level that sets one opens on it when
  its level tab is clicked; a level without one keeps the open sub-tab, as the
  legacy search did. MagIC, KArAr and CDR open Measurements on `Data` (the
  legacy apps had only a rows view there).

A plugin view's button icon is its `PluginSubTab.icon` (default `chart-line`).

Home page content is YAML too: `features.home.resources` lists the resource
cards (title, Semantic icon name, optional corner icon, `to` for an SPA route
or `href` for an external URL) and `features.home.news` the news items
(title, HTML body, optional image and link). Images and other files a node's
YAML refers to live in `configurations/<slug>/assets/` and are served at
`/v2/{node}/config/assets/<path>`. A node with no `resources` gets a default set
(data model, vocabularies, method codes, API, help). A node with no `news` shows a default
welcome item from its title and subtitle; give a new node its own welcome item
(what the repository holds) as its first `news` entry.

Node-specific features (MagIC poles, CDR depth plots, KArAr age plateaus)
are **plugins** activated per node via `features.plugins`, with per-node
options under `plugins.<name>` (validated against the plugin's `Options`
model; the Plugins tab of the node admin page switches plugins on and edits
their options through a form generated from that model's schema) — see
[plugins.md](plugins.md) for the authoring guide.

### Pinned filters

The search sidebar lists applied filters first, then the rest by how many of
the search's records have a value, and hides those no record has. A node can
pin the filters it wants found first with `search.pinned_filters`, a list of
rules, each the `filters` to pin in order plus the `levels` and `views`
(result sub-tabs: Summaries, Data, Map, a plugin view) it applies on, empty
meaning any:

```yaml
search:
  pinned_filters:
    - { filters: [Age, Geospatial, Author, Contributor] }
    - { levels: [Locations], views: [Poles], filters: [Age, Pole A95, Geospatial] }
```

- Pinned filters lead the sidebar in the order listed, whatever their counts;
  one with no values on the current search still shows, disabled. A grey
  rule separates them from the rest: applied filters, then the others by count
  (`lib/pinned-filters.ts`).
- Where several rules match a level and view, the most specific wins: naming
  views counts 2, naming levels 1, so a level + view rule beats a view rule,
  which beats a level rule, which beats a rule naming neither. Between equals
  the first wins. Rules do not merge.
- A name is a sidebar entry's label as the node spells it (a configured
  filter's `label`, `Geospatial`, `With Data` / `Without Data`, a data-model
  column's label for the `numeric` / `text` filters' entries, or a plugin
  filter's label: KdD's `Periodic Table of Elements`, GEOMAGIA's `Radius
  Search`), in any case; an entry key such as `facet:author` or
  `plugin:periodic-table` also works. Unpinned plugin filters sort by count
  like the rest. A name with no entry on that
  level and view is skipped, so a rule never invents a filter.
- The loader refuses an empty `filters`, a blank name, a name twice in one
  list (in any case) and a level the node does not have; `Rows` is read as
  `Data`.

The Search Filters admin tab edits the rules under "Pinned at the top", with
suggestions for the filters (Geospatial, the configured labels, the active
plugins' filters, With / Without Data, the data model's column labels) and
views; saving writes
`search.pinned_filters` only when the rules changed, and removes it when none
are left.

### Specialty filters

Filters most searches do not need (With / Without Data, Contribution ID,
Contributed On, a name's alternatives) can be kept out of the way at the
sidebar's foot with `search.specialty_filters`: rules of the same shape and
matching as `pinned_filters` (most specific rule wins, names are labels or
keys, a name with no entry is skipped, the same loader checks):

```yaml
search:
  specialty_filters:
    - { filters: [With Data, Without Data, Contribution ID, Contributed On] }
```

- They close the list, in the order listed and whatever their counts (one with
  no values shows disabled), in a "Specialty Filters" group that is collapsed
  until its header is clicked, opened by itself while one of them is applied
  (the header counts the applied ones), and opened on its matches while
  "Find a filter" has text.
- A filter that the matching `pinned_filters` rule also pins stays at the top.

The Search Filters admin tab edits them under "Specialty filters at the foot",
as the pinned ones, and writes `search.specialty_filters` only when changed.

## CLI

```sh
uv run fiesta init            # migrations, procrastinate schema, bucket, index
uv run fiesta create-user EMAIL NAME [--admin]
uv run fiesta rebuild --yes   # rebuild search from Postgres + revision files
uv run fiesta worker          # run the job worker
```
