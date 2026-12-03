"""The search-indexing outbox: leases, retries and recovery (fiesta.services.outbox).

Run with FIESTA_INTEGRATION=1 against the isolated Compose services (`make
test-integration`); uses the seeded contributions and leaves them indexed.
"""

import logging
import os

import pytest
from sqlalchemy import select, text, update

pytestmark = pytest.mark.skipif(
    os.getenv("FIESTA_INTEGRATION") != "1", reason="requires isolated Docker integration stack"
)

NODE = "cdr"


@pytest.fixture
async def stack():
    """The node, and a clean slate of process-wide clients afterwards (each
    test runs on its own event loop)."""
    from fiesta.db.session import get_engine, get_sessionmaker
    from fiesta.nodeconfig import get_deployment
    from fiesta.search.client import get_opensearch
    from fiesta.services.seed import require_local

    require_local()
    yield get_deployment().node_for(NODE)
    await get_opensearch().close()
    await get_engine().dispose()
    get_opensearch.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


async def indexed_contributions(node, n):
    from fiesta.db.models import Contribution
    from fiesta.db.session import get_sessionmaker

    async with get_sessionmaker(node.node.slug)() as session:
        ids = list(
            (
                await session.execute(
                    select(Contribution.id)
                    .where(
                        Contribution.head_revision.is_not(None),
                        Contribution.deleted_at.is_(None),
                    )
                    .order_by(Contribution.id)
                    .limit(n)
                )
            ).scalars()
        )
    assert len(ids) == n, f"the {NODE} seeds have fewer than {n} contributions"
    return ids


async def add_event(node, contribution_id, kind="index"):
    from fiesta.db.models import Contribution, Outbox
    from fiesta.db.session import get_sessionmaker

    async with get_sessionmaker(node.node.slug)() as session:
        contribution = await session.get(Contribution, contribution_id)
        event = Outbox(
            contribution_id=contribution_id, revision_id=contribution.head_revision, kind=kind
        )
        session.add(event)
        await session.commit()
        return event.id


async def event_row(node, event_id):
    from fiesta.db.models import Outbox
    from fiesta.db.session import get_sessionmaker

    async with get_sessionmaker(node.node.slug)() as session:
        return await session.get(Outbox, event_id)


async def contribution_row(node, contribution_id):
    from fiesta.db.models import Contribution
    from fiesta.db.session import get_sessionmaker

    async with get_sessionmaker(node.node.slug)() as session:
        return await session.get(Contribution, contribution_id)


async def settle(node, contribution_ids):
    """Give up on whatever a test left pending, then index the contributions
    once more, so later tests (and settle_seed_events) find them clean."""
    from fiesta.db.models import Outbox
    from fiesta.db.session import get_sessionmaker
    from fiesta.services.outbox import drain

    async with get_sessionmaker(node.node.slug)() as session:
        await session.execute(
            update(Outbox)
            .where(Outbox.contribution_id.in_(contribution_ids), Outbox.completed_at.is_(None))
            .values(completed_at=text("now()"), error="test cleanup")
        )
        await session.commit()
    for cid in contribution_ids:
        await add_event(node, cid)
    assert (await drain(node, contribution_ids=contribution_ids))["failed"] == 0


