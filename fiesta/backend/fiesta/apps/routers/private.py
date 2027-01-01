"""Private workspace: the contribution workflow (Bearer auth)."""

import contextlib
import json
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from fiesta.apps.deps import CurrentUser, NodeDep, SessionDep, require_public_contributions
from fiesta.apps.schemas import ContributionOut, JobOut, NameIn, ReferenceIn, ValidationOut
from fiesta.db.models import (
    PUBLICATION_PROFILE,
    Contribution,
    ContributionStatus,
    Revision,
    User,
)
from fiesta.domain.parse import ParseError, parse_text, set_table_values
from fiesta.jobs import tasks
from fiesta.services import attachments as att
from fiesta.services import contributions as svc
from fiesta.services import downloads, references
from fiesta.services.access import can_access, is_member, may_publish
from fiesta.services.revisions import (
    enqueue,
    locked,
    revision_file,
    safe_name,
    save_revision,
    snapshot_for,
)

# In data-source mode a node's contributions are read here but made at the source.
router = APIRouter(
    prefix="/private/contributions",
    tags=["Private Workspace"],
    dependencies=[Depends(require_public_contributions)],
)


async def _own_contribution(
    session, node, user, contribution_id: int, *, allow_activated: bool = True, write: bool = True
) -> Contribution:
    contribution = await session.get(Contribution, contribution_id)
    if (
        contribution is None
        or contribution.deleted_at is not None
        or contribution.node != node.node.slug
        or not await can_access(session, contribution, user, write=write)
    ):
        raise HTTPException(404, f"contribution {contribution_id} not found")
    if not allow_activated and contribution.is_activated:
        raise HTTPException(409, "published content is immutable; create a new version")
    return contribution


async def workspace_out(session, contribution: Contribution, user) -> ContributionOut:
    """CONTRIBUTION as USER sees it in the workspace: its owner's name and
    handle on every card, the private key for the owner and node admins, and
    whether USER may publish it."""
    owner = (
        user
        if contribution.contributor_id == user.id
        else await session.get(User, contribution.contributor_id)
    )
    return ContributionOut.from_db(
        contribution,
        include_private_key=(
            contribution.contributor_id == user.id or user.is_node_admin(contribution.node)
        ),
        contributor_name=owner.name if owner else None,
        contributor_handle=owner.handle if owner else None,
        can_publish=await may_publish(session, contribution, user),
    )


@router.get("", response_model=list[ContributionOut])
async def list_contributions(
    session: SessionDep, node: NodeDep, user: CurrentUser
) -> list[ContributionOut]:
    """The caller's contributions in this node, newest first: their own and those of the shared
    workspaces they belong to, private and published."""
    result = await session.execute(
        select(Contribution)
        .where(Contribution.node == node.node.slug, Contribution.deleted_at.is_(None))
        .order_by(Contribution.created_at.desc())
    )
    # The caller's own work only, node admins included: other people's
    # contributions reach an admin through the Requests tab or a direct link
    # (`can_access`), not through these lists.
    output = []
    for c in result.scalars():
        if await is_member(session, c, user):
            output.append(await workspace_out(session, c, user))
    return output


@router.post("", response_model=ContributionOut, status_code=201)
async def create_contribution(
    session: SessionDep, node: NodeDep, user: CurrentUser
) -> ContributionOut:
    """Create an empty private contribution for the caller, on the node's latest data model
    version. Upload a file or save content to fill it."""
    contribution = Contribution(
        node=node.node.slug, contributor_id=user.id, data_model_version=node.data_model.latest
    )
    session.add(contribution)
    await session.commit()
    return await workspace_out(session, contribution, user)


@router.get("/{contribution_id}", response_model=ContributionOut)
async def get_contribution(
    session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int
) -> ContributionOut:
    """One contribution of the caller's workspace: its status, version, revisions and reference,
    and whether the caller may publish it."""
    contribution = await _own_contribution(session, node, user, contribution_id, write=False)
    return await workspace_out(session, contribution, user)


