"""Workflow metadata models.

Postgres is the source of truth for accounts and the contribution workflow
state machine. Accounts live in the shared schema; every node's workflow
tables live in a schema named after the node (see fiesta.db.base).
Contribution bytes and immutable revision manifests live in the bucket; OpenSearch
is a denormalized search projection. Account state and revision pointers require
Postgres backups; index rebuild never restores or replaces database rows.
"""

import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    inspect,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.orm.base import NO_VALUE

from fiesta.db.base import NODE_SCHEMA, SHARED_SCHEMA, Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"
    __table_args__ = {"schema": SHARED_SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    handle: Mapped[str | None] = mapped_column(String(255), unique=True)
    orcid: Mapped[str | None] = mapped_column(String(19), unique=True)
    # Kept for HTTP Basic (/v1) and scripts' POST /v2/auth/login; people sign in
    # with an emailed link or an external account (UserIdentity), never a password.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Publication requires these (User.profile_missing); `name` is the display
    # name, kept as "<first> <last>" once both are set.
    first_name: Mapped[str | None] = mapped_column(String(255))
    last_name: Mapped[str | None] = mapped_column(String(255))
    affiliation: Mapped[str | None] = mapped_column(String(512))
    # Set by an emailed sign-in link or a provider that vouches for the
    # address; cleared when the email changes.
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    settings: Mapped[dict] = mapped_column(JSON, default=dict)

    contributions: Mapped[list["Contribution"]] = relationship(back_populates="contributor")
    # `is_admin` is the super admin flag (every node, node creation, accounts);
    # node_roles make a user an admin of individual nodes.
    node_roles: Mapped[list["NodeAdmin"]] = relationship(
        foreign_keys="NodeAdmin.user_id", lazy="selectin", cascade="all, delete-orphan"
    )

    def _loaded_roles(self) -> list["NodeAdmin"]:
        # Queried users arrive with node_roles (selectin); a user created in
        # this request has none, and must not trigger a lazy load under asyncio.
        value = inspect(self).attrs.node_roles.loaded_value
        return [] if value is NO_VALUE else value

    @property
    def admin_nodes(self) -> list[str]:
        """Slugs of the nodes this user administers as a node admin."""
        return sorted(role.node for role in self._loaded_roles())

    def is_node_admin(self, node_slug: str) -> bool:
        """Super admin, or an admin of the node with this slug."""
        return self.is_admin or any(role.node == node_slug for role in self._loaded_roles())

    @property
    def profile_missing(self) -> list[str]:
        """What this account lacks before it may publish, in PUBLICATION_PROFILE order."""
        missing = [f for f in ("first_name", "last_name", "affiliation") if not getattr(self, f)]
        return missing + ([] if self.email_verified_at else ["verified_email"])


# Labels for User.profile_missing, in the order publication asks for them.
PUBLICATION_PROFILE = {
    "first_name": "first name",
    "last_name": "last name",
    "affiliation": "affiliation",
    "verified_email": "a verified email address",
}


class UserIdentity(Base):
    """An external sign-in (provider + its stable subject id) linked to an account."""

    __tablename__ = "user_identities"
    __table_args__ = (
        UniqueConstraint("provider", "subject", name="uq_user_identities_subject"),
        {"schema": SHARED_SCHEMA},
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SHARED_SCHEMA}.users.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(32))  # google | microsoft | github | orcid
    subject: Mapped[str] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(255))  # as the provider last gave it
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoginToken(Base):
    """A one-time secret: an emailed sign-in link (`email`, `email_change`) or an
    OAuth hand-off code (`oauth`: the provider's profile and the flow's nonce in
    `payload`, resolved to an account only when the tab that started the flow
    redeems it). Only its sha256 is stored."""

    __tablename__ = "login_tokens"
    __table_args__ = {"schema": SHARED_SCHEMA}
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    purpose: Mapped[str] = mapped_column(String(16))
    email: Mapped[str | None] = mapped_column(String(255), index=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{SHARED_SCHEMA}.users.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict | None] = mapped_column(JSON)


