"""The FIESTA API: one FastAPI process serving every node in the deployment.

/v2/{repository}/... is FIESTA's own API (what the SPA talks to); /v1 is the
legacy api.earthref.org contract kept unchanged for existing clients
(routers/v1.py). `{repository}` is a node key or slug in any case (MagIC,
magic). Node-less v2 routes: /v2/health-check, /v2/auth/*. The session and
NodeDep dependencies resolve the node from that path segment, so every
node-scoped router below is mounted once for all nodes."""

from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse
from fastapi.routing import APIRoute
from sqlalchemy import text

from fiesta.apps.deps import NodeDep, SessionDep
from fiesta.apps.routers import (
    admin,
    assistance,
    auth,
    basemap,
    config,
    contact,
    import_formats,
    imports,
    portal,
    private,
    search,
    searches,
    seo,
    source,
    upgrade,
    v1,
    workspaces,
)
from fiesta.nodeconfig import get_deployment
from fiesta.search.client import get_opensearch
from fiesta.services import node_config
from fiesta.settings import get_settings
from fiesta.storage import Storage


@asynccontextmanager
async def lifespan(app: FastAPI):
    from fiesta.jobs.app import get_job_app

    await node_config.refresh_deployment(force=True)
    for node in get_deployment().node_list:
        await Storage.for_node(node).ensure_bucket()
    async with get_job_app().open_async():
        yield
    await get_opensearch().close()


def _require_plugin(name: str):
    """Router dependency: 404 unless the resolved node activates the plugin."""
    from fiesta.plugins import active_plugins

    async def check(node: NodeDep) -> None:
        if all(plugin.name != name for plugin in active_plugins(node)):
            raise HTTPException(404, f"plugin {name!r} is not enabled for {node.node.key}")

    return check


