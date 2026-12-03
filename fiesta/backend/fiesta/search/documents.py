"""Indexing contribution documents into the node index."""

import asyncio
import logging
import uuid
from collections.abc import Iterable

from opensearchpy import AsyncOpenSearch, TransportError
from opensearchpy import ConnectionError as TransitError
from opensearchpy.helpers import async_bulk

from fiesta.domain.summarize import doc_id

logger = logging.getLogger(__name__)

# Seconds a bulk request may take: a chunk of a large contribution's docs (500,
# each with its rows) outlasts the client's 10 s default on a remote cluster,
# which failed a whole `fiesta rebuild` (dev MagIC, 2026-11-19).
BULK_TIMEOUT = 120
# A bulk request's size: the helper's 100 MB default is a body a proxy in front
# of the cluster may refuse or fail to buffer.
BULK_BYTES = 10 * 1024 * 1024
# A bulk call that fails in transit (a timeout, a dropped connection, a 5xx or
# 429 from the cluster or its proxy: nginx answered one request of a dev MagIC
# rebuild with a 500, 2026-11-19) is sent again after each of these waits, in
# seconds. Its actions carry their ids, so repeating them changes nothing.
BULK_RETRY_WAITS = (5, 20, 60)
BULK_RETRY_STATUS = {429, 500, 502, 503, 504}
# Actions taken from the iterable per bulk call: a generator's docs are built
# only as their chunk is sent, so a large contribution is never held whole
# (MagIC 19767's 109k docs, held at once by the outbox's reindex, took 1 GB
# on top of the parsed file; that left fiesta-ct unresponsive).
BULK_CHUNK = 500


async def bulk(client: AsyncOpenSearch, actions: Iterable[dict], **options) -> None:
    """Send index / delete actions BULK_CHUNK at a time, consuming ACTIONS as
    it goes; each chunk again on a failure in transit (BULK_RETRY_WAITS). Any
    other error, and the last, is raised (the chunks before it stay sent)."""
    chunk: list[dict] = []
    for action in actions:
        chunk.append(action)
        if len(chunk) >= BULK_CHUNK:
            await _bulk_chunk(client, chunk, **options)
            chunk = []
    if chunk:
        await _bulk_chunk(client, chunk, **options)


async def _bulk_chunk(client: AsyncOpenSearch, actions: list[dict], **options) -> None:
    for wait in (*BULK_RETRY_WAITS, None):
        try:
            await async_bulk(
                client,
                actions,
                chunk_size=500,
                max_chunk_bytes=BULK_BYTES,
                request_timeout=BULK_TIMEOUT,
                **options,
            )
            return
        except TransportError as error:
            # A connection error (a timeout too) has no HTTP status.
            transient = isinstance(error, TransitError) or error.status_code in BULK_RETRY_STATUS
            if wait is None or not transient:
                raise
            logger.warning("bulk request failed (%s); again in %s s", error, wait)
            await asyncio.sleep(wait)


# The keyword field each indexing run of a contribution stamps on its docs; the
# run then deletes the contribution's docs without its value (stale records, and
# docs written before the field existed). Mapped in fiesta.search.index.
GENERATION_FIELD = "summary.contribution._index_gen"
# Seconds a by-query task (a delete or update over a contribution's docs) may
# run on the server: MagIC 16798's 775k docs take minutes, far past a request's
# 10 s default, and a timed-out request used to leave the task running anyway.
BY_QUERY_DEADLINE = 45 * 60
# Seconds between looks at a running task: from the first, doubling to the last.
TASK_POLL = (0.5, 10.0)
_task_access = True


def contribution_query(contribution_id: int) -> dict:
    return {"term": {"summary.contribution.id": contribution_id}}