class ContributionStatus(enum.StrEnum):
    CREATED = "created"  # id allocated, no file yet
    UPLOADED = "uploaded"  # file stored, processing queued
    PARSING = "parsing"
    VALIDATING = "validating"
    SUMMARIZING = "summarizing"
    READY = "ready"  # parsed + summarized + indexed
    FAILED = "failed"


class Contribution(Base):
    """One row per contribution *version* (matching the legacy model where
    each published version gets its own integer id, chained by previous_id)."""

    __tablename__ = "contributions"
    __table_args__ = {"schema": NODE_SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Node slug (magic, cdr, ...). Each node has its own schema, so this is
    # redundant with the schema the row lives in; it is kept because manifests
    # carry it and the public API double-checks it. Users are shared (one
    # EarthRef account works on every node).
    node: Mapped[str] = mapped_column(String(32), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    previous_id: Mapped[int | None] = mapped_column(ForeignKey(f"{NODE_SCHEMA}.contributions.id"))
    contributor_id: Mapped[int] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"), index=True)
    private_key: Mapped[uuid.UUID] = mapped_column(default=uuid.uuid4, unique=True)
    is_activated: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_latest: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    data_model_version: Mapped[str] = mapped_column(String(8))
    reference_doi: Mapped[str | None] = mapped_column(String(255))
    filename: Mapped[str | None] = mapped_column(String(255))
    # The contributor's own label in the private workspace (legacy
    # summary.contribution._name); application state, not revision content.
    name: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[ContributionStatus] = mapped_column(
        Enum(
            ContributionStatus,
            values_callable=lambda e: [m.value for m in e],
            schema=NODE_SCHEMA,  # one enum type per node schema
        ),
        default=ContributionStatus.CREATED,
    )
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    head_revision: Mapped[str | None] = mapped_column(String(36))
    published_revision: Mapped[str | None] = mapped_column(String(36))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    indexing_status: Mapped[str] = mapped_column(String(16), default="pending")
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey(f"{NODE_SCHEMA}.workspaces.id"))
    seed_key: Mapped[str | None] = mapped_column(String(255), unique=True)

    contributor: Mapped[User] = relationship(back_populates="contributions")
    validations: Mapped[list["ValidationResult"]] = relationship(
        back_populates="contribution", cascade="all, delete-orphan"
    )


class ValidationResult(Base):
    __tablename__ = "validation_results"
    __table_args__ = {"schema": NODE_SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contribution_id: Mapped[int] = mapped_column(
        ForeignKey(f"{NODE_SCHEMA}.contributions.id", ondelete="CASCADE"), index=True
    )
    revision_id: Mapped[str | None] = mapped_column(String(36), index=True)
    artifact_key: Mapped[str | None] = mapped_column(Text)
    is_valid: Mapped[bool] = mapped_column(Boolean)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    validated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    contribution: Mapped[Contribution] = relationship(back_populates="validations")


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = {"schema": NODE_SCHEMA}
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    owner_id: Mapped[int] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"))


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    __table_args__ = {"schema": NODE_SCHEMA}
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey(f"{NODE_SCHEMA}.workspaces.id"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"), primary_key=True)
    role: Mapped[str] = mapped_column(String(16))


class Revision(Base):
    __tablename__ = "revisions"
    __table_args__ = (UniqueConstraint("contribution_id", "request_key"), {"schema": NODE_SCHEMA})
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    contribution_id: Mapped[int] = mapped_column(
        ForeignKey(f"{NODE_SCHEMA}.contributions.id"), index=True
    )
    parent_id: Mapped[str | None] = mapped_column(String(36))
    actor_id: Mapped[int] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"))
    operation: Mapped[str] = mapped_column(String(32))
    request_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Outbox(Base):
    __tablename__ = "outbox"
    __table_args__ = {"schema": NODE_SCHEMA}
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contribution_id: Mapped[int] = mapped_column(
        ForeignKey(f"{NODE_SCHEMA}.contributions.id"), index=True
    )
    revision_id: Mapped[str | None] = mapped_column(String(36))
    kind: Mapped[str] = mapped_column(String(16), default="process")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The lease (fiesta.services.outbox): a worker claims an event until
    # `locked_until` and renews it while it works; an expired lease (the
    # worker died) makes the event claimable again. A failed event is not due
    # before `next_attempt_at`.
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_by: Mapped[str | None] = mapped_column(String(128))


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = {"schema": NODE_SCHEMA}
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contribution_id: Mapped[int | None] = mapped_column(Integer, index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"))
    operation: Mapped[str] = mapped_column(String(32))
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AssistanceRequest(Base):
    """A user's request to the node's admins for help with one of their
    contributions (approve a new version, reassign it, trouble validating,
    other). Opening one shares nothing new: node admins can already open every
    contribution of their node (`can_access`); the request puts it on their
    Requests tab. One open request per contribution at a time."""

    __tablename__ = "assistance_requests"
    __table_args__ = {"schema": NODE_SCHEMA}
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contribution_id: Mapped[int] = mapped_column(
        ForeignKey(f"{NODE_SCHEMA}.contributions.id"), index=True
    )
    requester_id: Mapped[int] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"), index=True)
    # approve | reassign | validation | other
    reason: Mapped[str] = mapped_column(String(16))
    message: Mapped[str] = mapped_column(Text, default="")
    # open | withdrawn | resolved
    state: Mapped[str] = mapped_column(String(16), default="open", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[int | None] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"))
    # The admin's note when resolving it.
    note: Mapped[str | None] = mapped_column(Text)


class SavedSearch(Base):
    """A search page's state (query, filters, sort, plugin view settings),
    stored so a short URL (`/MagIC/Search/Sites/Data?q=<id>`) opens it. The id
    is derived from the canonical state (fiesta.services.searches), so the same
    search always gets the same id and a row is never edited: a link keeps
    showing what it showed when it was shared. `use_count` and `search_uses`
    show what a node's searches are used for."""

    __tablename__ = "searches"
    __table_args__ = {"schema": NODE_SCHEMA}
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    state: Mapped[dict] = mapped_column(JSON)
    # Who first ran it (null: signed out).
    created_by: Mapped[int | None] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    use_count: Mapped[int] = mapped_column(Integer, default=1)


class SearchUse(Base):
    """One run (`save`: the state was set on the search page) or opening
    (`open`: a link loaded) of a saved search, with the level and result view
    it was on -- those are in the URL path, not the state."""

    __tablename__ = "search_uses"
    __table_args__ = {"schema": NODE_SCHEMA}
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    search_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{NODE_SCHEMA}.searches.id"), index=True
    )
    user_id: Mapped[int | None] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"))
    kind: Mapped[str] = mapped_column(String(8))
    level: Mapped[str | None] = mapped_column(String(64))
    view: Mapped[str | None] = mapped_column(String(64))
    used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class LegacyImport(Base):
    __tablename__ = "legacy_imports"
    __table_args__ = {"schema": NODE_SCHEMA}
    source_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    contribution_id: Mapped[int] = mapped_column(ForeignKey(f"{NODE_SCHEMA}.contributions.id"))
    fingerprint: Mapped[str] = mapped_column(String(64))
    revision_id: Mapped[str | None] = mapped_column(String(36))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NodeAdmin(Base):
    """A user's admin role on one node (by slug). Shared schema, like the
    accounts: nodes come and go through the admin UI."""

    __tablename__ = "node_admins"
    __table_args__ = {"schema": SHARED_SCHEMA}
    user_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SHARED_SCHEMA}.users.id", ondelete="CASCADE"), primary_key=True
    )
    node: Mapped[str] = mapped_column(String(32), primary_key=True, index=True)
    granted_by: Mapped[int | None] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ConfigBlob(Base):
    """A content-addressed file of a node configuration tree (sha256 of content)."""

    __tablename__ = "config_blobs"
    __table_args__ = {"schema": SHARED_SCHEMA}
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)


class NodeRecord(Base):
    """A node known to Postgres: its published revision (what the API serves)
    and its one open draft (what admins are editing)."""

    __tablename__ = "nodes"
    __table_args__ = {"schema": SHARED_SCHEMA}
    slug: Mapped[str] = mapped_column(String(32), primary_key=True)
    key: Mapped[str] = mapped_column(String(32), unique=True)
    published_revision_id: Mapped[int | None] = mapped_column(Integer)
    draft_revision_id: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[int | None] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NodeRevision(Base):
    """One version of a node's configuration tree -- `configurations/<slug>.yaml` plus
    everything under `configurations/<slug>/` -- as {path: sha256} over config_blobs.

    state: draft (editable, at most one per node) -> published (served) ->
    superseded, or draft -> discarded. A published tree is never edited.
    repo_* track the copy written to the repository on publication."""

    __tablename__ = "node_revisions"
    __table_args__ = (UniqueConstraint("node", "number"), {"schema": SHARED_SCHEMA})
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node: Mapped[str] = mapped_column(String(32), index=True)
    number: Mapped[int] = mapped_column(Integer)
    parent_id: Mapped[int | None] = mapped_column(Integer)
    files: Mapped[dict] = mapped_column(JSON)
    tree_hash: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16), default="draft")
    source: Mapped[str] = mapped_column(String(8), default="ui")  # ui | repo
    message: Mapped[str | None] = mapped_column(Text)
    lock_version: Mapped[int] = mapped_column(Integer, default=1)
    author_id: Mapped[int | None] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    published_by: Mapped[int | None] = mapped_column(ForeignKey(f"{SHARED_SCHEMA}.users.id"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # pending | written | failed | skipped; repo_ref is the PR URL or the path written
    repo_status: Mapped[str | None] = mapped_column(String(16))
    repo_ref: Mapped[str | None] = mapped_column(Text)
    repo_error: Mapped[str | None] = mapped_column(Text)


class DoiReference(Base):
    """A publication's metadata by DOI (upper case), fetched from Crossref or,
    failing that, DataCite, for `summary.contribution._reference`. Shared, as
    a DOI is the same publication on every node. A cache: a search rebuild
    reads it but never calls out, and it can always be fetched again.

    status: pending (never fetched) | ok | not_found | error. A row is fetched
    again once `due_at` passes: a week after a success (n_citations moves),
    sooner after an error. `openalex` is the OpenAlex work for the DOI (ORCIDs,
    citations, abstract, open access), `{}` when OpenAlex doesn't have it."""

    __tablename__ = "doi_references"
    __table_args__ = {"schema": SHARED_SCHEMA}
    doi: Mapped[str] = mapped_column(String(255), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    source: Mapped[str | None] = mapped_column(String(16))  # crossref | datacite
    reference: Mapped[dict | None] = mapped_column(JSON)  # the legacy _reference shape
    raw: Mapped[dict | None] = mapped_column(JSON)  # the registry's record as fetched
    openalex: Mapped[dict | None] = mapped_column(JSON)  # the OpenAlex work, as fetched
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class ImportTemplate(Base):
    """A user's saved import settings for one sheet (legacy MagIC
    data_importer.jsx "Import Settings Template"): the table name, header-row
    count, column map and excluded columns, reused on the next upload. Shared
    schema, beside the accounts; `node` keeps each node's templates apart, as
    they name its data model's tables and columns."""

    __tablename__ = "import_templates"
    __table_args__ = (UniqueConstraint("user_id", "node", "name"), {"schema": SHARED_SCHEMA})
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SHARED_SCHEMA}.users.id", ondelete="CASCADE"), index=True
    )
    node: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(255))
    settings: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