@router.put("/{contribution_id}/file", response_model=ContributionOut)
async def upload_file(
    session: SessionDep,
    node: NodeDep,
    user: CurrentUser,
    contribution_id: int,
    file: UploadFile,
    expected_revision: str | None = Header(None, alias="If-Match"),
    request_key: str = Header(..., alias="Idempotency-Key"),
) -> ContributionOut:
    """Upload the contribution's file (multipart `file`), replacing its content as a new revision,
    and queue it for validation and indexing. `Idempotency-Key` is required; `If-Match` names
    the revision being replaced and may be omitted only for the first upload.

    A file in an older data model version is stored upgraded to the latest, with the original and
    an upgrade report kept as attachments. 422 for an empty file."""
    contribution = await _own_contribution(
        session, node, user, contribution_id, allow_activated=False
    )
    from fiesta.services.imports import upload_files

    data = await file.read()
    if not data:
        raise HTTPException(422, "uploaded file is empty")
    canonical = svc.default_filename(node, contribution.id)
    # A file written against an older data model is upgraded before it is
    # validated; the original and the upgrade report become attachments.
    files = upload_files(node, data, file.filename or "", canonical)
    await save_revision(
        session,
        node,
        contribution,
        user.id,
        expected_revision=expected_revision,
        request_key=request_key,
        files=files,
        canonical=canonical,
        operation="upload",
        meta=att.upload_meta(files, canonical),
    )
    await session.commit()
    return await workspace_out(session, contribution, user)


@router.post(
    "/{contribution_id}/import", response_model=ContributionOut, summary="Import Converted Files"
)
async def import_tables(
    session: SessionDep,
    node: NodeDep,
    user: CurrentUser,
    contribution_id: int,
    data: UploadFile,
    originals: Annotated[list[UploadFile] | None, File()] = None,
    sources: Annotated[str | None, Form()] = None,
    expected_revision: str | None = Header(None, alias="If-Match"),
    request_key: str = Header(..., alias="Idempotency-Key"),
) -> ContributionOut:
    """The upload page's import step: `data` is the contribution text the
    browser converted the files to (one block per imported sheet), `originals`
    the files as uploaded, `sources` a JSON list naming the original each block
    of `data` came from. Each table it brings replaces the contribution's
    table of that name in a new revision (from `If-Match`); the originals are
    kept as attachments, with the rows each brought in."""
    from fiesta.services.imports import save_import

    contribution = await _own_contribution(
        session, node, user, contribution_id, allow_activated=False
    )
    try:
        text = (await data.read()).decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(422, "the imported tables must be UTF-8 text") from None
    try:
        names = json.loads(sources) if sources is not None else None
    except ValueError:
        names = ""
    if names is not None and not (
        isinstance(names, list) and all(isinstance(n, str) for n in names)
    ):
        raise HTTPException(422, "sources must be a JSON list of file names")
    await save_import(
        session,
        node,
        contribution,
        user.id,
        text=text,
        originals={f.filename or "upload": await f.read() for f in originals or []},
        expected_revision=expected_revision,
        request_key=request_key,
        sources=names,
    )
    await session.commit()
    return await workspace_out(session, contribution, user)


@router.post("/{contribution_id}/validate", response_model=JobOut, summary="Validate Contribution")
async def validate(
    session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int
) -> JobOut:
    """Queue a validation of the contribution's current revision and return its `job_id`. Read the
    result from `/validation`. 409 before a file has been uploaded."""
    contribution = await _own_contribution(session, node, user, contribution_id)
    if not contribution.filename:
        raise HTTPException(409, "upload a file before validating")
    from fiesta.db.models import Outbox

    event = Outbox(
        contribution_id=contribution.id, revision_id=contribution.head_revision, kind="process"
    )
    session.add(event)
    await session.commit()
    return JobOut(job_id=event.id)


@router.get("/{contribution_id}/validation", response_model=ValidationOut)
async def get_validation(
    session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int
) -> ValidationOut:
    """The latest validation result of the contribution: its errors and warnings by table, column
    and row. 404 when it has never been validated."""
    await _own_contribution(session, node, user, contribution_id, write=False)
    result = await svc.latest_validation(session, contribution_id)
    if result is None:
        raise HTTPException(404, "this contribution has not been validated yet")
    return ValidationOut(
        is_valid=result.is_valid,
        validated_at=result.validated_at,
        errors=result.errors,
        warnings=result.warnings,
    )


