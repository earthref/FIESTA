from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from fiesta.apps.deps import NodeDep
from fiesta.nodeconfig import get_deployment
from fiesta.plugins import active_plugins

router = APIRouter(prefix="/config", tags=["Configuration"])


@router.get("")
async def get_config(node: NodeDep) -> dict:
    """A node's public configuration: its identity and branding, search levels and filters, data
    model versions, pages, enabled plugins and their options. This is what the web app builds
    itself from."""
    config = node.public_config()
    # Plugins may contribute extra search tabs and per-plugin UI options.
    plugins = active_plugins(node)
    config["search_levels"] += [
        node.public_level(lvl) for plugin in plugins for lvl in plugin.search_levels(node)
    ]
    config["plugins"] = {plugin.name: plugin.frontend_config(node) for plugin in plugins}
    # Every node this API serves (keys): the SPA links its portal bar to their
    # instances next to itself when it is not on a production host.
    config["deployment_nodes"] = [n.node.key for n in get_deployment().node_list]
    # Nodes production does not serve a web app for: the portal bar leaves them out.
    config["hidden_nodes"] = [n.node.key for n in get_deployment().node_list if not n.serves_web]
    return config


@router.get("/assets/{path:path}")
async def get_asset(node: NodeDep, path: str) -> FileResponse:
    """A static file of the node, such as a news image, by its path under the node's assets."""
    file = node.asset_path(path)
    if file is None:
        raise HTTPException(404, f"no asset {path!r}")
    return FileResponse(file, headers={"Cache-Control": "public, max-age=3600"})


@router.get("/pages/{slug}")
async def get_page(node: NodeDep, slug: str) -> dict:
    """A content page of the node (About, Help, ...): `{slug, title, menu, icon, html}`. 404 for a
    page the node does not list. Sanitize `html` before rendering it."""
    page = node.page(slug)
    if page is None:
        raise HTTPException(404, f"no page {slug!r}")
    return {**page.model_dump(), "html": node.load_page_html(slug)}


@router.get("/data-models/{version}")
async def get_data_model(node: NodeDep, version: str) -> dict:
    """The full data model of a node for one version: its tables and columns with their types,
    validations and descriptions. 404 for an unknown version."""
    try:
        return node.load_data_model(version)
    except KeyError:
        raise HTTPException(404, f"unknown data model version {version!r}") from None


@router.get("/vocabularies/controlled")
async def get_controlled_vocabularies(node: NodeDep) -> dict:
    """The node's controlled vocabularies, by name: `{label, database_column, items}`. A column
    validated against one accepts only its items."""
    return node.load_controlled_vocabularies()


@router.get("/vocabularies/suggested")
async def get_suggested_vocabularies(node: NodeDep) -> dict:
    """The node's suggested vocabularies, in the same shape as the controlled ones. Their items are
    offered when editing but other values are accepted."""
    return node.load_suggested_vocabularies()


@router.get("/vocabularies/plugins")
async def get_plugin_vocabularies(node: NodeDep) -> dict:
    """The controlled vocabularies active plugins supply for `cv()` checks the
    node's own lists lack (method codes), in the controlled list's shape plus
    `case_insensitive`: the grid editor's pulldowns and client checks."""
    return {
        name: {
            "label": vocabulary.label or name,
            "case_insensitive": vocabulary.case_insensitive,
            "items": [
                {"item": item, "label": vocabulary.labels.get(item) or None}
                for item in sorted(vocabulary.items)
            ],
        }
        for plugin in active_plugins(node)
        for name, vocabulary in plugin.vocabularies(node).items()
    }
