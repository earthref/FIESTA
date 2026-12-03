# FIESTA - Deployment

A FIESTA deployment = `configurations/fiesta.yaml` (which lists the nodes) + the compose
stack (or the equivalent services in your orchestrator).

## Roles

| Role | Config | Entrypoint |
|---|---|---|
| API (every node under `/v2/{node}/...`) | `configurations/fiesta.yaml` | `uvicorn fiesta.apps.api:create_app --factory` |
| Worker | `configurations/fiesta.yaml` | `fiesta worker` |
| Outbox worker (validation and search indexing) | `configurations/fiesta.yaml` | `fiesta outbox-worker` |
| Ops worker (scheduled operations, one per deployment, MARFIK3) | `configurations/ops/schedules.yaml` | `fiesta ops-worker` |

The outbox worker validates and indexes every saved revision and fetches
reference DOIs' metadata from `api.crossref.org` and `api.datacite.org`, so its
host needs outbound HTTPS to both; `fiesta enrich-references` backfills every
contribution's DOI (and `--refresh` fetches every known DOI again). It is its
own process and service, never a child of `fiesta worker`: see
[The outbox worker](#the-outbox-worker).

The worker listens on every node's queue plus `default`, never on `ops`: the
ops worker runs the scheduled sync jobs (the OSU-MGR OpenSearch update first)
from that queue on its own host and reports to Slack. See
[ops-scheduler.md](ops-scheduler.md).

All run from the same `fiesta/backend/` image; the role is just the command. One API
process serves every node listed in `configurations/fiesta.yaml`; `FIESTA_NODE`
(comma-separated keys/slugs, empty = all) narrows the set a process serves.

## Multiple nodes on one instance

Set `FIESTA_NODE` to a comma-separated list (e.g. `magic,karar,cdr`) and the
compose stack runs one API + one worker for every listed node plus one frontend
per node, all against shared infrastructure. Isolation per node: its own
OpenSearch index, S3 prefix, procrastinate job queue, and node-scoped
contribution rows in Postgres; user accounts are shared (one EarthRef login
works on every node). Concurrent start-up is safe — `fiesta init` serializes
schema migrations behind a Postgres advisory lock. In front of it all, route
each node's hostname (e.g. `karar.earthref.org`) to that node's frontend
container, whose nginx proxies `<base>v2/` to the API (`BACKEND_HOST`, default
`api`); the node is named in the path, so one API serves them all.

## Several nodes on one hostname

The alternative to a hostname per node is a path prefix per node on one
hostname (`dev.earthref.org/MagIC/`, `/CDR/`, ...; eventually
`earthref.org/MagIC/`). Two ways to get there — see development.md, "Base
paths and the multi-node layout":

- one frontend container with `FIESTA_NODES=magic,cdr,...` serves every
  listed node under `/<Key>/` from a build at `/` (what `make up` runs); the
  reverse proxy forwards the whole hostname to it;
- one build per node with `BASE_PATH=/MagIC/` (a build arg; what
  `deploy-fiesta.sh` does for the static bundles), each behind its own
  prefix location.

Open tabs move onto a new deploy by themselves. Every build writes
`<base>version.json` (`{"build": "<short SHA>"}`) and inlines the same id;
the SPA polls the file every minute (`src/lib/use-update-available.ts`) and,
once it differs, a hidden tab reloads at once, an active user's next link click
becomes a full page load, and a tab left visible and idle for five minutes gets
a toast counting a minute down into a reload (Reload / Postpone an hour; any
input retreats it). Whatever serves the static bundles should send
`version.json` with `Cache-Control: no-store` (the nginx image does); the
poller also adds a cache-busting query string.

Moving the FIESTA nodes from `dev.earthref.org/<Node>/` to
`earthref.org/<Node>/` at cutover is then a reverse-proxy change only: the
images, base paths, and containers stay the same.

## External infrastructure (Postgres, OpenSearch, S3 outside compose)

The compose stack is for development. A deployment normally points the app
processes at existing services instead; nothing else about the app changes.

| Setting | Notes |
|---|---|
| `FIESTA_DATABASE_URL` | SQLAlchemy form or a plain libpq URL (`postgresql://u:p@host:1523/fiesta?sslmode=verify-full&sslrootcert=system&target_session_attrs=read-write`). libpq params are translated for asyncpg and passed through to procrastinate. |
| `FIESTA_DB_SHARED_SCHEMA` | Schema for the shared `users` table (default `public`). Each node's tables live in a schema named after its slug. |
| `FIESTA_OPENSEARCH_URL` | `https://user:pass@host:9400` — scheme and credentials come from the URL. `FIESTA_OPENSEARCH_VERIFY_CERTS` / `FIESTA_OPENSEARCH_CA_CERTS` for TLS. |
| `FIESTA_INDEX_PREFIX` | Prepended to every node's `search.index`. **Set it whenever the cluster is shared** (e.g. `fiesta-`): `fiesta rebuild` deletes and recreates the node's index, and the legacy Meteor apps use indices named plainly `magic`, `cdr`, `karar`, `kdd`. |
| `FIESTA_S3_ENDPOINT` | Leave empty for AWS S3; set for RustFS or other S3-compatible stores. |
| `FIESTA_S3_BUCKET` | One shared bucket for all nodes, each under a `<slug>/` key prefix (AWS bucket names are global, so the YAML's `magic` is not available there). Unset = one bucket per node as named in the YAML. |
| `FIESTA_S3_ACCESS_KEY` / `FIESTA_S3_SECRET_KEY` / `FIESTA_S3_REGION` | An IAM user scoped to that bucket only. |
| `FIESTA_NODE_CONFIG_SOURCE` | `db` (default): serve each node's published revision from Postgres (`fiesta init` imports `configurations/`; the admin UI drafts and publishes). `files`: the YAML only, admin node editing off — for a local stack running this checkout's YAML against another environment's database. |
| `FIESTA_CONTRIBUTIONS_MODE` | Overrides `api.contributions_mode` in `configurations/fiesta.yaml` (`source` until the cutover from Meteor: FIESTA mirrors each node's data source and refuses user writes). `public`: people contribute through FIESTA; local stacks set it. Per-node exceptions: `source,karar=public`. See [data-sources.md](data-sources.md). |
| `FIESTA_SOURCES_DIR` | Where the per-node sync scripts are (default: `configurations/sources/` beside the config directory); the admin page's Data source tab and the ops worker look for `<slug>.py` there. |
| `FIESTA_NODE_CACHE_DIR` | Where published node trees are unpacked (default: a `fiesta-node-config` dir under the system temp dir). |
| `FIESTA_CONFIG_PUBLISH` | Where a publication is written in the repository: `none` (default), `files` (this checkout's `configurations/`; local dev) or `github` (production). |
| `FIESTA_GITHUB_TOKEN` / `FIESTA_GITHUB_REPO` / `FIESTA_GITHUB_BASE_BRANCH` / `FIESTA_GITHUB_PR_LABEL` / `FIESTA_GITHUB_AUTO_MERGE` | For `github`: a fine-grained token with Contents + Pull requests write on `earthref/FIESTA` (default repo), base `main`, PR label `internal`; auto-merge needs "Allow auto-merge" on the repository. The worker commits to `node-config/<slug>` and opens or updates one PR per node. |

### Schema per node

Postgres holds one schema per node (`magic`, `cdr`, ...) for the contribution
workflow tables and one shared schema for accounts. `fiesta init` migrates
each node's schema separately (each keeps its own `alembic_version`), so a
multi-node Postgres has one schema per node and one `users` table. This is
what lets a node's developers be granted access to just their node:
`fiesta/scripts/pg-node-readonly-role.sql` creates such a role.

Local compose databases created before this layout have their tables in
`public`; run `make clean` once to start from an empty volume.

## Environment

Infrastructure/secrets come from `FIESTA_*` env vars (see
`fiesta/backend/fiesta/settings.py`): `FIESTA_DATABASE_URL`, `FIESTA_OPENSEARCH_URL`,
`FIESTA_S3_ENDPOINT/ACCESS_KEY/SECRET_KEY`, `FIESTA_SECRET_KEY`,
`FIESTA_SMTP_*` (the API mails sign-in links itself, so it needs SMTP too, not
only the worker), `FIESTA_CORS_ORIGINS`, the sign-in providers'
`FIESTA_{GOOGLE,MICROSOFT,GITHUB,ORCID}_CLIENT_ID/_SECRET` with
`FIESTA_OAUTH_REDIRECT_BASE`, and `FIESTA_SIGN_IN_ORIGINS` on any host other than
`api.site_url`'s (docs/api.md "Authentication"; a provider without
both values is simply not offered), and for the ops worker and its
watchdog `FIESTA_SLACK_BOT_TOKEN` (optionally `FIESTA_OPS_CONFIG_FILE`).
Everything node-specific lives in the YAML, not in env vars.

Run `fiesta init` once per deploy (idempotent): applies Alembic migrations,
the procrastinate schema, and ensures the bucket + search index exist.

## The outbox worker

`fiesta outbox-worker` drains every served node's outbox (the events a saved
revision, a publication or a reference update commits with it): it validates
the revision, indexes its search docs and prunes the stale ones. How it stays
up on a large contribution (MagIC 16798: 775k docs, a 46-minute reindex):

- **Leases, short transactions.** An event is claimed in a transaction of its
  own (`outbox.locked_until`, `claimed_by`, the attempt counted), worked on with
  no transaction or connection held, and finished in another. A lease is renewed
  every minute while the work runs and expires `FIESTA_OUTBOX_LEASE_SECONDS`
  (600) after the last renewal, so a killed worker's event is claimed again.
- **Retries.** A failed event backs off (`FIESTA_OUTBOX_RETRY_SECONDS`, 60,
  doubling to `FIESTA_OUTBOX_RETRY_MAX_SECONDS`, 6 h) and is given up after
  `FIESTA_OUTBOX_MAX_ATTEMPTS` (5): left incomplete with its `error`, its
  contribution's `indexing_status` `failed`, logged once at ERROR. It no longer
  blocks anything. To retry a given-up event:
  `UPDATE <schema>.outbox SET attempts = 0, next_attempt_at = NULL, error = NULL WHERE id = …`.
- **Child processes.** Each event runs in a child process; a large one (its
  revision file over `FIESTA_OUTBOX_LARGE_BYTES`, 32 MB) in a fresh child of its
  own, so its memory goes back when it finishes and an OOM kill loses that one
  attempt, not the worker. Small events reuse a child for a few events.
- **Lanes.** Every node has its own loop over `FIESTA_OUTBOX_CONCURRENCY` (2)
  shared small-event children, and large events go through one lane of their
  own, one at a time across all nodes. A huge MagIC reindex no longer holds up
  GEOMAGIA's queue, or MagIC's small events.

Run it as its own systemd unit beside `fiesta-worker` (paths as the API's unit
has them):

```ini
# /etc/systemd/system/fiesta-outbox.service
[Unit]
Description=FIESTA outbox worker (validation, search indexing)
After=network-online.target

[Service]
WorkingDirectory=/srv/fiesta/current/fiesta/backend
# The API unit's EnvironmentFile (this path is illustrative).
EnvironmentFile=/srv/fiesta/fiesta.env
Environment=FIESTA_CONFIG_FILE=../../configurations/fiesta.yaml
ExecStart=/srv/fiesta/current/fiesta/backend/.venv/bin/fiesta outbox-worker
Restart=always
RestartSec=5
MemoryMax=4G
# An OOM kill takes the child that ran out, never the unit: the worker records
# the failed attempt and carries on.
OOMPolicy=continue
KillMode=control-group

[Install]
WantedBy=multi-user.target
```

`deploy-fiesta.sh` restarts it after `fiesta init`, as it does `fiesta-worker`;
restarting mid-event is safe (the lease expires and the event is claimed
again). `fiesta worker` no longer starts the outbox: before this the outbox ran
as an unsupervised child of `fiesta worker`, so an OOM kill of a reindex took
the job worker down with it and nothing restarted the outbox.

Deletes and updates over a contribution's docs (the stale-doc prune, a
deletion, workflow flags, a reference) run as OpenSearch server-side tasks
(`wait_for_completion=false`) that the worker polls for up to 45 minutes, so
no request times out while the work goes on. The OpenSearch user needs
`cluster:monitor/task/get` for that; without it the worker logs a warning
once and follows a delete by counting the docs it has left, and cannot confirm
an update's result. Each indexing run stamps its docs with a generation
(`summary.contribution._index_gen`, a keyword `fiesta init` / the worker map on
an existing index) and then deletes the contribution's docs of any other
generation, or none, so it never holds the set of a contribution's doc ids.

## Disaster recovery / migration

Postgres backups and the revision bucket are both required. Restore the database
first into an isolated environment, attach the matching immutable bucket objects,
and verify references before exposing the API:

```sh
fiesta init             # apply compatible schema migrations
fiesta verify-storage   # checks retained revisions, manifests and file checksums
fiesta rebuild --yes    # rebuild search only, then switch its alias
fiesta drain-outbox     # retry pending work
```

Retain database base backups and WAL archives for PITR, the corresponding S3 object
versions, deployment configuration and application image. Never expire objects
referenced by retained revisions. `fiesta rebuild` preserves users, settings and
workspace permissions; it cannot recover lost Postgres state from contribution
manifests. See [storage and migration](storage-and-migration.md) for migration and cutover gates.

## The production deploy script

The production rollout (`/srv/fiesta/bin/deploy-fiesta.sh` on the `fiesta-ct`
runner — not in this repo) predates Phase A: it still starts a per-node uvicorn
process per node and proxies `/api`. It must change to run **one**
`uvicorn fiesta.apps.api:create_app` with
`FIESTA_CONFIG_FILE=config/fiesta.yaml` (optionally `FIESTA_NODE` to narrow the
set), proxy `<base>v2/` to that single process instead of `/api`, and build each
node's SPA with `VITE_NODE=<slug>` (or serve `fiesta-env.js` per node) so the
frontend resolves its node and API origin. This is tracked in
[OPERATOR_TODO](OPERATOR_TODO.md).

## Crawlers: page heads, robots.txt, sitemaps, llms.txt

The SPA renders in the browser, so a crawler that runs no JavaScript (most AI
crawlers) sees only the shell. The shell's `index.html` therefore includes,
by server-side include (SSI), an API-rendered `<head>` (title, description,
canonical link, JSON-LD) and a plain-HTML body for the requested path
(`fiesta.apps.routers.seo`, docs/api.md "Node-less routes"). The frontend
image's `nginx.conf.template` does all of this. **Whatever serves the static
bundles in production must do the same**, or the includes stay inert comments
and the default `<title>` shows:

```nginx
# The SPA location (per node: location /MagIC/ { ... }): process the shell's includes.
ssi on;

# The fragments the includes ask for (<base>v2/seo/...): fail fast, plain text.
location /MagIC/v2/seo/ {
    proxy_pass http://127.0.0.1:8000/v2/seo/;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-Prefix /MagIC/;
    proxy_set_header Accept-Encoding "";   # SSI splices bytes as-is; never gzip
    proxy_connect_timeout 1s;
    proxy_read_timeout 5s;
}

# Every <base>v2/ proxy also sends the base path, for the API's public URLs.
proxy_set_header X-Forwarded-Prefix /MagIC/;

# Files crawlers fetch by name.
location = /robots.txt { proxy_pass http://127.0.0.1:8000/v2/robots.txt; proxy_set_header Host $host; }
location = /llms.txt   { proxy_pass http://127.0.0.1:8000/v2/llms.txt;   proxy_set_header Host $host; }
location ~ ^/([^/]+)/(sitemap\.xml|llms\.txt)$ {
    rewrite ^/([^/]+)/(.+)$ /v2/$1/$2 break;
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Prefix /MagIC/;
}
```

The `Host` header decides indexing: only requests for the host of `api.site_url`
(`configurations/fiesta.yaml`, `https://earthref.org`) are indexable. Any other
host (dev.earthref.org, localhost) gets `noindex` on every page and a
`Disallow: /` robots.txt, while canonical links, sitemaps and JSON-LD always
name `https://earthref.org/<Key>/...`. If the API is down, pages still load
(the includes' stubs) after at most the 1 s connect timeout.

## Production notes

- Put the frontend's nginx (or any reverse proxy) in front of the API and
  route `<base>v2/*` to it — the SPA calls `/v2/{node}/...` on its own origin.
- Set a strong `FIESTA_SECRET_KEY`; tokens are HS256 JWTs.
- OpenSearch: single index per node, created automatically with mappings from
  `fiesta/search/index.py`; re-run `fiesta rebuild` after mapping changes.