@router.put("/{contribution_id}/reference", response_model=ContributionOut)
async def set_reference(
    session: SessionDep,
    node: NodeDep,
    user: CurrentUser,
    contribution_id: int,
    payload: ReferenceIn,
) -> ContributionOut:
    """Set the DOI of the publication the contribution belongs to. Its metadata is looked up at
    Crossref and DataCite; a DOI they did not know is asked for again on each save."""
    contribution = await _own_contribution(session, node, user, contribution_id)
    await save_revision(
        session,
        node,
        contribution,
        user.id,
        expected_revision=payload.expected_revision,
        request_key=payload.request_key,
        reference_doi=payload.doi.strip(),
        operation="reference",
    )
    # Saving a DOI the registries did not know yet checks it once more.
    await references.retry(session, payload.doi)
    await session.commit()
    return await workspace_out(session, contribution, user)


@router.put("/{contribution_id}/name", response_model=ContributionOut)
async def set_name(
    session: SessionDep,
    node: NodeDep,
    user: CurrentUser,
    contribution_id: int,
    payload: NameIn,
) -> ContributionOut:
    """The contributor's label for the contribution (published ones too): a
    workspace field, not file content, so it saves no revision and no audit
    event (which would mark a legacy-imported contribution as changed here)."""
    contribution = await _own_contribution(session, node, user, contribution_id)
    contribution.name = payload.name.strip() or None
    await session.commit()
    return await workspace_out(session, contribution, user)


@router.get("/{contribution_id}/reference")
async def check_reference(
    session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int
) -> dict:
    """Whether the reference DOI resolves (Crossref, then DataCite), asked now
    when the cache does not know: status none | ok | not_found | error, with
    the citation once it resolves."""
    contribution = await _own_contribution(session, node, user, contribution_id, write=False)
    doi = contribution.reference_doi
    if not references.normalize(doi):
        return {"doi": doi, "status": "none", "citation": None, "title": None}
    known = await references.lookup(session, doi)
    row = await references.resolve(session, doi)
    if known is None and row.status == "ok" and contribution.head_revision:
        enqueue(session, contribution, kind="index")  # its docs gain _reference
    await session.commit()
    reference = row.reference if row.status == "ok" else {}
    return {
        "doi": doi,
        "status": "error" if row.status == "pending" else row.status,
        "citation": reference.get("citation"),
        "title": reference.get("title"),
    }


class FieldsIn(BaseModel):
    expected_revision: str | None
    request_key: str
    values: dict[str, str]


async def _workspace_text(session, node, contribution) -> str:
    if not contribution.head_revision:
        raise HTTPException(409, "upload a file before editing its fields")
    try:
        return (await revision_file(session, node, contribution)).decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(409, "the contribution's file is not UTF-8 text") from None


@router.get("/{contribution_id}/fields")
async def get_fields(
    session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int
) -> dict[str, str]:
    """The node's `workspace.fields` as the canonical file holds them (the
    first row of the workspace table), "" where a column is empty."""
    contribution = await _own_contribution(session, node, user, contribution_id, write=False)
    columns = [f.column for f in node.workspace.fields]
    if not columns or not contribution.head_revision:
        return dict.fromkeys(columns, "")
    try:
        parsed = parse_text(await _workspace_text(session, node, contribution))
    except ParseError:
        return dict.fromkeys(columns, "")
    rows = parsed.tables.get(node.workspace.table) or [{}]
    return {c: rows[0].get(c, "") for c in columns}


@router.put("/{contribution_id}/fields", response_model=ContributionOut)
async def set_fields(
    session: SessionDep,
    node: NodeDep,
    user: CurrentUser,
    contribution_id: int,
    payload: FieldsIn,
) -> ContributionOut:
    """Set `workspace.fields` columns in the canonical file (a new revision;
    the rest of the file is left as it was). A contribution without a file yet
    gets one holding just the workspace table."""
    contribution = await _own_contribution(
        session, node, user, contribution_id, allow_activated=False
    )
    allowed = {f.column for f in node.workspace.fields}
    if unknown := sorted(set(payload.values) - allowed):
        raise HTTPException(422, f"not editable in the workspace: {', '.join(unknown)}")
    if not payload.values:
        raise HTTPException(422, "no fields to set")
    text = await _workspace_text(session, node, contribution) if contribution.head_revision else ""
    try:
        parse_text(text)
    except ParseError as exc:
        raise HTTPException(409, f"fix the file before editing its fields ({exc})") from None
    name = contribution.filename or svc.default_filename(node, contribution.id)
    await save_revision(
        session,
        node,
        contribution,
        user.id,
        expected_revision=payload.expected_revision,
        request_key=payload.request_key,
        files={name: set_table_values(text, node.workspace.table, payload.values).encode()},
        canonical=name,
        operation="fields",
    )
    await session.commit()
    return await workspace_out(session, contribution, user)


