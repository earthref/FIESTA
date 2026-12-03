"""Contribution workflow: the one place that coordinates Postgres (state),
object storage (durable record) and OpenSearch (projection).

Used by the private API, the procrastinate worker, and the CLI so behavior is
identical however the workflow is driven.
"""

import gzip
import io
import json
import logging
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from fiesta.db.models import Contribution, ContributionStatus, User, ValidationResult
from fiesta.domain.summarize import summarize_stream
from fiesta.domain.validate import guess_data_model_version, validate_contribution
from fiesta.nodeconfig import NodeConfig
from fiesta.search.client import get_opensearch
from fiesta.search.documents import (
    index_contribution_docs,
)
from fiesta.search.index import ensure_index
from fiesta.storage import Storage, file_key, manifest_key

logger = logging.getLogger(__name__)


def default_filename(node: NodeConfig, contribution_id: int) -> str:
    return f"{node.node.slug}_contribution_{contribution_id}.txt"


def manifest_for(contribution: Contribution, contributor: User) -> dict:
    return {
        "id": contribution.id,
        "node": contribution.node,
        "version": contribution.version,
        "previous_id": contribution.previous_id,
        "contributor": {
            "id": contributor.id,
            "email": contributor.email,
            "name": contributor.name,
            "orcid": contributor.orcid,
        },
        "private_key": str(contribution.private_key),
        "is_activated": contribution.is_activated,
        "is_latest": contribution.is_latest,
        "data_model_version": contribution.data_model_version,
        "reference_doi": contribution.reference_doi,
        "filename": contribution.filename,
        "status": contribution.status.value,
        "created_at": contribution.created_at,
        "updated_at": contribution.updated_at,
        "activated_at": contribution.activated_at,
    }


def contribution_meta(
    contribution: Contribution, contributor: User, reference: dict | None = None
) -> dict:
    """Workflow fields merged into summary.contribution on every search doc;
    `reference` is the DOI's cached publication metadata (services.references)."""
    return {
        "id": contribution.id,
        "version": contribution.version,
        "timestamp": (contribution.activated_at or contribution.updated_at).isoformat(),
        "data_model_version": contribution.data_model_version,
        "_contributor": contributor.name,
        "_contributor_id": contributor.id,
        "_private_key": str(contribution.private_key),
        "_is_activated": contribution.is_activated,
        "_is_latest": contribution.is_latest,
        "_reference": reference
        or ({"doi": contribution.reference_doi} if contribution.reference_doi else {}),
        "_history": {"previous_id": contribution.previous_id},
    }


async def save_manifest(node: NodeConfig, contribution: Contribution, contributor: User) -> None:
    storage = Storage.for_node(node)
    await storage.put_json(manifest_key(contribution.id), manifest_for(contribution, contributor))


async def store_file(node: NodeConfig, contribution: Contribution, data: bytes) -> None:
    raise RuntimeError("Use save_revision in the contribution transaction")


async def load_file(node: NodeConfig, contribution_id: int, filename: str) -> bytes:
    from fiesta.db.session import get_sessionmaker
    from fiesta.services.revisions import revision_file

    async with get_sessionmaker(node.node.slug)() as session:
        contribution = await session.get(Contribution, contribution_id)
        if contribution.head_revision:
            return await revision_file(session, node, contribution)
    return await Storage.for_node(node).get_bytes(file_key(contribution_id, filename))


@lru_cache
def pipeline_hash():
    from fiesta.services.revisions import digest, fingerprint

    root = Path(__file__).resolve().parents[1]
    return fingerprint(
        {str(p.relative_to(root)): digest(p.read_bytes()) for p in sorted(root.rglob("*.py"))}
    )


@dataclass
class Artifacts:
    """What derive_artifacts made of one revision: its validation (stored in
    the bucket) and the contribution state it implies, for record_artifacts
    to commit."""

    revision_id: str
    validation_key: str
    is_valid: bool
    errors: list[dict]
    warnings: list[dict]
    status: ContributionStatus
    error: str | None
    data_model_version: str | None


