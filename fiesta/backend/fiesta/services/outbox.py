"""Poll committed Postgres events; retries never depend on an external queue write.

An event is worked in three steps, none of which holds a transaction (or a
connection) across OpenSearch work:

1. claim: one short transaction picks the oldest due, unleased, incomplete
   event whose contribution no other worker holds (SKIP LOCKED), leases it
   (`locked_until`, `claimed_by`) and counts the attempt, then commits, so the
   attempt survives whatever follows;
2. process: derive the validation artifacts (recorded in a short transaction
   of their own), read and parse the revision file and index it, with nothing
   held; the lease is renewed meanwhile (`renewing`);
3. finish or fail: a short transaction completes the event (and the pending
   duplicates for the same revision before it) or schedules the next attempt
   with exponential backoff, giving up after `outbox_max_attempts`.

A worker that dies leaves its lease to expire, which makes the event
claimable again. Before this, one transaction lasted the whole reindex: a
46-minute MagIC reindex outlived the proxies' 30-minute idle cut, its commit
failed and rolled back the attempt count with it, and the event was retried
forever (dev, 2026-12).
"""

import asyncio
import logging
import os
import socket
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import BigInteger, cast, exists, func, or_, select, update
from sqlalchemy.orm import aliased

from fiesta.db.models import Contribution, Outbox, Revision, User
from fiesta.db.session import get_sessionmaker
from fiesta.domain.parse import ParseError, parse_text
from fiesta.search.client import get_opensearch
from fiesta.search.documents import delete_contribution_docs, set_contribution_reference
from fiesta.search.index import ensure_index
from fiesta.services import references
from fiesta.services.contributions import (
    derive_artifacts,
    index_parsed,
    latest_validation,
    record_artifacts,
)
from fiesta.services.revisions import digest, locked
from fiesta.settings import get_settings
from fiesta.storage import Storage

logger = logging.getLogger(__name__)

# Seconds between lease renewals while an event is worked on.
RENEW_SECONDS = 60
# The longest error text kept on an event.
ERROR_CHARS = 4000


def worker_id() -> str:
    """`claimed_by` of this process's leases."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


@dataclass(frozen=True)
class Claim:
    id: int
    contribution_id: int
    revision_id: str | None
    kind: str
    attempts: int
    owner: str
    # The revision's canonical file size in bytes (0 when unknown).
    size: int = 0
    # The newest pending event this run stands in for: the same contribution
    # and revision, enqueued before the claim (so before the run reads the
    # contribution), completed with it.
    upto: int = 0


def file_size():
    """SQL: the size of an event's revision's canonical file, from the
    revision snapshot (`files[canonical].size`), 0 when unknown."""
    canonical = func.json_extract_path_text(Revision.snapshot, "canonical")
    return func.coalesce(
        cast(
            func.json_extract_path_text(Revision.snapshot, "files", canonical, "size"),
            BigInteger,
        ),
        0,
    )


async def claim(
    node,
    owner: str,
    *,
    contribution_ids=None,
    exclude=(),
    due_only: bool = True,
    max_size: int | None = None,
    min_size: int | None = None,
) -> Claim | None:
    """Lease the oldest claimable event, in a short transaction of its own.

    Claimable: incomplete, fewer than `outbox_max_attempts` attempts, no live
    lease, and no other event of its contribution under a live lease (one
    contribution is worked on by one worker at a time: a second would race
    its stale-doc prune). With DUE_ONLY, an event backing off
    (`next_attempt_at` ahead) waits; an explicit `drain` retries it at once.
    MAX_SIZE / MIN_SIZE pick a lane by the revision file's size."""
    settings = get_settings()
    other = aliased(Outbox)
    busy = exists().where(
        other.contribution_id == Outbox.contribution_id,
        other.id != Outbox.id,
        other.completed_at.is_(None),
        other.locked_until > func.now(),
    )
    size = file_size()
    conditions = [
        Outbox.completed_at.is_(None),
        Outbox.attempts < settings.outbox_max_attempts,
        or_(Outbox.locked_until.is_(None), Outbox.locked_until <= func.now()),
        ~busy,
    ]
    if contribution_ids is not None:
        conditions.append(Outbox.contribution_id.in_(list(contribution_ids)))
    if exclude:
        conditions.append(Outbox.id.not_in(list(exclude)))
    if due_only:
        conditions.append(
            or_(Outbox.next_attempt_at.is_(None), Outbox.next_attempt_at <= func.now())
        )
    if max_size is not None:
        conditions.append(size <= max_size)
    if min_size is not None:
        conditions.append(size > min_size)
    async with get_sessionmaker(node.node.slug)() as session:
        row = (
            await session.execute(
                select(Outbox, size.label("size"))
                .outerjoin(Revision, Revision.id == Outbox.revision_id)
                .where(*conditions)
                .order_by(Outbox.id)
                .with_for_update(of=Outbox, skip_locked=True)
                .limit(1)
            )
        ).first()
        if row is None:
            return None
        event, size_bytes = row
        # Two workers can pick two events of one contribution at once: the
        # contribution's row lock orders them, and the second sees the first's
        # lease once it commits.
        await locked(session, event.contribution_id)
        taken = await session.scalar(
            select(
                exists().where(
                    Outbox.contribution_id == event.contribution_id,
                    Outbox.id != event.id,
                    Outbox.completed_at.is_(None),
                    Outbox.locked_until > func.now(),
                )
            )
        )
        if taken:
            await session.rollback()
            return Claim(event.id, event.contribution_id, None, "busy", 0, "")
        same = [
            Outbox.contribution_id == event.contribution_id,
            Outbox.revision_id.is_not_distinct_from(event.revision_id),
            Outbox.completed_at.is_(None),
            # A reference update does not stand in for a reindex.
            *([Outbox.kind == "reference"] if event.kind == "reference" else []),
        ]
        upto, rederive = (
            await session.execute(
                select(func.max(Outbox.id), func.bool_or(Outbox.kind == "process")).where(*same)
            )
        ).one()
        kind = "process" if rederive else event.kind
        event.attempts += 1
        event.claimed_by = owner
        event.locked_until = func.now() + timedelta(seconds=settings.outbox_lease_seconds)
        await session.commit()
        return Claim(
            id=event.id,
            contribution_id=event.contribution_id,
            revision_id=event.revision_id,
            kind=kind,
            attempts=event.attempts,
            owner=owner,
            size=int(size_bytes or 0),
            upto=max(upto or 0, event.id),
        )