async def index_contribution_docs(
    client: AsyncOpenSearch,
    index: str,
    contribution_id: int,
    docs: Iterable[dict],
    prune: bool = True,
) -> None:
    """Write a contribution's docs, then delete its stale ones. DOCS may be a
    generator: each is built only as its bulk chunk is sent.

    Doc ids are deterministic, so a write replaces a doc in place. Every doc
    this run writes carries a new generation (GENERATION_FIELD); once all are
    written, a delete-by-query removes the contribution's docs of any other
    generation, or none (written before generations). Stale docs go after the
    write, never before it, so a failure leaves the contribution searchable,
    and no set of ids is held (775k of them for MagIC 16798). Without `prune`
    (an index being rebuilt, which has no older docs) nothing is deleted."""
    counters: dict[str, int] = {}
    generation = uuid.uuid4().hex

    def actions():
        for doc in docs:
            ordinal = counters.get(doc["type"], 0)
            counters[doc["type"]] = ordinal + 1
            if (block := doc.get("summary", {}).get("contribution")) is not None:
                block["_index_gen"] = generation
            yield {
                "_op_type": "index",
                "_index": index,
                "_id": doc_id(contribution_id, doc["type"], ordinal),
                "_source": doc,
            }

    await bulk(client, actions())
    if not prune:
        return
    # The written docs are searchable before the prune looks.
    await client.indices.refresh(index=index)
    await by_query(
        client,
        "delete_by_query",
        index,
        {
            "query": {
                "bool": {
                    "filter": [contribution_query(contribution_id)],
                    "must_not": [{"term": {GENERATION_FIELD: generation}}],
                }
            }
        },
    )


async def by_query(client: AsyncOpenSearch, operation: str, index: str, body: dict) -> dict:
    """Run a delete_by_query / update_by_query as a server-side task and wait
    for it (up to BY_QUERY_DEADLINE), so no request outlives a timeout while
    the work goes on. Its failures are raised. Without `cluster:monitor/task/get`
    on the cluster (the production role may lack it), a delete is followed by
    counting the docs it has left, and an update's result is not confirmed."""
    global _task_access
    started = await getattr(client, operation)(
        index=index,
        body=body,
        conflicts="proceed",
        refresh=True,
        wait_for_completion=False,
    )
    task = started["task"]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + BY_QUERY_DEADLINE
    wait = TASK_POLL[0]
    while True:
        if _task_access:
            try:
                status = await client.tasks.get(task_id=task)
            except TransportError as error:
                if error.status_code != 403:
                    raise
                _task_access = False
                logger.warning(
                    "OpenSearch refused cluster:monitor/task/get; by-query tasks are "
                    "followed by counting their docs (grant it to confirm their results)"
                )
            else:
                if status.get("completed"):
                    if status.get("error"):
                        raise RuntimeError(f"{operation} task {task} failed: {status['error']}")
                    result = status.get("response") or {}
                    if result.get("failures"):
                        raise RuntimeError(
                            f"{operation} task {task} failed: {result['failures'][:1]}"
                        )
                    return result
        if not _task_access:
            if operation != "delete_by_query":
                return {}
            left = (await client.count(index=index, body={"query": body["query"]}))["count"]
            if not left:
                return {}
        if loop.time() > deadline:
            raise TimeoutError(f"{operation} task {task} still running after {BY_QUERY_DEADLINE} s")
        await asyncio.sleep(wait)
        wait = min(wait * 2, TASK_POLL[1])


async def delete_contribution_docs(
    client: AsyncOpenSearch, index: str, contribution_id: int
) -> None:
    await by_query(client, "delete_by_query", index, {"query": contribution_query(contribution_id)})


async def update_contribution_flags(
    client: AsyncOpenSearch, index: str, contribution_id: int, flags: dict
) -> None:
    """Update workflow flags (_is_activated, _is_latest, ...) on every doc of
    a contribution without re-summarizing."""
    script_lines = [
        f"ctx._source.summary.contribution['{key}'] = params['{key}'];" for key in flags
    ]
    await by_query(
        client,
        "update_by_query",
        index,
        {
            "query": contribution_query(contribution_id),
            "script": {"source": " ".join(script_lines), "params": flags, "lang": "painless"},
        },
    )


async def set_contribution_reference(
    client: AsyncOpenSearch, index: str, contribution_id: int, reference: dict
) -> None:
    """Set `summary.contribution._reference` (publication metadata) on every
    doc of a contribution without re-summarizing."""
    await by_query(
        client,
        "update_by_query",
        index,
        {
            "query": contribution_query(contribution_id),
            "script": {
                "source": "ctx._source.summary.contribution._reference = params.reference;",
                "params": {"reference": reference},
                "lang": "painless",
            },
        },
    )