async def derive_artifacts(
    node, contribution, contributor, revision, parsed, parse_error: str | None = None
) -> Artifacts:
    """Validation survives search failure and is tied to an immutable revision.
    Holds no session: PARSED (or the PARSE_ERROR that stopped it) comes from
    the revision's file, and record_artifacts commits the result in a short
    transaction of its own; the CPU-bound validation and summary run in a
    thread so the event loop (and the outbox's lease renewal) keeps going."""
    import asyncio
    import uuid

    from fiesta.services.revisions import fingerprint

    run_id = str(uuid.uuid4())
    prefix = f"contributions/{contribution.id}/revisions/{revision.id}/artifacts/{run_id}"
    inputs = {
        "data_models": {v: node.load_data_model(v) for v in node.data_model.versions},
        "controlled_vocabularies": node.load_controlled_vocabularies(),
        "suggested_vocabularies": node.load_suggested_vocabularies(),
        "config": node.model_dump(mode="json"),
    }
    inputs_key = f"processing-inputs/{fingerprint(inputs)}.json"
    storage = Storage.for_node(node)
    if not await storage.exists(inputs_key):
        await storage.put_json(inputs_key, inputs)
    provenance = {
        "inputs_key": inputs_key,
        "revision_id": revision.id,
        "snapshot_hash": fingerprint(revision.snapshot),
        "config_hash": fingerprint(node.model_dump(mode="json")),
        "model_hash": fingerprint(node.load_data_model(contribution.data_model_version)),
        "vocabulary_hash": fingerprint(node.load_controlled_vocabularies()),
        "pipeline_version": pipeline_hash(),
        "artifact_schema": 1,
        "plugins": node.features.plugins,
        "created_at": datetime.now(UTC).isoformat(),
    }
    version = contribution.data_model_version
    if parse_error is None:

        def validated():
            version = guess_data_model_version(node, parsed)
            provenance["data_model_version"] = version
            provenance["model_hash"] = fingerprint(node.load_data_model(version))
            report = validate_contribution(node, parsed, version)
            meta = contribution_meta(contribution, contributor)
            summary = _summary_gz(provenance, search_docs(node, parsed, meta))
            return version, report, summary

        version, report, summary = await asyncio.to_thread(validated)
        errors = [e.as_dict() for e in report.errors]
        warnings = [w.as_dict() for w in report.warnings]
        status, error = ContributionStatus.READY, None
    else:
        errors = [{"table": None, "row": None, "column": None, "message": parse_error}]
        warnings = []
        status, error = ContributionStatus.FAILED, parse_error
        summary = _summary_gz(provenance, [])
    validation_key = f"{prefix}/validation.json"
    await storage.put_json(
        validation_key,
        {"provenance": provenance, "is_valid": not errors, "errors": errors, "warnings": warnings},
    )
    await storage.put_bytes(f"{prefix}/summary.json.gz", summary, content_type="application/gzip")
    return Artifacts(
        revision_id=revision.id,
        validation_key=validation_key,
        is_valid=not errors,
        errors=errors,
        warnings=warnings,
        status=status,
        error=error,
        data_model_version=version,
    )


def record_artifacts(session, contribution, artifacts: Artifacts) -> None:
    """Commit-ready: the validation row and the contribution state of
    ARTIFACTS, on a CONTRIBUTION the caller has locked."""
    if artifacts.status is ContributionStatus.READY:
        contribution.data_model_version = artifacts.data_model_version
    contribution.status = artifacts.status
    contribution.error = artifacts.error
    session.add(
        ValidationResult(
            contribution_id=contribution.id,
            revision_id=artifacts.revision_id,
            artifact_key=artifacts.validation_key,
            is_valid=artifacts.is_valid,
            errors=artifacts.errors,
            warnings=artifacts.warnings,
        )
    )


def _summary_gz(provenance: dict, docs: Iterable[dict]) -> bytes:
    """summary.json.gz, `{"provenance": ..., "documents": [...]}`, compressed a
    doc at a time so only the compressed file is ever held whole."""
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb") as out:
        out.write(f'{{"provenance": {json.dumps(provenance, default=str)}, "documents": ['.encode())
        for n, doc in enumerate(docs):
            out.write(((", " if n else "") + json.dumps(doc, default=str)).encode())
        out.write(b"]}")
    return buffer.getvalue()


async def process_contribution(session: AsyncSession, node: NodeConfig, contribution_id: int):
    from fiesta.services.revisions import enqueue, locked

    contribution = await locked(session, contribution_id)
    enqueue(session, contribution)
    await session.commit()


def search_docs(node: NodeConfig, parsed, meta: dict) -> Iterator[dict]:
    """A contribution's search docs, one at a time: `summarize_stream`'s with
    the plugins' derived values, then the plugins' own (`derive_docs`). Only
    the records a plugin's docs take fields from (the levels its
    `record_tables` name, and the contribution's) are kept for it; every
    other doc is dropped once its consumer has sent it on."""
    from fiesta.plugins import active_plugins, with_derived_values

    plugins = active_plugins(node)
    kept = {node.hierarchy[0], *(t for p in plugins for t in p.record_tables(node).values())}
    records = []
    for doc in with_derived_values(node, summarize_stream(node, parsed, meta)):
        if doc["type"] in kept:
            records.append(doc)
        yield doc
    for plugin in plugins:
        yield from plugin.derive_docs(node, parsed, meta, records)