@router.post(
    "/{contribution_id}/activate", response_model=ContributionOut, summary="Publish Contribution"
)
async def activate(
    session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int
) -> ContributionOut:
    """Publish the contribution. It must be processed (`status` `ready`) and pass validation, its
    contributor's profile must be complete (names, affiliation, verified email), and where the
    node requires a reference its DOI must resolve; otherwise 409 naming what is missing.

    A new version of a published contribution can be published by that contribution's contributors
    or a node admin; anyone else gets a 403 and asks an admin to approve it."""
    contribution = await _own_contribution(session, node, user, contribution_id)
    if contribution.is_activated:
        raise HTTPException(409, "contribution is already published")
    # Anyone signed in may prepare a new version; its chain's contributors and
    # the node's admins publish it. Everyone else asks an admin to approve it.
    if not await may_publish(session, contribution, user):
        raise HTTPException(
            403,
            "an admin has to approve this version: only a contributor of an earlier "
            "version or a node admin can publish it; ask an admin to approve it",
        )
    if contribution.previous_id:
        previous = await session.get(Contribution, contribution.previous_id)
        if previous is not None and not previous.is_latest:
            raise HTTPException(
                409,
                f"another version of contribution {previous.id} was published first; "
                "start a new version from the latest one",
            )
    if contribution.status != ContributionStatus.READY:
        raise HTTPException(
            409, f"contribution is not ready to publish (status: {contribution.status.value})"
        )
    validation = await svc.latest_validation(session, contribution_id)
    if validation is None or not validation.is_valid:
        raise HTTPException(409, "contribution must pass validation before publishing")
    # The published record names its contributor: their profile must be complete
    # (an admin approving someone's version waits for the contributor's too).
    owner = await session.get(User, contribution.contributor_id) or user
    if missing := owner.profile_missing:
        whose = "your" if owner.id == user.id else f"the contributor's ({owner.name})"
        needs = ", ".join(PUBLICATION_PROFILE[m] for m in missing)
        raise HTTPException(
            409,
            f"complete {whose} EarthRef profile before publishing: {needs} (Account page)",
        )
    if node.workspace.require_reference:
        row = await references.resolve(session, contribution.reference_doi)
        if row is None or row.status != "ok":
            await session.commit()  # keep what the registries answered
            raise HTTPException(
                409,
                "the reference DOI must resolve at Crossref or DataCite before publishing",
            )
    await svc.activate(session, node, contribution, actor_id=user.id)
    # It stays the contributor's (an admin approving someone's version
    # publishes it for them), so the news goes to the contributor.
    approved = f" (approved by {user.name})" if owner.id != user.id else ""
    await tasks.send_email.defer_async(
        to=owner.email,
        subject=f"[{node.node.key}] Contribution {contribution.id} published",
        body=(
            f"Your contribution {contribution.id} is now published{approved} at "
            f"{node.node.links.website or ''}/{contribution.id}/Contribution"
        ),
    )
    return await workspace_out(session, contribution, user)


@router.post(
    "/{contribution_id}/deactivate", response_model=ContributionOut, summary="Withdraw Contribution"
)
async def deactivate(
    session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int
) -> ContributionOut:
    # Published data is a public record: contributors correct it with a new
    # version, and only a node admin withdraws it.
    """Withdraw a published contribution. Node admins only (403 otherwise): contributors correct
    published data by publishing a new version. 409 when it is not published."""
    if not user.is_node_admin(node.node.slug):
        raise HTTPException(403, "only a node admin can unpublish a contribution")
    contribution = await _own_contribution(session, node, user, contribution_id)
    if not contribution.is_activated:
        raise HTTPException(409, "contribution is not published")
    await svc.deactivate(session, node, contribution, actor_id=user.id)
    return await workspace_out(session, contribution, user)


@router.delete("/{contribution_id}", status_code=204, summary="Delete Contribution")
async def delete(
    session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int
) -> None:
    """Delete a private contribution. A published contribution cannot be deleted."""
    contribution = await _own_contribution(
        session, node, user, contribution_id, allow_activated=False
    )
    await svc.delete_contribution(session, node, contribution, actor_id=user.id)