# The Scalar page over /v2/openapi.json, the same renderer as the legacy
# /v1/docs; its `data-url="openapi.json"` resolves beside it, under any proxy prefix.
DOCS_HTML = Path(__file__).with_name("v2_docs.html")
DESCRIPTION = """\
One API for every EarthRef.org data repository (node): each node's routes are
under `/v2/{repository}/...`, where `{repository}` is a node key or slug in any
case (`MagIC`, `magic`). `GET /v2/health-check` lists the nodes served here.

Public reads need no credentials. Private routes take a Bearer token (from the
`/v2/auth` sign-in routes) or HTTP Basic with an EarthRef email or handle.

# Versions

This is version 2 of the API, and where new features are added.
[Version 1](../v1/docs), the original MagIC API, is still served unchanged under
`/v1` for the scripts that use it.
"""
# Sidebar order and what each group is for. Every plugin's routes are in "Plugins",
# whose description lists the plugins that have routes (`plugins_tag`).
TAGS = [
    {
        "name": "Health",
        "description": "Whether the API and the services behind it are up. For monitoring; no "
        "credentials needed.",
    },
    {
        "name": "Authentication",
        "description": "Signing in and managing the signed-in account. People sign in without a "
        "password, by an emailed one-time link or an external provider (ORCID, Google, Microsoft "
        "or GitHub, where configured), and receive a Bearer token. Scripts and service accounts "
        "use the password login or HTTP Basic. Also here: the account's profile, email, password "
        "and saved settings.",
    },
    {
        "name": "Configuration",
        "description": "What a node is: its identity and branding, search levels and filters, "
        "data models, vocabularies and content pages. Public and cacheable. The web app builds "
        "itself from these, and a client can use the data model and vocabularies to prepare or "
        "check a contribution.",
    },
    {
        "name": "Search",
        "description": "Searching a node's published data and reading contributions. A search "
        "runs at one level (`contribution`, or a level of the node's hierarchy such as sites or "
        "samples) and returns summary documents. Companion routes give filter counts, map "
        "points, histograms and the matching rows as a download. The contribution routes return "
        "one contribution's summary, versions, table pages and file. Everything here is public; "
        "a private contribution is readable with its `private_key`.",
    },
    {
        "name": "Saved Searches",
        "description": "Short links to searches. The search page saves its state and gets an id "
        "to carry in a URL, and anyone with the link can open it. Node admins can see how the "
        "node's saved searches are used.",
    },
    {
        "name": "Private Workspace",
        "description": "A signed-in contributor's own contributions: creating a draft, uploading "
        "or editing its file, validation, attachments, revisions and publication.\n\n"
        "Writes are saved as revisions with optimistic concurrency. Send the revision the change "
        "started from (`If-Match` or `expected_revision`) and an idempotency key "
        "(`Idempotency-Key` or `request_key`): a conflicting edit is refused, not merged, and a "
        "retry is safe. Published content is never edited in place; a correction is a new "
        "version. While a node is in data-source mode these writes are refused with a 409.",
    },
    {
        "name": "Assistance Requests",
        "description": "Requests from a contributor to the node's admins about one contribution: "
        "to approve a new version, reassign it, help with validation, or anything else. A "
        "contribution has at most one open request. An admin resolves it with a note, or the "
        "requester withdraws it.",
    },
    {
        "name": "Import Templates",
        "description": "Saved settings of the upload page's import step, per user and node, to "
        "reuse for the next file with the same layout.",
    },
    {
        "name": "Import Formats",
        "description": "File formats a node's plugins can convert to its text format, such as "
        "lab instrument output. Listing the formats, their example files and detecting a file's "
        "format are public; converting needs a login. The converted text goes on to the private "
        "workspace's import.",
    },
    {
        "name": "Upgrade",
        "description": "Upgrades contribution text written for an older data model version to "
        "the node's latest, with a report of what changed. Needs a login.",
    },
    {
        "name": "Shared Workspaces",
        "description": "Groups of people who work on contributions together. The owner controls "
        "membership; editors may save the workspace's contributions and viewers may read them.",
    },
    {
        "name": "Portal",
        "description": "Views across every node, for the EarthRef portal: contributors and cited "
        "publications with their counts per node, per-node statistics, and the list of nodes. "
        "Public data only.",
    },
    {
        "name": "Contact",
        "description": 'The "Email Us" form: a message, with an optional screenshot, to the '
        "EarthRef webmaster. Open to anyone, signed in or not.",
    },
    {
        "name": "Basemaps",
        "description": "Map data the web app draws with its results: basemap images for "
        "thumbnails, tectonic plates, geologic provinces and undersea feature names. The images "
        "and feature names are fetched from their upstream services once a day and cached.",
    },
    {
        "name": "Data Source",
        "description": "For a node that mirrors another database instead of taking public "
        "contributions. A sync script sends changed records here as a node admin, reads back "
        "checkpoints to tell what has changed, and reports its runs. Node admins only.",
    },
    {
        "name": "Administration",
        "description": "Managing accounts and nodes. A node's configuration is edited as a "
        "draft, validated, and published as a new revision, with history and rollback. Super "
        "admins manage accounts and create nodes; node admins manage the nodes they administer.",
    },
]
PLUGINS_TAG = "Plugins"


def plugin_title(name: str) -> str:
    """ "pmag-plots" -> "Pmag Plots": how a plugin is named in the docs."""
    return name.replace("-", " ").replace("_", " ").title()


def plugins_tag(plugins: list) -> dict:
    """The "Plugins" group: what plugins are, and one line for each that has routes."""
    lines = [
        f"- **{plugin_title(p.name)}** (`{p.name}`): {p.description}"
        for p in sorted(plugins, key=lambda p: p.name)
    ]
    return {
        "name": PLUGINS_TAG,
        "description": "Node-specific science. A node switches plugins on in its configuration, "
        "and a plugin's routes, under `/v2/{repository}/plugins/<name>/`, answer only for the "
        "nodes that enable it (404 otherwise). Each operation here is titled with its plugin."
        "\n\n" + "\n".join(lines),
    }