async def index_parsed(node, contribution, contributor, parsed, reference=None, prune=True):
    """Index a contribution's docs, streamed into the bulk requests as they are
    built; `prune=False` for an index being rebuilt (it has no older docs to
    delete)."""
    meta = contribution_meta(contribution, contributor, reference)
    await ensure_index(get_opensearch(), node.search_index)
    await index_contribution_docs(
        get_opensearch(),
        node.search_index,
        contribution.id,
        search_docs(node, parsed, meta),
        prune=prune,
    )


async def latest_validation(session: AsyncSession, contribution_id: int) -> ValidationResult | None:
    result = await session.execute(
        select(ValidationResult)
        .where(
            ValidationResult.contribution_id == contribution_id,
            ValidationResult.revision_id
            == select(Contribution.head_revision)
            .where(Contribution.id == contribution_id)
            .scalar_subquery(),
        )
        .order_by(ValidationResult.validated_at.desc(), ValidationResult.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def activate(
    session: AsyncSession, node: NodeConfig, contribution: Contribution, *, actor_id=None
) -> None:
    from fastapi import HTTPException

    from fiesta.db.models import AuditEvent
    from fiesta.services.revisions import enqueue, locked

    contribution = await locked(session, contribution.id)
    report = await latest_validation(session, contribution.id)
    if (
        contribution.deleted_at
        or not contribution.head_revision
        or not report
        or not report.is_valid
    ):
        raise HTTPException(409, "current revision must pass validation before publishing")
    if contribution.previous_id:
        previous = await locked(session, contribution.previous_id)
        previous.is_latest = False
        enqueue(session, previous, "index")
    contribution.is_activated = True
    contribution.published_revision = contribution.head_revision
    contribution.activated_at = datetime.now(UTC)
    session.add(
        AuditEvent(
            contribution_id=contribution.id,
            actor_id=actor_id or contribution.contributor_id,
            operation="publish",
            details={"revision": contribution.head_revision},
        )
    )
    enqueue(session, contribution, "index")
    await session.commit()


async def deactivate(
    session: AsyncSession, node: NodeConfig, contribution: Contribution, *, actor_id=None
) -> None:
    from fiesta.db.models import AuditEvent
    from fiesta.services.revisions import enqueue, locked

    contribution = await locked(session, contribution.id)
    contribution.is_activated = False
    session.add(
        AuditEvent(
            contribution_id=contribution.id,
            actor_id=actor_id or contribution.contributor_id,
            operation="withdraw",
            details={},
        )
    )
    enqueue(session, contribution, "index")
    await session.commit()


async def delete_contribution(
    session: AsyncSession, node: NodeConfig, contribution: Contribution, *, actor_id=None
):
    from fastapi import HTTPException

    from fiesta.db.models import AuditEvent
    from fiesta.services.revisions import enqueue, locked

    contribution = await locked(session, contribution.id)
    if contribution.is_activated:
        raise HTTPException(409, "withdraw a published contribution before deleting")
    contribution.deleted_at = datetime.now(UTC)
    session.add(
        AuditEvent(
            contribution_id=contribution.id,
            actor_id=actor_id or contribution.contributor_id,
            operation="delete",
            details={},
        )
    )
    enqueue(session, contribution, "index")
    await session.commit()


async def find_account(session: AsyncSession, identifier: str) -> User | None:
    """The EarthRef account with this email or handle (any case; a leading @
    on a handle is ignored)."""
    key = identifier.strip().removeprefix("@").lower()
    if not key:
        return None
    return (
        await session.execute(
            select(User).where((func.lower(User.email) == key) | (func.lower(User.handle) == key))
        )
    ).scalar_one_or_none()


async def reassign(
    session: AsyncSession,
    node: NodeConfig,
    contribution: Contribution,
    new_owner: User,
    *,
    actor_id: int,
) -> Contribution:
    """Hand a private contribution to another account. Ownership is workflow
    state, not content, so no revision is written: the change is an audit event,
    and the outbox event that re-indexes the search docs commits with it."""
    from fastapi import HTTPException

    from fiesta.db.models import AuditEvent
    from fiesta.services.revisions import enqueue, locked

    contribution = await locked(session, contribution.id)
    if contribution.is_activated or contribution.deleted_at:
        raise HTTPException(409, "only a private contribution can be reassigned")
    previous = contribution.contributor_id
    contribution.contributor_id = new_owner.id
    session.add(
        AuditEvent(
            contribution_id=contribution.id,
            actor_id=actor_id,
            operation="reassign",
            details={"from": previous, "to": new_owner.id},
        )
    )
    enqueue(session, contribution, "index")
    await session.commit()
    return contribution