@router.get("/{contribution_id}/download", summary="Download File")
async def download(
    session: SessionDep,
    node: NodeDep,
    user: CurrentUser,
    contribution_id: int,
    revision_id: str | None = None,
    compress: downloads.Compression | None = None,
    original: bool = False,
) -> Response:
    """The contribution's current file, or a revision's with `revision_id`, for whoever may open it
    in the workspace: its contributor, a member of its shared workspace, or a node admin.
    Prepared like the public download, or as stored with `original`; `compress` gzips or zips
    it. 404 before the first upload."""
    c = await _own_contribution(session, node, user, contribution_id, write=False)
    if not c.head_revision:
        raise HTTPException(404, "this contribution has no file")
    served = await downloads.served_file(
        session, node, c, revision_id=revision_id, original=original
    )
    return downloads.file_response(served, compress)


class ReassignIn(BaseModel):
    # The new contributor's email address or handle.
    user: str


@router.put(
    "/{contribution_id}/contributor",
    response_model=ContributionOut,
    summary="Reassign Contribution",
)
async def reassign(
    session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int, payload: ReassignIn
) -> ContributionOut:
    """Hand a private contribution to another account, named by email or handle. Only its
    contributor or a node admin may (403 for an editor of a shared workspace). 404 for an
    unknown account; 409 when it is published or already theirs."""
    contribution = await _own_contribution(session, node, user, contribution_id)
    # A shared workspace's editors may change the data, not who owns it.
    if contribution.contributor_id != user.id and not user.is_node_admin(node.node.slug):
        raise HTTPException(403, "only the contributor or a node admin can reassign it")
    if contribution.is_activated:
        raise HTTPException(409, "only a private contribution can be reassigned")
    target = await svc.find_account(session, payload.user)
    if target is None:
        raise HTTPException(404, "no account has that email address or handle")
    if target.id == contribution.contributor_id:
        raise HTTPException(409, f"{target.name} is already the contributor")
    await svc.reassign(session, node, contribution, target, actor_id=user.id)
    return await workspace_out(session, contribution, user)


class EditIn(BaseModel):
    expected_revision: str | None
    request_key: str
    text: str


class RestoreIn(BaseModel):
    expected_revision: str | None
    request_key: str


@router.get("/{contribution_id}/revisions", summary="List Revisions")
async def history(session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int):
    """The contribution's revisions: for each its parent, who saved it, the operation, when, and
    its files."""
    await _own_contribution(session, node, user, contribution_id, write=False)
    rows = (
        await session.execute(
            select(Revision)
            .where(Revision.contribution_id == contribution_id)
            .order_by(Revision.created_at.desc())
        )
    ).scalars()
    return [
        {
            "id": r.id,
            "parent_id": r.parent_id,
            "actor_id": r.actor_id,
            "operation": r.operation,
            "created_at": r.created_at,
            "files": list(r.snapshot["files"]),
        }
        for r in rows
    ]


@router.get("/{contribution_id}/content", summary="Get File Text")
async def content(
    session: SessionDep,
    node: NodeDep,
    user: CurrentUser,
    contribution_id: int,
    revision_id: str | None = None,
):
    """The text of the contribution's file, at the current revision or at `revision_id`. Before
    anything has been saved the text is empty and `revision_id` is null."""
    c = await _own_contribution(session, node, user, contribution_id, write=False)
    # Nothing saved yet: an empty text, which the editor opens as an empty grid.
    if revision_id is None and not c.head_revision and not c.filename:
        return {"revision_id": None, "text": ""}
    data = await revision_file(session, node, c, revision_id=revision_id)
    return {"revision_id": revision_id or c.head_revision, "text": data.decode("utf-8")}


@router.put("/{contribution_id}/content", response_model=ContributionOut, summary="Save File Text")
async def edit(
    session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int, payload: EditIn
):
    """Save new text for the contribution's file as a new revision. `expected_revision` must be the
    revision the edit started from (a conflict is refused, not merged) and `request_key` makes a
    retry safe."""
    c = await _own_contribution(session, node, user, contribution_id)
    name = c.filename or svc.default_filename(node, c.id)
    await save_revision(
        session,
        node,
        c,
        user.id,
        expected_revision=payload.expected_revision,
        request_key=payload.request_key,
        files={name: payload.text.encode()},
        canonical=name,
        operation="edit",
    )
    await session.commit()
    return await workspace_out(session, c, user)