async def renew(node, claimed: Claim) -> bool:
    """Extend the lease; False when it is no longer this worker's."""
    seconds = get_settings().outbox_lease_seconds
    async with get_sessionmaker(node.node.slug)() as session:
        result = await session.execute(
            update(Outbox)
            .where(
                Outbox.id == claimed.id,
                Outbox.claimed_by == claimed.owner,
                Outbox.completed_at.is_(None),
            )
            .values(locked_until=func.now() + timedelta(seconds=seconds))
        )
        await session.commit()
        return result.rowcount == 1


@asynccontextmanager
async def renewing(node, claimed: Claim, every: float = RENEW_SECONDS):
    """Renew CLAIMED's lease every EVERY seconds while the block runs. A
    failed renewal (the database unreachable for a moment) is logged and
    tried again; the lease is long enough to outlast a few."""

    async def loop():
        while True:
            await asyncio.sleep(every)
            try:
                if not await renew(node, claimed):
                    logger.warning("outbox event %s: lease lost", claimed.id)
                    return
            except Exception as exc:
                logger.warning("outbox event %s: lease renewal failed: %s", claimed.id, exc)

    task = asyncio.create_task(loop())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def backoff(attempts: int) -> timedelta:
    settings = get_settings()
    seconds = settings.outbox_retry_seconds * 2 ** max(attempts - 1, 0)
    return timedelta(seconds=min(seconds, settings.outbox_retry_max_seconds))


async def finish(node, claimed: Claim) -> bool:
    """Complete CLAIMED in a short transaction; with its contribution still at
    the event's revision, mark it indexed and complete the pending duplicates
    it stood in for (the same revision, `id <= claimed.upto`). False when the
    lease was lost to another worker, which then owns the event."""
    async with get_sessionmaker(node.node.slug)() as session:
        contribution = await locked(session, claimed.contribution_id)
        event = await session.get(Outbox, claimed.id, with_for_update=True)
        if event.claimed_by != claimed.owner or event.completed_at is not None:
            await session.rollback()
            return False
        done = func.now()
        event.completed_at = done
        event.locked_until = None
        event.next_attempt_at = None
        event.error = None
        if event.revision_id == contribution.head_revision:
            if event.kind != "reference":
                contribution.indexing_status = "indexed"
            duplicates = select(Outbox.id).where(
                Outbox.contribution_id == event.contribution_id,
                Outbox.revision_id == event.revision_id,
                Outbox.id != event.id,
                Outbox.id <= claimed.upto,
                Outbox.completed_at.is_(None),
                or_(Outbox.locked_until.is_(None), Outbox.locked_until <= func.now()),
                # A reference update does not stand in for a reindex.
                *([Outbox.kind == "reference"] if event.kind == "reference" else []),
            )
            ids = list(
                (await session.execute(duplicates.with_for_update(skip_locked=True))).scalars()
            )
            if ids:
                await session.execute(
                    update(Outbox)
                    .where(Outbox.id.in_(ids))
                    .values(completed_at=done, error=None, locked_until=None)
                )
        await session.commit()
        return True


