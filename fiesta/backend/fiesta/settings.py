"""Environment settings (infrastructure/secrets).

Node identity, data model, branding, etc. live in the deployment YAML
(see fiesta.nodeconfig); this module only covers where the infrastructure
lives and credentials — the parts that differ between environments, not
between nodes.
"""

import re
import ssl
import tempfile
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

# libpq connection parameters that asyncpg does not accept as keyword
# arguments. They are honoured by translating them in sqlalchemy_connect_args()
# (or, for procrastinate, by handing the URL to psycopg/libpq unchanged).
_LIBPQ_ONLY = {
    "sslmode",
    "sslrootcert",
    "sslcert",
    "sslkey",
    "sslcrl",
    "sslsni",
    "sslcompression",
    "sslminprotocolversion",
    "sslmaxprotocolversion",
    "channel_binding",
    "gssencmode",
    "target_session_attrs",
    "connect_timeout",
    "application_name",
    "options",
    "passfile",
    "hostaddr",
    "service",
}


CONTRIBUTIONS_MODES = ("public", "source")


def parse_contributions_mode(value: str) -> tuple[str, dict[str, str]]:
    """`source,karar=public` -> ("source", {"karar": "public"})."""
    default, nodes = "public", {}
    for part in (p.strip().lower() for p in value.split(",")):
        if not part:
            continue
        slug, _, mode = part.rpartition("=")
        if mode not in CONTRIBUTIONS_MODES:
            raise ValueError(f"contributions mode {mode!r}: use one of {CONTRIBUTIONS_MODES}")
        if slug:
            nodes[slug.strip()] = mode
        else:
            default = mode
    return default, nodes


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FIESTA_", env_file=".env", extra="ignore")

    environment: str = "production"

    # The deployment YAML: `configurations/fiesta.yaml` lists every node one API
    # process serves. FIESTA_NODE (comma-separated keys or slugs) narrows it
    # for a local stack; empty means every node in the file.
    config_file: Path = Path("../../configurations/fiesta.yaml")
    node: str = ""

    # Where node configuration is read from. "db": each node's published
    # revision in Postgres (`fiesta init` imports the YAML files; the admin UI
    # drafts and publishes new revisions). "files": the YAML files only, and
    # node editing in the admin UI is off (unit tests, a local stack that
    # should run this checkout's YAML against another environment's database).
    node_config_source: str = "db"
    # Where published node revisions are unpacked for NodeConfig to load.
    node_cache_dir: Path = Path(tempfile.gettempdir()) / "fiesta-node-config"
    # Where a published node revision is written to git: "none"; "files" (the
    # directory of config_file, i.e. this checkout -- local development); or
    # "github" (a commit on the branch node-config/<slug> of github_repo and a
    # pull request into github_base_branch, opened by the worker).
    config_publish: str = "none"
    github_repo: str = "earthref/FIESTA"
    github_token: str = ""
    github_base_branch: str = "main"
    github_config_path: str = "configurations"
    github_pr_label: str = "internal"
    # Ask GitHub to merge the pull request once CI passes (the repository must
    # allow auto-merge).
    github_auto_merge: bool = False

    # Postgres. Either SQLAlchemy form (postgresql+asyncpg://...) or a plain
    # libpq URL as used by psql (postgresql://...?sslmode=verify-full&
    # sslrootcert=system&target_session_attrs=read-write); both work.
    database_url: str = "postgresql+asyncpg://fiesta:fiesta@localhost:5432/fiesta"
    # Schema holding the tables shared by every node (user accounts). Each
    # node's own tables live in a schema named after its slug (magic, cdr, ...).
    db_shared_schema: str = "public"

    # OpenSearch. Credentials and TLS come from the URL
    # (https://user:pass@host:9400); verification uses the system CA bundle
    # unless opensearch_ca_certs points at a file.
    opensearch_url: str = "http://localhost:9200"
    opensearch_verify_certs: bool = True
    opensearch_ca_certs: str | None = None
    # Prepended to every node's `search.index` (fiesta- -> fiesta-magic). Use it
    # when FIESTA shares a cluster with other applications: `fiesta rebuild`
    # deletes and recreates the node's index, so the name must be FIESTA's own.
    index_prefix: str = ""

    # S3. s3_endpoint is set for RustFS / other S3-compatible stores and left
    # empty for AWS itself. With s3_bucket set, every node stores its objects
    # in that one bucket under a "<slug>/" key prefix instead of the per-node
    # bucket named in its YAML (AWS bucket names are global, so "magic" is not
    # available there).
    s3_endpoint: str | None = "http://localhost:9000"
    s3_access_key: str = "fiesta"
    s3_secret_key: str = "fiesta-secret"
    s3_region: str = "us-east-1"
    s3_bucket: str | None = None

    secret_key: str = "change-me"
    access_token_expire_minutes: int = 60 * 24

    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_from: str = "noreply@earthref.org"
    # Where "Having trouble? Email Us" messages go (POST /v2/contact).
    contact_email: str = "webmaster@earthref.org"

    # Sign-in (fiesta.auth): an emailed one-time link, or an external account.
    # A provider is offered once its client id and secret are both set. Each
    # provider's app registers one redirect URI, <oauth_redirect_base>/auth/
    # oauth/<provider>/callback; empty derives the base from the request
    # (the API's public /v2 root, which differs per node prefix).
    sign_in_link_minutes: int = 15
    # Origins a sign-in may return to (where links point), besides api.site_url's
    # and cors_origins: a copy of the site on another host (["https://dev.earthref.org"]).
    # Never taken from request headers, which a client can forge.
    sign_in_origins: list[str] = []
    oauth_redirect_base: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    microsoft_client_id: str = ""
    microsoft_client_secret: str = ""
    github_client_id: str = ""
    github_client_secret: str = ""
    orcid_client_id: str = ""
    orcid_client_secret: str = ""
    orcid_url: str = "https://orcid.org"  # https://sandbox.orcid.org to test

    # OpenAlex API key (openalex.org/settings/api), sent with the reference
    # lookups when set; empty uses the anonymous allowance.
    openalex_api_key: str = ""

    cors_origins: list[str] = ["http://localhost:5173"]

    # The largest request body a contribution route takes: an upload, and the
    # text POST /upgrade converts. The SPA's nginx (client_max_body_size) and
    # the deploy proxy stop larger uploads first; keep the three in step.
    max_upload_bytes: int = 512 * 1024**2

    # The search-indexing outbox (fiesta.services.outbox). A claimed event is
    # leased for outbox_lease_seconds and the lease renewed while it is worked
    # on; a failed one is retried after an exponential backoff (doubling from
    # outbox_retry_seconds, at most outbox_retry_max_seconds) and given up
    # after outbox_max_attempts (left incomplete, its contribution `failed`).
    outbox_lease_seconds: int = 600
    outbox_retry_seconds: int = 60
    outbox_retry_max_seconds: int = 6 * 3600
    outbox_max_attempts: int = 5
    # `fiesta outbox-worker` runs each event in a child process: a node's
    # events share outbox_concurrency children, and an event whose revision
    # file is over outbox_large_bytes runs alone in a fresh child of its own
    # (one at a time across nodes), so it neither starves the rest nor keeps
    # its memory after it finishes.
    outbox_concurrency: int = 2
    outbox_large_bytes: int = 32 * 1024**2

    # Path prefix the API is published under when a reverse proxy strips one
    # before the request reaches uvicorn (routes stay at /v2); this only tells
    # FastAPI where to advertise /v2/docs and openapi.json. "" or "/" means the
    # API owns the hostname (api.earthref.org).
    root_path: str = ""

    # Scheduled operations (`fiesta ops-worker`, see docs/ops-scheduler.md).
    # The schedules file; empty means `ops/schedules.yaml` beside config_file.
    ops_config_file: Path | None = None
    # Slack bot token (xoxb-..., scope chat:write) the ops worker and the
    # missed-run watchdog post with; the channel is in the schedules file.
    # Empty: messages are logged instead of posted.
    slack_bot_token: str = ""

    # Where each node's contributions come from (docs/data-sources.md).
    # "public": people contribute through FIESTA (upload, publish, new
    # versions). "source": FIESTA mirrors the node's data source (until the
    # cutover, its Meteor app): user writes are refused and a node admin's sync
    # script writes through /v2/{node}/source. A comma-separated list, a mode
    # for every node plus `<slug>=<mode>` exceptions: `source,karar=public`.
    # Empty: the deployment file's `api.contributions_mode` (configurations/fiesta.yaml
    # says `source` until the cutover); local stacks and tests set `public`.
    contributions_mode: str = ""
    # The per-node sync scripts (`<slug>.py`); empty: `configurations/sources/` beside
    # config_file (configurations/sources/).
    sources_dir: Path | None = None
    # The node plugins, one folder each (`<name>/plugin.py` + its UI, tests and
    # README); empty: `plugins/` beside config_file (docs/plugins.md).
    plugins_dir: Path | None = None

    @field_validator("contributions_mode")
    @classmethod
    def _contributions_mode(cls, value: str) -> str:
        parse_contributions_mode(value)
        return value

    @property
    def sources_path(self) -> Path:
        return (self.sources_dir or self.config_file.resolve().parent / "sources").resolve()

    @property
    def plugins_path(self) -> Path:
        return (self.plugins_dir or self.config_file.resolve().parent / "plugins").resolve()

    @field_validator(
        "s3_endpoint",
        "s3_bucket",
        "opensearch_ca_certs",
        "ops_config_file",
        "sources_dir",
        "plugins_dir",
        mode="before",
    )
    @classmethod
    def _empty_is_none(cls, value):
        """FIESTA_S3_ENDPOINT= (empty) in an env file means "unset"."""
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def fastapi_root_path(self) -> str:
        """root_path in the form FastAPI expects: no trailing slash, "" for root."""
        return "/" + self.root_path.strip("/") if self.root_path.strip("/") else ""

    @property
    def sqlalchemy_url(self) -> URL:
        """database_url as an asyncpg SQLAlchemy URL, minus libpq-only params."""
        url = make_url(self.database_url).set(drivername="postgresql+asyncpg")
        return url.set(query={k: v for k, v in url.query.items() if k not in _LIBPQ_ONLY})

    def sqlalchemy_connect_args(self) -> dict:
        """asyncpg connect kwargs equivalent to the libpq params in database_url.

        sslmode=verify-full with sslrootcert=system (libpq 16+) becomes an
        SSLContext built from the system CA bundle with hostname checking;
        a file path for sslrootcert is loaded on top of it."""
        query = make_url(self.database_url).query
        args: dict = {}
        sslmode = query.get("sslmode")
        rootcert = query.get("sslrootcert")
        if sslmode == "disable":
            args["ssl"] = False
        elif sslmode in ("verify-ca", "verify-full"):
            ctx = ssl.create_default_context()
            if rootcert and rootcert != "system":
                ctx.load_verify_locations(cafile=rootcert)
            ctx.check_hostname = sslmode == "verify-full"
            ctx.verify_mode = ssl.CERT_REQUIRED
            args["ssl"] = ctx
        elif sslmode == "require":
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            args["ssl"] = ctx
        elif sslmode in ("allow", "prefer"):
            args["ssl"] = sslmode
        if "target_session_attrs" in query:
            args["target_session_attrs"] = query["target_session_attrs"]
        if "connect_timeout" in query:
            args["timeout"] = float(query["connect_timeout"])
        if "application_name" in query:
            args["server_settings"] = {"application_name": query["application_name"]}
        return args

    @property
    def procrastinate_dsn(self) -> str:
        """Procrastinate connects with psycopg (libpq), which understands the
        libpq params natively; only the SQLAlchemy driver suffix is dropped.

        psycopg[binary] bundles its own OpenSSL, whose default CA location is
        not the OS bundle, so `sslrootcert=system` fails verification against a
        public certificate. It becomes the CA file Python's ssl uses (the one
        asyncpg verifies with in sqlalchemy_connect_args)."""
        dsn = self.database_url.replace("postgresql+asyncpg://", "postgresql://")
        cafile = ssl.get_default_verify_paths().cafile
        if cafile:
            dsn = re.sub(
                r"(?<=[?&])sslrootcert=system(?=&|$)",
                "sslrootcert=" + quote(cafile, safe="/"),
                dsn,
            )
        return dsn


@lru_cache
def get_settings() -> Settings:
    """FIESTA_ENV_FILE names an alternative dotenv file (e.g. `.env.prod` for a
    host-run command against production). Real environment variables still win,
    and the file is parsed by pydantic, so URLs with `&` need no shell quoting."""
    import os

    env_file = os.environ.get("FIESTA_ENV_FILE")
    return Settings(_env_file=env_file) if env_file else Settings()
