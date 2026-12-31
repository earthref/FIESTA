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

The legacy api.earthref.org contract is still served under `/v1` and is
documented separately at [`/v1/docs`](../v1/docs).
"""
# Sidebar order and one line each; plugin tags (`plugin:<name>`) follow, undescribed.
TAGS = [
    {"name": "health", "description": "Whether the database, search and storage answer."},
    {"name": "auth", "description": "Sign-in (emailed link, OAuth, password) and the account."},
    {"name": "config", "description": "A node's identity, data models and vocabularies."},
    {"name": "search", "description": "Search, contribution retrieval and downloads."},
    {"name": "searches", "description": "Saved searches."},
    {
        "name": "private",
        "description": "The signed-in contributor's workspace: drafts, uploads, "
        "revisions, attachments, publication, assistance requests and import templates.",
    },
    {
        "name": "import",
        "description": "Files a node's plugins convert to its text format on upload.",
    },
    {
        "name": "upgrade",
        "description": "Upgrading contribution text from an older data-model version.",
    },
    {
        "name": "workspaces",
        "description": "Shared workspaces: owners control membership, editors save, viewers read.",
    },
    {
        "name": "portal",
        "description": "Cross-node views for the EarthRef portal: people, references, counts.",
    },
    {"name": "contact", "description": 'The "Email Us" form, sent to the EarthRef webmaster.'},
    {"name": "basemap", "description": "Cached basemap data for the maps and result thumbnails."},
    {"name": "source", "description": "Data-source sync, for node admins."},
    {"name": "admin", "description": "Node and deployment administration."},
]


def create_app() -> FastAPI:
    deployment = get_deployment()
    settings = get_settings()
    app = FastAPI(
        title=deployment.title,
        version="1.0.0",
        description=DESCRIPTION,
        openapi_tags=TAGS,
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

    @app.get("/v2/health-check", tags=["health"])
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
            async with Storage.for_node(deployment.node_list[0]).client() as s3:
                await s3.list_buckets()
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
    for plugin in all_plugins().values():
        plugin_router = plugin.build_router()
        if plugin_router is not None:
            app.include_router(
                plugin_router,
                prefix=f"/v2/{{repository}}/plugins/{plugin.name}",
                tags=[f"plugin:{plugin.name}"],
                dependencies=[Depends(_require_plugin(plugin.name))],
            )
    return app


# Run with: uvicorn fiesta.apps.api:create_app --factory