async def fail(node, claimed: Claim, error: str, *, kind: str | None = None) -> bool:
    """Record a failed attempt in a short transaction: the next waits a
    backoff; after `outbox_max_attempts` the event is given up (left
    incomplete with its error, never claimed again) and logged once. KIND
    replaces the event's (a reindex whose validation is already recorded
    retries as `index`). True when the event was given up."""
    max_attempts = get_settings().outbox_max_attempts
    async with get_sessionmaker(node.node.slug)() as session:
        contribution = await locked(session, claimed.contribution_id)
        event = await session.get(Outbox, claimed.id, with_for_update=True)
        if event.claimed_by != claimed.owner or event.completed_at is not None:
            await session.rollback()
            return False
        event.error = error[:ERROR_CHARS]
        event.locked_until = None
        if kind:
            event.kind = kind
        gave_up = event.attempts >= max_attempts
        event.next_attempt_at = None if gave_up else func.now() + backoff(event.attempts)
        if event.revision_id == contribution.head_revision and event.kind != "reference":
            contribution.indexing_status = "failed"
        await session.commit()
    if gave_up:
        logger.error(
            "outbox event %s (%s contribution %s) given up after %s attempts: %s",
            claimed.id,
            node.node.slug,
            claimed.contribution_id,
            event.attempts,
            error,
        )
    else:
        logger.warning("outbox event %s will retry: %s", claimed.id, error)
    return gave_up


def _parse(box: list) -> object:
    """Parse the revision file in BOX (popped, so its bytes go as soon as they
    are decoded)."""
    return parse_text(box.pop().decode("utf-8"))


async def read_parsed(node, entry: dict):
    """The parsed revision file of a snapshot ENTRY, or the error that stopped
    its parse; parsed in a thread so the event loop keeps renewing the lease."""
    raw = await Storage.for_node(node).get_bytes(entry["key"])
    if digest(raw) != entry["sha256"]:
        raise RuntimeError("stored file checksum does not match revision")
    box = [raw]
    del raw
    try:
        return await asyncio.to_thread(_parse, box), None
    except (ParseError, UnicodeDecodeError) as exc:
        return None, str(exc)


async def process(node, claimed: Claim) -> str:
    """Work on a claimed event and finish or fail it: "completed", "failed",
    "superseded" (its revision is no longer the head; a newer event indexes)
    or "lost" (the lease went to another worker)."""
    sessions = get_sessionmaker(node.node.slug)
    async with sessions() as session:
        event = await session.get(Outbox, claimed.id)
        contribution = await session.get(Contribution, claimed.contribution_id)
        if event.revision_id != contribution.head_revision:
            await session.rollback()
            return "superseded" if await finish(node, claimed) else "lost"
        removed = bool(contribution.deleted_at or not contribution.head_revision)
        # A `process` event (a new revision) derives its validation; an
        # `index` one only when the revision has none yet.
        derive = not removed and (
            claimed.kind == "process"
            or claimed.kind != "reference"
            and await latest_validation(session, contribution.id) is None
        )
        revision = None if removed else await session.get(Revision, contribution.head_revision)
        contributor = await session.get(User, contribution.contributor_id)
        reference = await references.lookup(session, contribution.reference_doi)
        session.expunge_all()
    # No transaction or connection is held from here to finish / fail.
    recorded = False
    try:
        client = get_opensearch()
        if removed:
            await ensure_index(client, node.search_index)
            await delete_contribution_docs(client, node.search_index, contribution.id)
            return "completed" if await finish(node, claimed) else "lost"
        if claimed.kind == "reference":
            # Only the publication metadata, set on the docs already indexed.
            if reference is not None:
                await set_contribution_reference(
                    client, node.search_index, contribution.id, reference
                )
            return "completed" if await finish(node, claimed) else "lost"
        entry = revision.snapshot["files"][revision.snapshot["canonical"]]
        parsed, parse_error = await read_parsed(node, entry)
        if derive:
            artifacts = await derive_artifacts(
                node, contribution, contributor, revision, parsed, parse_error
            )
            async with sessions() as session:
                current = await locked(session, contribution.id)
                if current.head_revision != revision.id:
                    await session.rollback()
                    return "superseded" if await finish(node, claimed) else "lost"
                record_artifacts(session, current, artifacts)
                await session.commit()
            recorded = True
        await ensure_index(client, node.search_index)
        if parsed is None:
            await delete_contribution_docs(client, node.search_index, contribution.id)
        else:
            await index_parsed(node, contribution, contributor, parsed, reference)
        del parsed
        return "completed" if await finish(node, claimed) else "lost"
    except Exception as exc:
        # Validation already recorded is durable: only the indexing retries.
        kind = "index" if claimed.kind != "reference" and (recorded or not derive) else None
        try:
            await fail(node, claimed, f"{type(exc).__name__}: {exc}", kind=kind)
        except Exception as recording:
            # The lease expires and the event is claimed again.
            logger.warning("outbox event %s: failure not recorded: %s", claimed.id, recording)
        return "failed"