def create_app() -> FastAPI:
    deployment = get_deployment()
    settings = get_settings()
    app = FastAPI(
        title=deployment.title,
        version="1.0.0",
        description=DESCRIPTION,
        openapi_tags=list(TAGS),  # the Plugins group is appended below
        license_info={"name": "MIT License", "url": "https://opensource.org/licenses/MIT"},
        lifespan=lifespan,
        root_path=settings.fastapi_root_path,
        docs_url=None,  # Scalar, below, in place of Swagger UI
        redoc_url=None,
        openapi_url="/v2/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # The SPA names an authenticated download (fetched, not linked) by it,
        # and tells the user when Download Results stopped at its cap.
        expose_headers=["Content-Disposition", "X-Download-Truncated"],
    )
    # Compress responses for clients that accept gzip (search results, plot
    # data and downloads are JSON or text and shrink 3-5x). Level 6: nearly
    # level 9's ratio at a third of its CPU. A response that already carries
    # Content-Encoding (the pmag-plots cache serves its own gzip) passes as is.
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6)

    @app.middleware("http")
    async def current_node_config(request, call_next):
        # Nodes published in the admin UI (by any API process) are served
        # within node_config.REFRESH_SECONDS.
        await node_config.maybe_refresh()
        return await call_next(request)

    @app.get("/v2/docs", include_in_schema=False)
    async def docs() -> HTMLResponse:
        return HTMLResponse(DOCS_HTML.read_text())

    @app.get("/v2/health-check", tags=["Health"], summary="Health Check")
    async def health_check(session: SessionDep) -> dict:
        """Whether the database, search and storage answer (`status` is `ok` or `degraded`), and
        the keys of the repositories this API serves."""
        deployment = get_deployment()
        database = search = storage = False
        with suppress(Exception):
            await session.execute(text("SELECT 1"))
            database = True
        with suppress(Exception):
            search = bool(await get_opensearch().ping())
        with suppress(Exception):
            # head_bucket, not list_buckets: production's IAM user is scoped
            # to its one bucket and may not list the account's buckets.
            node_storage = Storage.for_node(deployment.node_list[0])
            async with node_storage.client() as s3:
                await s3.head_bucket(Bucket=node_storage.bucket)
            storage = True
        return {
            "status": "ok" if database and search and storage else "degraded",
            "database": database,
            "search": search,
            "storage": storage,
            "repositories": sorted(n.node.key for n in deployment.node_list),
        }

    # The frozen legacy contract: its own YAML at /v1/openapi.yaml, Koa-style
    # error bodies, and nothing in the /v2 schema.
    v1.install(app)
    app.include_router(v1.router)

    app.include_router(auth.router, prefix="/v2")
    app.include_router(basemap.router, prefix="/v2")
    app.include_router(contact.router, prefix="/v2")
    # Before the /v2/{repository} routers: "admin" is a reserved node slug.
    app.include_router(admin.router, prefix="/v2/admin")
    # Likewise "portal": the cross-node Users and References grids.
    app.include_router(portal.router, prefix="/v2")
    # Likewise "seo", "robots.txt", "llms.txt": what crawlers read.
    app.include_router(seo.router, prefix="/v2")
    for router in (
        config.router,
        search.router,
        searches.router,
        private.router,
        assistance.router,
        imports.router,
        import_formats.router,
        upgrade.router,
        workspaces.router,
        source.router,
        seo.node_router,
    ):
        app.include_router(router, prefix="/v2/{repository}")

    # Plugin routes: every known plugin is mounted once, guarded per request
    # so /v2/cdr/plugins/poles/... is a 404 while MagIC's works -- a node
    # published in the admin UI can activate any of them without a restart.
    # (Unknown plugin names in a node YAML fail here, at startup, and in the
    # admin UI's validation.)
    from fiesta.plugins import active_plugins, all_plugins

    for node in deployment.node_list:
        active_plugins(node)
    routed = []
    for plugin in all_plugins().values():
        plugin_router = plugin.build_router()
        if plugin_router is not None:
            # One "Plugins" group in the docs, each operation titled with its plugin.
            for route in plugin_router.routes:
                if isinstance(route, APIRoute):
                    summary = route.summary or route.name.replace("_", " ").title()
                    route.summary = f"{plugin_title(plugin.name)}: {summary}"
            app.include_router(
                plugin_router,
                prefix=f"/v2/{{repository}}/plugins/{plugin.name}",
                tags=[PLUGINS_TAG],
                dependencies=[Depends(_require_plugin(plugin.name))],
            )
            routed.append(plugin)
    if routed:
        app.openapi_tags.append(plugins_tag(routed))
    return app


# Run with: uvicorn fiesta.apps.api:create_app --factory