@router.post(
    "/{contribution_id}/revisions/{revision_id}/restore",
    response_model=ContributionOut,
    summary="Restore Revision",
)
async def restore(
    session: SessionDep,
    node: NodeDep,
    user: CurrentUser,
    contribution_id: int,
    revision_id: str,
    payload: RestoreIn,
):
    """Make an earlier revision's content the current one, as a new revision. History is kept:
    nothing is removed."""
    c = await _own_contribution(session, node, user, contribution_id)
    await save_revision(
        session,
        node,
        c,
        user.id,
        expected_revision=payload.expected_revision,
        request_key=payload.request_key,
        restore=revision_id,
        operation="restore",
    )
    await session.commit()
    return await workspace_out(session, c, user)


async def _attachment_cards(session, node, c) -> list[dict]:
    """The head revision's attachments (fiesta.services.attachments.cards)."""
    snapshot = await snapshot_for(session, c)
    text = None
    if any(n != snapshot["canonical"] for n in snapshot["files"]):
        with contextlib.suppress(HTTPException):
            text = (await revision_file(session, node, c)).decode("utf-8", "replace")
    return att.cards(snapshot, text)


@router.get("/{contribution_id}/attachments", summary="List Attachments")
async def attachments(session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int):
    """The files kept beside the canonical text: where each came from, the rows
    of each table it brought in (an upload-tool original) or that name it, and
    `locked`, why it cannot be removed (null: it can)."""
    c = await _own_contribution(session, node, user, contribution_id, write=False)
    return await _attachment_cards(session, node, c)