async def drain(node, limit=100, contribution_ids=None, *, due_only=False):
    """Process up to LIMIT pending events, oldest first, in this process; with
    CONTRIBUTION_IDS, only those contributions' events (a caller waiting on its
    own work leaves an unrelated backlog to the worker). An event backing off
    is retried at once unless DUE_ONLY; each event is tried once per call."""
    completed = failed = 0
    seen: list[int] = []
    owner = worker_id()
    for _ in range(limit):
        claimed = await claim(
            node, owner, contribution_ids=contribution_ids, exclude=seen, due_only=due_only
        )
        if claimed is None:
            break
        seen.append(claimed.id)
        if claimed.kind == "busy":
            continue
        async with renewing(node, claimed):
            outcome = await process(node, claimed)
        if outcome == "completed":
            completed += 1
        elif outcome == "failed":
            failed += 1
    return {"completed": completed, "failed": failed}


# --- the worker: lanes of child processes ------------------------------------

# Events a small-lane child runs before it is replaced (its memory returned).
SMALL_TASKS_PER_CHILD = 20
# Seconds an idle loop waits before it looks for work again.
POLL_SECONDS = 2.0
# Seconds between looks at the served nodes (published ones join, removed go).
NODES_SECONDS = 10.0

_child_loop: asyncio.AbstractEventLoop | None = None


def _child_init() -> None:
    """A child process's set-up: logging, and one event loop for every event
    it runs (the engine, the search client and the node config cache are
    bound to it)."""
    global _child_loop
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    _child_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(_child_loop)


def _child_run(slug: str, claimed: Claim) -> str:
    """Entry point of a child: process one claimed event of node SLUG."""
    if _child_loop is None:
        _child_init()
    return _child_loop.run_until_complete(_child_process(slug, claimed))


async def _child_process(slug: str, claimed: Claim) -> str:
    from fiesta.nodeconfig import get_deployment
    from fiesta.services.node_config import maybe_refresh

    await maybe_refresh()
    return await process(get_deployment().node_for(slug), claimed)


class Slot:
    """One child process at a time, replaced after TASKS_PER_CHILD events or
    when it dies."""

    def __init__(self, tasks_per_child: int):
        self.tasks_per_child = tasks_per_child
        self.executor = None

    async def run(self, target, *args):
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor
        from concurrent.futures.process import BrokenProcessPool

        if self.executor is None:
            self.executor = ProcessPoolExecutor(
                max_workers=1,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=_child_init,
                max_tasks_per_child=self.tasks_per_child,
            )
        try:
            return await asyncio.get_running_loop().run_in_executor(self.executor, target, *args)
        except BrokenProcessPool:
            self.close()
            raise

    def close(self) -> None:
        if self.executor is not None:
            self.executor.shutdown(wait=False, cancel_futures=True)
            self.executor = None