async def drop_connections():
    """Terminate every other Postgres connection, as the proxies' idle cut
    did to the outbox's (dev, 2026-12): the pool's idle connections die."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from fiesta.settings import get_settings

    settings = get_settings()
    engine = create_async_engine(
        settings.sqlalchemy_url,
        connect_args=settings.sqlalchemy_connect_args(),
        poolclass=NullPool,
    )
    try:
        async with engine.connect() as connection:
            await connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                    " WHERE datname = current_database() AND pid <> pg_backend_pid()"
                    " AND backend_type = 'client backend'"
                )
            )
    finally:
        await engine.dispose()


async def test_connection_drop_mid_index_keeps_the_attempt(stack, monkeypatch):
    from fiesta.services import outbox

    node = stack
    (cid,) = await indexed_contributions(node, 1)
    event_id = await add_event(node, cid)
    real = outbox.index_parsed

    async def dropped(*args, **kwargs):
        await drop_connections()
        raise ConnectionError("connection is closed")

    try:
        monkeypatch.setattr(outbox, "index_parsed", dropped)
        assert await outbox.drain(node, contribution_ids=[cid]) == {"completed": 0, "failed": 1}
        event = await event_row(node, event_id)
        assert event.completed_at is None
        assert event.attempts == 1, "the claim's attempt is committed before indexing"
        assert "connection is closed" in event.error
        assert event.locked_until is None and event.next_attempt_at is not None
        assert (await contribution_row(node, cid)).indexing_status == "failed"
        # Backing off: the worker's loop leaves it; an explicit drain does not.
        assert await outbox.claim(node, "probe", contribution_ids=[cid]) is None

        async def survived(*args, **kwargs):
            await drop_connections()
            return await real(*args, **kwargs)

        monkeypatch.setattr(outbox, "index_parsed", survived)
        assert await outbox.drain(node, contribution_ids=[cid]) == {"completed": 1, "failed": 0}
        event = await event_row(node, event_id)
        assert event.completed_at is not None and event.error is None
        assert event.attempts == 2
        assert (await contribution_row(node, cid)).indexing_status == "indexed"
    finally:
        monkeypatch.setattr(outbox, "index_parsed", real)
        await settle(node, [cid])


async def test_expired_lease_is_claimed_again(stack):
    from fiesta.db.models import Outbox
    from fiesta.db.session import get_sessionmaker
    from fiesta.services import outbox

    node = stack
    (cid,) = await indexed_contributions(node, 1)
    event_id = await add_event(node, cid)
    try:
        dead = await outbox.claim(node, "worker-killed-mid-event", contribution_ids=[cid])
        assert dead.id == event_id and dead.attempts == 1
        # While its lease lives, no other worker takes the event.
        assert await outbox.drain(node, contribution_ids=[cid]) == {"completed": 0, "failed": 0}
        assert (await event_row(node, event_id)).completed_at is None
        # The worker was killed: its lease lapses and is never renewed.
        async with get_sessionmaker(node.node.slug)() as session:
            await session.execute(
                update(Outbox)
                .where(Outbox.id == event_id)
                .values(locked_until=text("now() - interval '1 second'"))
            )
            await session.commit()
        assert await outbox.drain(node, contribution_ids=[cid]) == {"completed": 1, "failed": 0}
        event = await event_row(node, event_id)
        assert event.completed_at is not None
        assert event.attempts == 2 and event.claimed_by != "worker-killed-mid-event"
        # The dead worker's late report changes nothing.
        assert await outbox.finish(node, dead) is False
        assert await outbox.fail(node, dead, "too late") is False
        assert (await event_row(node, event_id)).error is None
    finally:
        await settle(node, [cid])


async def test_gives_up_after_max_attempts_and_drains_the_rest(stack, monkeypatch, caplog):
    from fiesta.services import outbox
    from fiesta.settings import get_settings

    node = stack
    broken, healthy = await indexed_contributions(node, 2)
    monkeypatch.setattr(get_settings(), "outbox_max_attempts", 3)
    real = outbox.index_parsed

    async def failing(node_, contribution, *args, **kwargs):
        if contribution.id == broken:
            raise RuntimeError("simulated indexing failure")
        return await real(node_, contribution, *args, **kwargs)

    stuck = await add_event(node, broken)
    try:
        monkeypatch.setattr(outbox, "index_parsed", failing)
        caplog.set_level(logging.WARNING, logger="fiesta.services.outbox")
        later = []
        for _ in range(3):
            later.append(await add_event(node, healthy))
            result = await outbox.drain(node, contribution_ids=[broken, healthy])
            assert result == {"completed": 1, "failed": 1}
        event = await event_row(node, stuck)
        assert event.attempts == 3 and event.completed_at is None
        assert event.next_attempt_at is None and "simulated" in event.error
        assert (await contribution_row(node, broken)).indexing_status == "failed"
        given_up = [r for r in caplog.records if "given up" in r.getMessage()]
        assert len(given_up) == 1 and given_up[0].levelno == logging.ERROR
        for event_id in later:
            assert (await event_row(node, event_id)).completed_at is not None
        # Given up: never claimed again, and it no longer holds back a later event.
        last = await add_event(node, healthy)
        assert await outbox.drain(node, contribution_ids=[broken, healthy]) == {
            "completed": 1,
            "failed": 0,
        }
        assert (await event_row(node, stuck)).attempts == 3
        assert (await event_row(node, last)).completed_at is not None
    finally:
        monkeypatch.setattr(outbox, "index_parsed", real)
        await settle(node, [broken, healthy])


async def test_duplicate_events_complete_together(stack, monkeypatch):
    from fiesta.services import outbox

    node = stack
    (cid,) = await indexed_contributions(node, 1)
    events = [await add_event(node, cid) for _ in range(3)]
    runs = []
    real = outbox.index_parsed

    async def counted(*args, **kwargs):
        runs.append(1)
        return await real(*args, **kwargs)

    try:
        monkeypatch.setattr(outbox, "index_parsed", counted)
        assert await outbox.drain(node, contribution_ids=[cid]) == {"completed": 1, "failed": 0}
        assert len(runs) == 1, "one reindex stands in for its duplicates"
        for event_id in events:
            assert (await event_row(node, event_id)).completed_at is not None
    finally:
        monkeypatch.setattr(outbox, "index_parsed", real)
        await settle(node, [cid])


def _killed(*args):
    """A child process OOM-killed mid-event."""
    import signal

    os.kill(os.getpid(), signal.SIGKILL)


async def file_sizes(node, contribution_ids):
    from fiesta.db.models import Revision
    from fiesta.db.session import get_sessionmaker
    from fiesta.services.outbox import file_size

    async with get_sessionmaker(node.node.slug)() as session:
        sizes = {}
        for cid in contribution_ids:
            contribution = await contribution_row(node, cid)
            sizes[cid] = await session.scalar(
                select(file_size()).where(Revision.id == contribution.head_revision)
            )
        return sizes


async def wait_until(check, seconds=60.0):
    import asyncio

    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while not await check():
        assert loop.time() < deadline, "timed out"
        await asyncio.sleep(0.2)


async def test_huge_event_does_not_block_the_rest(stack, monkeypatch):
    import asyncio

    from fiesta.nodeconfig import get_deployment
    from fiesta.services import outbox
    from fiesta.settings import get_settings

    node = stack
    other = get_deployment().node_for("karar")
    ids = await indexed_contributions(node, 4)
    sizes = await file_sizes(node, ids)
    huge = max(ids, key=sizes.get)
    small = min(ids, key=sizes.get)
    others = await file_sizes(other, await indexed_contributions(other, 4))
    elsewhere = min(others, key=others.get)
    # Only `huge` is over the threshold: it takes the large lane, the others
    # their nodes' small lanes.
    threshold = max(sizes[small], others[elsewhere])
    assert sizes[huge] > threshold, (sizes, others)
    monkeypatch.setattr(get_settings(), "outbox_large_bytes", threshold)
    monkeypatch.setattr(outbox, "POLL_SECONDS", 0.2)
    monkeypatch.setattr(outbox, "NODES_SECONDS", 0.5)
    release = asyncio.Event()
    started = asyncio.Event()
    real = outbox.index_parsed

    async def slow(node_, contribution, *args, **kwargs):
        if node_.node.slug == node.node.slug and contribution.id == huge:
            started.set()
            await release.wait()
        return await real(node_, contribution, *args, **kwargs)

    monkeypatch.setattr(outbox, "index_parsed", slow)
    stuck = await add_event(node, huge)
    worker = asyncio.create_task(outbox.serve(in_process=True, references_too=False))
    try:
        await asyncio.wait_for(started.wait(), 60)
        same_node = await add_event(node, small)
        other_node = await add_event(other, elsewhere)

        async def both_done():
            return (await event_row(node, same_node)).completed_at is not None and (
                await event_row(other, other_node)
            ).completed_at is not None

        await wait_until(both_done)
        assert (await event_row(node, stuck)).completed_at is None, "still indexing"
        release.set()

        async def huge_done():
            return (await event_row(node, stuck)).completed_at is not None

        await wait_until(huge_done)
    finally:
        release.set()
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        monkeypatch.setattr(outbox, "index_parsed", real)
        await settle(node, ids)
        await settle(other, [elsewhere])


async def test_child_process_runs_an_event_and_its_death_is_recorded(stack):
    from fiesta.services import outbox

    node = stack
    (cid,) = await indexed_contributions(node, 1)
    lane = outbox.Lane("large", 1, 1)
    try:
        first = await add_event(node, cid)
        async with lane.slot() as slot:
            claimed = await outbox.claim(node, "test", contribution_ids=[cid])
            assert claimed.id == first
            assert await lane.run(slot, node, claimed) == "completed"
        assert (await event_row(node, first)).completed_at is not None

        second = await add_event(node, cid)
        async with lane.slot() as slot:
            claimed = await outbox.claim(node, "test", contribution_ids=[cid])
            assert await lane.run(slot, node, claimed, target=_killed) == "failed"
        event = await event_row(node, second)
        assert event.completed_at is None and event.attempts == 1
        assert "process died" in event.error and event.locked_until is None
        # The lane takes a new child for the next event.
        async with lane.slot() as slot:
            claimed = await outbox.claim(node, "test", contribution_ids=[cid], due_only=False)
            assert claimed.id == second
            assert await lane.run(slot, node, claimed) == "completed"
        assert (await event_row(node, second)).attempts == 2
    finally:
        lane.close()
        await settle(node, [cid])


async def count_docs(node, contribution_id, query=None):
    from fiesta.search.client import get_opensearch

    client = get_opensearch()
    await client.indices.refresh(index=node.search_index)
    body = {"query": query or {"term": {"summary.contribution.id": contribution_id}}}
    return (await client.count(index=node.search_index, body=body))["count"]


async def test_reference_failure_does_not_queue_a_second_reindex(stack, monkeypatch):
    import uuid

    from fiesta.db.models import Contribution, DoiReference, Outbox
    from fiesta.db.session import get_sessionmaker
    from fiesta.search import documents
    from fiesta.services import outbox, references

    node = stack
    (cid,) = await indexed_contributions(node, 1)
    doi = f"10.9999/OUTBOX-{uuid.uuid4().hex[:8]}".upper()
    reference = {"doi": doi, "citation": "Outbox test reference"}
    sessions = get_sessionmaker(node.node.slug)
    async with sessions() as session:
        contribution = await session.get(Contribution, cid)
        original_doi = contribution.reference_doi
        contribution.reference_doi = doi
        session.add(DoiReference(doi=doi, status="ok", reference=reference))
        await session.commit()

    async def events():
        async with sessions() as session:
            return list(
                (
                    await session.execute(
                        select(Outbox.kind).where(
                            Outbox.contribution_id == cid, Outbox.completed_at.is_(None)
                        )
                    )
                ).scalars()
            )

    real = documents.set_contribution_reference

    async def unreachable(*args, **kwargs):
        raise TimeoutError("update_by_query timed out")

    try:
        monkeypatch.setattr(documents, "set_contribution_reference", unreachable)
        reindex = await add_event(node, cid)
        await references.update_contributions({doi: reference})
        assert await events() == ["index"], "the pending reindex reads the reference"
        async with sessions() as session:
            await session.execute(
                update(Outbox).where(Outbox.id == reindex).values(completed_at=text("now()"))
            )
            await session.commit()
        # Nothing pending: only the reference update is queued, once.
        await references.update_contributions({doi: reference})
        await references.update_contributions({doi: reference})
        assert await events() == ["reference"]
        assert (await contribution_row(node, cid)).indexing_status == "indexed"

        monkeypatch.setattr(documents, "set_contribution_reference", real)
        indexed = []
        real_index = outbox.index_parsed

        async def counted(*args, **kwargs):
            indexed.append(1)
            return await real_index(*args, **kwargs)

        monkeypatch.setattr(outbox, "index_parsed", counted)
        assert await outbox.drain(node, contribution_ids=[cid]) == {"completed": 1, "failed": 0}
        assert not indexed, "a reference event is not a reindex"
        query = {
            "bool": {
                "filter": [
                    {"term": {"summary.contribution.id": cid}},
                    {"term": {"summary.contribution._reference.doi.raw": doi}},
                ]
            }
        }
        assert await count_docs(node, cid, query) == await count_docs(node, cid) > 0
    finally:
        async with sessions() as session:
            contribution = await session.get(Contribution, cid)
            contribution.reference_doi = original_doi
            await session.delete(await session.get(DoiReference, doi))
            await session.commit()
        await settle(node, [cid])


async def test_generation_prune_removes_only_stale_docs(stack):
    from fiesta.search.client import get_opensearch
    from fiesta.services import outbox

    node = stack
    (cid,) = await indexed_contributions(node, 1)
    client = get_opensearch()
    index = node.search_index
    stranger = 990_000_000 + cid  # another contribution's doc, which no prune touches
    try:
        await add_event(node, cid)
        assert (await outbox.drain(node, contribution_ids=[cid]))["failed"] == 0
        current = await count_docs(node, cid)
        assert current > 0
        planted = {
            # Written before generations: no _index_gen.
            "legacy": {"type": "sites", "summary": {"contribution": {"id": cid}}},
            "older-run": {
                "type": "sites",
                "summary": {"contribution": {"id": cid, "_index_gen": "an-older-run"}},
            },
            "stranger": {"type": "sites", "summary": {"contribution": {"id": stranger}}},
        }
        for name, doc in planted.items():
            await client.index(index=index, id=f"outbox-test-{name}-{cid}", body=doc)
        assert await count_docs(node, cid) == current + 2

        await add_event(node, cid)
        assert (await outbox.drain(node, contribution_ids=[cid]))["failed"] == 0
        assert await count_docs(node, cid) == current
        for name in ("legacy", "older-run"):
            assert not await client.exists(index=index, id=f"outbox-test-{name}-{cid}")
        assert await count_docs(node, stranger) == 1
        # Every current doc carries the run's generation, and search hides it.
        hits = (
            await client.search(
                index=index,
                body={"query": {"term": {"summary.contribution.id": cid}}, "size": 1},
            )
        )["hits"]["hits"]
        assert hits[0]["_source"]["summary"]["contribution"]["_index_gen"]
    finally:
        await client.delete(index=index, id=f"outbox-test-stranger-{cid}", ignore=(404,))
        await settle(node, [cid])