@router.get("/{contribution_id}/attachments/{name}/thumbnail")
async def attachment_thumbnail(
    session: SessionDep,
    node: NodeDep,
    user: CurrentUser,
    contribution_id: int,
    name: str,
    revision_id: str | None = None,
):
    """A small WebP of an image or of a PDF's first page (404 when the file
    cannot be drawn). Callers add `?sha=` so the browser caches it per content."""
    from fiesta.services.thumbnails import MAX_BYTES, thumbnail

    c = await _own_contribution(session, node, user, contribution_id, write=False)
    snapshot = await snapshot_for(session, c)
    file = snapshot["files"].get(name)
    kind = att.kind(name)
    if name == snapshot["canonical"] or kind not in {"image", "pdf"}:
        raise HTTPException(404, "no thumbnail for this file")
    if file and file["size"] > MAX_BYTES:
        raise HTTPException(404, "the file is too large for a thumbnail")
    data = await revision_file(session, node, c, name, revision_id)
    image = await run_in_threadpool(thumbnail, data, kind)
    if image is None:
        raise HTTPException(404, "the file cannot be drawn")
    return Response(
        image,
        media_type="image/webp",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


@router.get("/{contribution_id}/attachments/{name}", summary="Download Attachment")
async def attachment_download(
    session: SessionDep,
    node: NodeDep,
    user: CurrentUser,
    contribution_id: int,
    name: str,
    revision_id: str | None = None,
):
    """The bytes of one attachment, at the current revision or at `revision_id`."""
    c = await _own_contribution(session, node, user, contribution_id, write=False)
    return Response(
        await revision_file(session, node, c, name, revision_id),
        media_type="application/octet-stream",
    )


@router.put(
    "/{contribution_id}/attachments/{name}",
    response_model=ContributionOut,
    summary="Upload Attachment",
)
async def attachment_upload(
    session: SessionDep,
    node: NodeDep,
    user: CurrentUser,
    contribution_id: int,
    name: str,
    file: UploadFile,
    expected_revision: str | None = Header(None, alias="If-Match"),
    request_key: str = Header(..., alias="Idempotency-Key"),
):
    """Add or replace an attachment (multipart `file`) as a new revision, with `Idempotency-Key`
    and `If-Match` as for the file upload. 409 for the name of the contribution's own file or of
    a file kept by the upload tool."""
    c = await _own_contribution(session, node, user, contribution_id)
    snapshot = await snapshot_for(session, c)
    if safe_name(name) == snapshot["canonical"]:
        raise HTTPException(409, "an attachment cannot replace the contribution's own file")
    if (snapshot.get("attachments") or {}).get(name, {}).get("origin") == att.UPLOAD:
        raise HTTPException(409, f"{name} was kept by the upload tool and cannot be replaced")
    await save_revision(
        session,
        node,
        c,
        user.id,
        expected_revision=expected_revision,
        request_key=request_key,
        files={name: await file.read()},
        operation="attachment",
        meta={name: {"origin": att.ATTACHMENT}},
    )
    await session.commit()
    return await workspace_out(session, c, user)


@router.delete(
    "/{contribution_id}/attachments/{name}",
    response_model=ContributionOut,
    summary="Remove Attachment",
)
async def attachment_remove(
    session: SessionDep,
    node: NodeDep,
    user: CurrentUser,
    contribution_id: int,
    name: str,
    payload: RestoreIn,
):
    """Remove an attachment, as a new revision. 404 when there is none of that name; 409 when it is
    locked, either kept by the upload tool or named by a row of the data."""
    c = await _own_contribution(session, node, user, contribution_id)
    card = next((a for a in await _attachment_cards(session, node, c) if a["name"] == name), None)
    if card is None:
        raise HTTPException(404, f"no attachment named {name}")
    if card["locked"]:
        raise HTTPException(409, f"{name} cannot be removed: {card['locked']}")
    await save_revision(
        session,
        node,
        c,
        user.id,
        expected_revision=payload.expected_revision,
        request_key=payload.request_key,
        remove=[name],
        operation="remove-attachment",
    )
    await session.commit()
    return await workspace_out(session, c, user)


@router.post(
    "/{contribution_id}/versions",
    response_model=ContributionOut,
    status_code=201,
    summary="Start New Version",
)
async def new_version(session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int):
    """Start a private draft of the next version of a published contribution, owned by the caller
    (201). Anyone signed in may prepare one from the latest version; who may publish it is
    described under Publish Contribution. Those who may save the original may also start from a
    withdrawn version, and their draft joins its shared workspace. 409 when a later version
    already exists."""
    original = await session.get(Contribution, contribution_id)
    if original is None or original.deleted_at is not None or original.node != node.node.slug:
        raise HTTPException(404, f"contribution {contribution_id} not found")
    collaborator = await can_access(session, original, user, write=True)
    if not collaborator and not original.is_activated:
        raise HTTPException(404, f"contribution {contribution_id} not found")
    original = await locked(session, original.id)
    if not original.published_revision:
        raise HTTPException(409, "only a published contribution starts a new version")
    if not original.is_latest:
        raise HTTPException(409, "a later version exists; start the new version from the latest")
    c = Contribution(
        node=node.node.slug,
        contributor_id=user.id,
        version=original.version + 1,
        previous_id=original.id,
        data_model_version=original.data_model_version,
        reference_doi=original.reference_doi,
        workspace_id=original.workspace_id if collaborator else None,
        name=original.name if collaborator else None,
    )
    session.add(c)
    await session.flush()
    snapshot = await snapshot_for(session, original)
    files = {n: await revision_file(session, node, original, n) for n in snapshot["files"]}
    await save_revision(
        session,
        node,
        c,
        user.id,
        expected_revision=None,
        request_key=str(uuid.uuid4()),
        files=files,
        canonical=snapshot["canonical"],
        reference_doi=snapshot["reference_doi"],
        operation="new-version",
        meta=snapshot.get("attachments"),
    )
    await session.commit()
    return await workspace_out(session, c, user)


@router.get(
    "/{contribution_id}/revisions/{revision_id}/validation", summary="Get Revision Validation"
)
async def historical_validation(
    session: SessionDep, node: NodeDep, user: CurrentUser, contribution_id: int, revision_id: str
):
    """The validation reports recorded against one revision of the contribution. 404 for an unknown
    revision."""
    from fiesta.db.models import ValidationResult

    await _own_contribution(session, node, user, contribution_id, write=False)
    revision = await session.get(Revision, revision_id)
    if not revision or revision.contribution_id != contribution_id:
        raise HTTPException(404, "revision not found")
    reports = (
        await session.execute(
            select(ValidationResult)
            .where(
                ValidationResult.contribution_id == contribution_id,
                ValidationResult.revision_id == revision_id,
            )
            .order_by(ValidationResult.validated_at.desc())
        )
    ).scalars()
    return [
        {
            "id": r.id,
            "is_valid": r.is_valid,
            "validated_at": r.validated_at,
            "errors": r.errors,
            "warnings": r.warnings,
        }
        for r in reports
    ]