class Lane:
    """SLOTS child processes shared by the loops that feed the lane; with
    IN_PROCESS (tests), events run in this process instead."""

    def __init__(self, name: str, slots: int, tasks_per_child: int, in_process: bool = False):
        self.name = name
        self.in_process = in_process
        self.free: asyncio.Queue[Slot] = asyncio.Queue()
        self.slots = [Slot(tasks_per_child) for _ in range(slots)]
        for slot in self.slots:
            self.free.put_nowait(slot)

    @asynccontextmanager
    async def slot(self):
        """A free slot, held while the caller claims and runs one event (so no
        lease ticks while an event waits for a child)."""
        slot = await self.free.get()
        try:
            yield slot
        finally:
            self.free.put_nowait(slot)

    async def run(self, slot: Slot, node, claimed: Claim, target=_child_run) -> str:
        """Run CLAIMED in SLOT's child, renewing its lease from here; a child
        that dies (an OOM kill) fails the attempt, which backs off."""
        from concurrent.futures.process import BrokenProcessPool

        async with renewing(node, claimed):
            if self.in_process:
                return await process(node, claimed)
            try:
                return await slot.run(target, node.node.slug, claimed)
            except BrokenProcessPool as exc:
                logger.error(
                    "outbox event %s (%s lane): the child process died: %s",
                    claimed.id,
                    self.name,
                    exc,
                )
                await fail(node, claimed, f"the worker process died ({self.name} lane): {exc}")
                return "failed"

    def close(self) -> None:
        for slot in self.slots:
            slot.close()


def _node(slug):
    from fiesta.nodeconfig import get_deployment

    return next((n for n in get_deployment().node_list if n.node.slug == slug), None)


async def node_loop(slug: str, lane: Lane, owner: str, large_bytes: int) -> None:
    """Node SLUG's small events, one at a time per free slot of LANE, until the
    node is no longer served."""
    while (node := _node(slug)) is not None:
        worked = False
        try:
            async with lane.slot() as slot:
                claimed = await claim(node, owner, max_size=large_bytes)
                if claimed is not None and claimed.kind != "busy":
                    await lane.run(slot, node, claimed)
                worked = claimed is not None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("outbox loop for %s: %s", slug, exc)
        if not worked:
            await asyncio.sleep(POLL_SECONDS)


async def large_loop(lane: Lane, owner: str, large_bytes: int) -> None:
    """Every node's large events (revision file over LARGE_BYTES), one at a
    time, taking the nodes in turn so none waits behind another's backlog."""
    from fiesta.nodeconfig import get_deployment

    turn = 0
    while True:
        worked = False
        try:
            async with lane.slot() as slot:
                nodes = get_deployment().node_list
                for k in range(len(nodes)):
                    node = nodes[(turn + k) % len(nodes)]
                    claimed = await claim(node, owner, min_size=large_bytes)
                    if claimed is None or claimed.kind == "busy":
                        continue
                    turn = (turn + k + 1) % len(nodes)
                    await lane.run(slot, node, claimed)
                    worked = True
                    break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("outbox large lane: %s", exc)
        if not worked:
            await asyncio.sleep(POLL_SECONDS)


async def reference_loop() -> None:
    """Fetch due reference DOIs and set them on their contributions' docs."""
    while True:
        try:
            await references.drain()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("reference fetch failed: %s", exc)
        await asyncio.sleep(POLL_SECONDS)


async def serve(in_process: bool = False, references_too: bool = True):
    """Drain every served node's outbox, forever, and fetch due reference
    DOIs. One loop per node over a shared lane of small-event children, and
    one lane for large events, so neither a huge contribution nor a busy node
    holds up the rest; nodes published in the admin UI join (and changed
    configs apply) within a refresh interval. IN_PROCESS runs events in this
    process (tests)."""
    from fiesta.nodeconfig import get_deployment
    from fiesta.services.node_config import maybe_refresh

    settings = get_settings()
    owner = worker_id()
    small = Lane("small", settings.outbox_concurrency, SMALL_TASKS_PER_CHILD, in_process)
    large = Lane("large", 1, 1, in_process)
    loops: dict[str, asyncio.Task] = {}
    others = [asyncio.create_task(large_loop(large, owner, settings.outbox_large_bytes))]
    if references_too:
        others.append(asyncio.create_task(reference_loop()))
    try:
        while True:
            try:
                await maybe_refresh()
            except Exception as exc:
                logger.warning("node configuration refresh failed: %s", exc)
            served = {n.node.slug for n in get_deployment().node_list}
            for slug, task in list(loops.items()):
                if slug not in served or task.done():
                    if task.done() and not task.cancelled() and task.exception():
                        logger.error("outbox loop for %s stopped: %s", slug, task.exception())
                    task.cancel()
                    del loops[slug]
            for slug in served - loops.keys():
                loops[slug] = asyncio.create_task(
                    node_loop(slug, small, owner, settings.outbox_large_bytes)
                )
            await asyncio.sleep(NODES_SECONDS)
    finally:
        tasks = [*loops.values(), *others]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        small.close()
        large.close()
