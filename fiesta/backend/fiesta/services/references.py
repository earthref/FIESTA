"""Publication metadata for contributions' reference DOIs, from Crossref or,
failing that, DataCite (as the legacy MagIC app's getReferenceMetadata did).

Saving a revision with a DOI asks for it (`request`, in the same transaction);
the outbox worker fetches due DOIs (`drain`) into the shared `doi_references`
cache and sets `summary.contribution._reference` on the search docs of every
contribution citing them, falling back to reindex events when search is down.
Indexing reads the cache (`lookup`) and never calls out, so a registry outage
only leaves `_reference` as `{doi}`. Each DOI is fetched again a week later,
which keeps `n_citations` current. The worker fetches in its own loop
(`serve`), beside the outbox's indexing; a registry's 429 pauses it for the
Retry-After it asks, and the DOIs it was refused keep their place in line.

OpenAlex is asked too (`fetch_openalex`): its ORCIDs fill in authors the
registry has none for, and `n_citations` is the larger of the registry's and
OpenAlex's counts (each sees only the citing works it indexes). The rest of
its work (abstract, citations per year, topics, open access) stays out of the
search docs, which every row of a contribution carries: `details` serves it
from the cache (`/v2/portal/references/{doi}`).

`_reference` keeps the legacy shape: source, doi, title, journal, year,
keywords, citation ("Smith et al. (2014)"), authors [{family, given, _name,
affiliation, _orcid}], long_authors, n_citations, html, and long_citation
(the html citation as plain text).

Where a registry holds a record wrongly (a publisher's deposit with U+FFFD
for an accented letter), `configurations/references/corrections.yaml`
overrides its fields; `apply_corrections` (run by `fiesta init`) brings the
cache and search docs up to date with that file.
"""

import asyncio
import html
import logging
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from functools import cache
from urllib.parse import quote

import httpx
import yaml
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from fiesta.db.models import Contribution, DoiReference
from fiesta.db.session import get_sessionmaker
from fiesta.settings import get_settings

logger = logging.getLogger(__name__)

DOI_RE = re.compile(r"10\.\d{4,9}/\S+")
CROSSREF = "https://api.crossref.org/works/"
DATACITE = "https://api.datacite.org/dois/"
OPENALEX = "https://api.openalex.org/works/doi:"
OPENALEX_FIELDS = (
    "id,cited_by_count,counts_by_year,authorships,abstract_inverted_index,"
    "open_access,best_oa_location,topics,keywords"
)
# An OpenAlex lookup that failed: the row keeps the work it had.
KEEP = object()
REFRESH = timedelta(days=7)
RETRY = timedelta(hours=1)
MAX_RETRY = timedelta(days=7)
BATCH = 20
# Crossref's polite pool allows 3 concurrent requests.
CONCURRENCY = 3
TIMEOUT = 20.0
# A 429 without a usable Retry-After waits this long; none waits longer than MAX_WAIT.
RATE_LIMIT_WAIT = 60.0
MAX_WAIT = 3600.0


class RateLimited(httpx.HTTPError):
    """A registry answered 429: stop asking until `wait` seconds have passed."""

    def __init__(self, url: str, retry_after: str | None):
        try:
            wait = float(retry_after) if retry_after else RATE_LIMIT_WAIT
        except ValueError:  # an HTTP date: not worth parsing, wait the default
            wait = RATE_LIMIT_WAIT
        self.wait = min(max(wait, 1.0), MAX_WAIT)
        super().__init__(f"429 Too Many Requests from {url}; retry in {self.wait:.0f}s")


def _raise_for(response: httpx.Response) -> None:
    if response.status_code == 429:
        raise RateLimited(str(response.url), response.headers.get("Retry-After"))
    response.raise_for_status()
    raise httpx.HTTPError(f"{response.url.host} answered {response.status_code}")


def normalize(doi: str | None) -> str | None:
    """A DOI as the cache keys it (upper case, as legacy stored it), from a
    bare DOI, a doi.org URL or "doi:..."; None when there is none."""
    match = DOI_RE.search(doi or "")
    return match.group(0).rstrip(".,;").upper() if match else None


async def request(session, doi: str | None) -> None:
    """Ask for a DOI's metadata, unless it is already known or asked for."""
    if key := normalize(doi):
        await session.execute(
            insert(DoiReference)
            .values(doi=key, status="pending", attempts=0, due_at=datetime.now(UTC))
            .on_conflict_do_nothing()
        )


async def lookup(session, doi: str | None) -> dict | None:
    """The cached `_reference` of a DOI, or None before a successful fetch."""
    if not (key := normalize(doi)):
        return None
    row = await session.get(DoiReference, key)
    return row.reference if row is not None and row.status == "ok" else None


async def resolve(session, doi: str | None) -> DoiReference | None:
    """A DOI's cache row, fetched now (not by the outbox worker) unless it is
    already known: `ok`, or `not_found` within the last hour (saving the DOI
    again asks once more, see `retry`). Used where a person waits on the
    answer: the private workspace's DOI check and publishing. Search is not
    touched: the caller commits, and reindexes a contribution that cites the
    DOI when the row becomes `ok` (indexing reads `_reference` from the cache)."""
    if not (key := normalize(doi)):
        return None
    row = await session.get(DoiReference, key)
    if row is None:
        row = DoiReference(doi=key, status="pending", attempts=0, due_at=datetime.now(UTC))
        session.add(row)
    recent = row.fetched_at and datetime.now(UTC) - row.fetched_at < RETRY
    if row.status == "ok" or (row.status == "not_found" and recent):
        return row
    try:
        async with _client() as client:
            outcome = await fetch(client, key)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        outcome = exc
    await _apply(row, outcome)
    return row


async def retry(session, doi: str | None) -> None:
    """Ask again for a DOI the registries did not know: a DOI registers some
    hours after a paper is published, so saving it again checks once more."""
    key = normalize(doi)
    row = await session.get(DoiReference, key) if key else None
    if row is not None and row.status != "ok":
        row.status, row.fetched_at, row.due_at = "pending", None, datetime.now(UTC)


# --- Corrections to the registries' records -------------------------------------

CORRECTABLE = ("title", "journal", "year", "volume", "issue", "page")


@cache
def corrections() -> dict[str, dict]:
    """`configurations/references/corrections.yaml` (beside the config file),
    keyed by normalized DOI; empty when there is no such file. A malformed
    entry raises (test_domain loads the file, so CI refuses it)."""
    path = get_settings().config_file.resolve().parent / "references" / "corrections.yaml"
    if not path.is_file():
        return {}
    fixes: dict[str, dict] = {}
    for doi, fields in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).items():
        key = normalize(str(doi))
        if not key or not isinstance(fields, dict):
            raise ValueError(f"{path.name}: {doi!r} is not a DOI with fields to correct")
        if unknown := set(fields) - {*CORRECTABLE, "note"}:
            raise ValueError(f"{path.name}: {doi}: unknown fields {sorted(unknown)}")
        if key in fixes:
            raise ValueError(f"{path.name}: {doi} is listed twice")
        fixes[key] = {k: v for k, v in fields.items() if k in CORRECTABLE}
    return fixes


async def apply_corrections() -> int:
    """Rebuild each cached reference with a correction from its stored registry
    record, and set the ones that changed on their contributions' search docs
    (a reindex where search is down). Idempotent; returns the number of
    contributions updated."""
    if not (fixes := corrections()):
        return 0
    changed = {}
    async with get_sessionmaker()() as session:
        rows = (
            (
                await session.execute(
                    select(DoiReference).where(
                        DoiReference.doi.in_(list(fixes)), DoiReference.status == "ok"
                    )
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            if (reference := build(row.source, row.raw, row.openalex)) != row.reference:
                row.reference = changed[row.doi] = reference
        await session.commit()
    return await update_contributions(changed) if changed else 0


# --- The registries' records, in the legacy shape ------------------------------


def _family(name: str) -> str:
    # "SMITH" -> "Smith", as legacy's startCase(lowerCase()).
    return name.title() if name and name == name.upper() else name


def _reference(
    source: str,
    doi: str,
    *,
    title: str | None,
    journal: str | None,
    year: int | None,
    keywords: list[str],
    authors: list[dict],
    n_citations: int | None,
    volume: str | None = None,
    issue: str | None = None,
    page: str | None = None,
) -> dict:
    if fix := corrections().get(normalize(doi) or ""):
        title = fix.get("title", title)
        journal = fix.get("journal", journal)
        year = int(fix["year"]) if "year" in fix else year
        volume = str(fix["volume"]) if "volume" in fix else volume
        issue = str(fix["issue"]) if "issue" in fix else issue
        page = str(fix["page"]) if "page" in fix else page
    ref: dict = {"source": source, "doi": doi.upper()}
    if title:
        ref["title"] = title
    if journal:
        ref["journal"] = journal
    if year:
        ref["year"] = year
    if keywords:
        ref["keywords"] = keywords
    families = [a["family"] for a in authors if a.get("family")]
    if families:
        citation = (
            families[0]
            if len(families) == 1
            else f"{families[0]} & {families[1]}"
            if len(families) == 2
            else f"{families[0]} et al."
        )
        ref["citation"] = f"{citation} ({year})" if year else citation
    if authors:
        ref["authors"] = authors
        ref["long_authors"] = ", ".join(
            " ".join(p for p in (a.get("given"), a.get("family")) if p) for a in authors
        )
    if n_citations:
        ref["n_citations"] = n_citations
    where = "".join(
        [
            f" {volume}" if volume else "",
            f" ({issue})" if issue else "",
            f":{page}" if page else "",
        ]
    )
    head = f"{ref.get('long_authors') or 'Unknown Authors'} ({year or 'Unknown Year'})."
    body = f"{title or 'Unknown Title'}. {journal or 'Unknown Journal'}{where}."
    ref["long_citation"] = f"{head} {body} doi:{ref['doi']}."
    ref["html"] = (
        f"<b>{ref.get('long_authors') or '<i>Unknown Authors</i>'} "
        f"({year or '<i>Unknown Year</i>'}).</b> {title or '<i>Unknown Title</i>'}. "
        f"<i>{journal or 'Unknown Journal'}{where}. doi:<a href='//dx.doi.org/{ref['doi']}'>"
        f"{ref['doi']}</a>.</i>"
    ).replace('"', "'")
    return ref


def _author(family: str, given: str | None, affiliations: list[str], orcid: str | None) -> dict:
    family = _family(family)
    initial = (given or "").strip()[:1].upper()
    author: dict = {"family": family, "_name": f"{initial}. {family}" if initial else family}
    if given:
        author["given"] = given
    if affiliations:
        author["affiliation"] = affiliations
    if orcid:
        author["_orcid"] = orcid.rstrip("/").rsplit("/", 1)[-1]
    return author


def from_crossref(d: dict) -> dict:
    """A Crossref work (`message` of /works/{doi})."""

    def year_of(key: str) -> int | None:
        parts = (d.get(key) or {}).get("date-parts") or [[None]]
        return parts[0][0] if parts and parts[0] else None

    # Print, then online, then accepted (legacy's order), then Crossref's own.
    year = next(
        (
            y
            for k in ("published-print", "published-online", "accepted", "issued")
            if (y := year_of(k))
        ),
        None,
    )
    authors = [
        _author(
            a.get("family") or a.get("name") or "",
            a.get("given"),
            [f["name"] for f in a.get("affiliation") or [] if f.get("name")],
            a.get("ORCID"),
        )
        for a in d.get("author") or []
    ]
    return _reference(
        "crossref",
        d["DOI"],
        title=(d.get("title") or [None])[0],
        journal=(d.get("container-title") or [None])[0],
        year=year,
        keywords=d.get("subject") or [],
        authors=authors,
        n_citations=d.get("is-referenced-by-count"),
        volume=d.get("volume"),
        issue=d.get("issue"),
        page=d.get("page"),
    )


def from_datacite(d: dict) -> dict:
    """A DataCite DOI's `data.attributes` (of /dois/{doi})."""
    authors = []
    for c in d.get("creators") or []:
        family, given = c.get("familyName"), c.get("givenName")
        name = c.get("name") or ""
        if not family and c.get("nameType") == "Organizational":
            family = name
        elif not family and "," in name:
            # DataCite's "Family, Given".
            family, _, given = (p.strip() for p in name.partition(","))
        elif not family:
            # "Given Family" (legacy split on the last space).
            given, _, family = name.rpartition(" ")
        orcid = next(
            (
                i.get("nameIdentifier")
                for i in c.get("nameIdentifiers") or []
                if (i.get("nameIdentifierScheme") or "").upper() == "ORCID"
            ),
            None,
        )
        affiliations = [
            a if isinstance(a, str) else a.get("name") for a in c.get("affiliation") or []
        ]
        authors.append(_author(family or "", given or None, [a for a in affiliations if a], orcid))
    publisher = d.get("publisher")
    year = d.get("publicationYear")
    return _reference(
        "datacite",
        d["doi"],
        title=((d.get("titles") or [{}])[0]).get("title"),
        journal=publisher.get("name") if isinstance(publisher, dict) else publisher,
        year=int(year) if str(year or "").isdigit() else None,
        keywords=[s["subject"] for s in d.get("subjects") or [] if s.get("subject")],
        authors=authors,
        n_citations=d.get("citationCount"),
    )


# --- OpenAlex ------------------------------------------------------------------


def _fold(text: str) -> str:
    """Lower case without accents, for comparing names across sources."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()


def _openalex_orcids(authors: list[dict], authorships: list[dict]) -> dict[int, str]:
    """ORCIDs for the registry's authors that have none, by index: the
    OpenAlex author in the same position when the family name matches, else
    the only OpenAlex author with that family name. An ORCID is used once."""
    names = [
        (
            f"{_fold(a.get('raw_author_name') or '')} "
            f"{_fold((a.get('author') or {}).get('display_name') or '')}",
            ((a.get("author") or {}).get("orcid") or "").rstrip("/").rsplit("/", 1)[-1],
        )
        for a in authorships
    ]
    used = {a["_orcid"] for a in authors if a.get("_orcid")}
    found: dict[int, str] = {}
    for i, author in enumerate(authors):
        family = _fold(author.get("family") or "")
        if author.get("_orcid") or not family:
            continue
        pattern = re.compile(rf"\b{re.escape(family)}\b")
        if i < len(names) and pattern.search(names[i][0]):
            candidates = [i]
        else:
            candidates = [j for j, (name, _) in enumerate(names) if pattern.search(name)]
        if len(candidates) == 1 and (orcid := names[candidates[0]][1]) and orcid not in used:
            found[i] = orcid
            used.add(orcid)
    return found


def with_openalex(ref: dict, work: dict | None) -> dict:
    """The registry's `_reference` with OpenAlex's ORCIDs filled in and the
    larger of the two citation counts."""
    if not work:
        return ref
    ref = dict(ref)
    if counts := [n for n in (ref.get("n_citations"), work.get("cited_by_count")) if n]:
        ref["n_citations"] = max(counts)
    if (authors := ref.get("authors")) and (
        orcids := _openalex_orcids(authors, work.get("authorships") or [])
    ):
        ref["authors"] = [
            {**a, "_orcid": orcids[i]} if i in orcids else a for i, a in enumerate(authors)
        ]
    return ref


def build(source: str | None, raw: dict, openalex: dict | None = None) -> dict:
    """A cached DOI's `_reference`: its registry record, its correction, and
    its OpenAlex work."""
    ref = from_crossref(raw) if source == "crossref" else from_datacite(raw)
    return with_openalex(ref, openalex)


def _plain(markup: str | None) -> str | None:
    """Text of a JATS / HTML abstract, without a leading "Abstract" heading."""
    if not markup:
        return None
    text = html.unescape(re.sub(r"<[^>]+>", " ", markup))
    text = re.sub(r"^\s*abstract\b[:.]?", "", " ".join(text.split()), flags=re.IGNORECASE)
    return text.strip() or None


def _uninvert(index: dict | None) -> str | None:
    """OpenAlex's abstract_inverted_index ({word: [positions]}) as text."""
    if not index:
        return None
    words = sorted((p, word) for word, positions in index.items() for p in positions)
    return " ".join(word for _, word in words) or None


def details(row: DoiReference) -> dict:
    """What the contribution page shows about a cached DOI beyond `_reference`:
    the abstract (the registry's, else OpenAlex's), and OpenAlex's citations per
    year, topics, keywords and free-to-read copy."""
    raw, work = row.raw or {}, row.openalex or {}
    if row.source == "crossref":
        abstract = _plain(raw.get("abstract"))
    else:
        abstract = next(
            (
                _plain(d.get("description"))
                for d in raw.get("descriptions") or []
                if d.get("descriptionType") == "Abstract"
            ),
            None,
        )
    out: dict = {"reference": row.reference or {"doi": row.doi}}
    if abstract := abstract or _uninvert(work.get("abstract_inverted_index")):
        out["abstract"] = abstract
    if not work:
        return out
    out["openalex"] = work.get("id")
    out["citations_by_year"] = sorted(
        (
            {"year": c["year"], "count": c.get("cited_by_count") or 0}
            for c in work.get("counts_by_year") or []
            if c.get("year")
        ),
        key=lambda c: c["year"],
    )
    out["topics"] = [t["display_name"] for t in work.get("topics") or [] if t.get("display_name")]
    out["keywords"] = [
        k["display_name"] for k in work.get("keywords") or [] if k.get("display_name")
    ]
    access, best = work.get("open_access") or {}, work.get("best_oa_location") or {}
    url = best.get("pdf_url") or best.get("landing_page_url") or access.get("oa_url")
    if access.get("is_oa") and url:
        out["open_access"] = {"url": url, "status": access.get("oa_status")}
    return out


# --- Fetching ------------------------------------------------------------------


async def fetch_openalex(client: httpx.AsyncClient, doi: str):
    """The OpenAlex work for a DOI, `{}` when OpenAlex doesn't have it, or
    KEEP when the lookup failed (it never fails the registry fetch)."""
    params = {"select": OPENALEX_FIELDS}
    if key := get_settings().openalex_api_key:
        params["api_key"] = key
    try:
        response = await client.get(OPENALEX + quote(doi.lower(), safe="/"), params=params)
        if response.status_code == 404:
            return {}
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("openalex %s: %s", doi, exc)
        return KEEP


async def fetch(client: httpx.AsyncClient, doi: str) -> tuple:
    """(status, source, raw record, OpenAlex work): ok, not_found (in neither
    registry), or error (to retry). Crossref first; DataCite for DOIs it
    doesn't know; OpenAlex for a DOI either has."""
    response = await client.get(CROSSREF + quote(doi, safe="/"))
    if response.status_code == 200:
        raw = response.json()["message"]
        return "ok", "crossref", raw, await fetch_openalex(client, doi)
    if response.status_code != 404:
        _raise_for(response)
    response = await client.get(DATACITE + quote(doi, safe="/"))
    if response.status_code == 200:
        raw = response.json()["data"]["attributes"]
        return "ok", "datacite", raw, await fetch_openalex(client, doi)
    if response.status_code == 404:
        return "not_found", None, None, KEEP
    _raise_for(response)


def _client() -> httpx.AsyncClient:
    # Crossref's polite pool: say who is asking and how to reach them.
    agent = f"EarthRef-FIESTA/1.0 (https://earthref.org; mailto:{get_settings().smtp_from})"
    return httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": agent}, follow_redirects=True)


async def _apply(row: DoiReference, outcome) -> bool:
    """Store a fetch's outcome on its row; whether its _reference changed."""
    now = datetime.now(UTC)
    row.attempts += 1
    if isinstance(outcome, BaseException):
        if row.status != "ok":  # a refresh that fails keeps what it had
            row.status = "error"
        row.error = f"{type(outcome).__name__}: {outcome}"[:1000]
        row.due_at = now + min(RETRY * 2 ** (row.attempts - 1), MAX_RETRY)
        return False
    status, source, raw, *rest = outcome
    work = rest[0] if rest and rest[0] is not KEEP else row.openalex
    row.error = None
    row.attempts = 0
    row.fetched_at = now
    row.due_at = now + REFRESH
    if status != "ok":
        row.status = status
        return False
    try:
        reference = build(source, raw, work)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        if row.status != "ok":
            row.status = "error"
        row.error = f"unreadable {source} record: {exc}"[:1000]
        return False
    changed = row.status != "ok" or row.reference != reference
    row.status, row.source, row.raw, row.reference = "ok", source, raw, reference
    row.openalex = work
    return changed


async def drain(limit: int = BATCH) -> dict:
    """Fetch up to `limit` due DOIs and bring their contributions' search
    docs up to date; returns counts by outcome. A 429 stops the batch: the
    DOIs it left unfetched (and the one refused) keep their place in the
    queue, untouched, and `wait` says how many seconds to leave the
    registries alone before draining again (0 when not rate limited)."""
    counts = {"ok": 0, "not_found": 0, "error": 0, "limited": 0, "updated": 0, "wait": 0.0}
    async with get_sessionmaker()() as session:
        rows = (
            (
                await session.execute(
                    select(DoiReference)
                    .where(DoiReference.due_at <= datetime.now(UTC))
                    .order_by(DoiReference.due_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            return counts
        gate = asyncio.Semaphore(CONCURRENCY)
        limited: list[RateLimited] = []
        async with _client() as client:

            async def one(doi):
                async with gate:
                    if limited:
                        return None  # not asked: a registry is rate limiting us
                    try:
                        return await fetch(client, doi)
                    except RateLimited as exc:
                        limited.append(exc)
                        return None

            outcomes = await asyncio.gather(*(one(r.doi) for r in rows), return_exceptions=True)
        changed = {}
        for row, outcome in zip(rows, outcomes, strict=True):
            if outcome is None:
                counts["limited"] += 1
                continue
            if await _apply(row, outcome):
                changed[row.doi] = row.reference
            counts["error" if isinstance(outcome, BaseException) else row.status] += 1
            if isinstance(outcome, BaseException):
                logger.warning("reference %s: %s", row.doi, row.error)
        await session.commit()
    if limited:
        counts["wait"] = max(exc.wait for exc in limited)
        logger.warning("reference fetch rate limited: %s", limited[0])
    if changed:
        counts["updated"] = await update_contributions(changed)
    return counts


async def serve(idle: float = 15.0) -> None:
    """Fetch due DOIs forever, on its own (the outbox worker runs it beside the
    event loop, so a long indexing pass never holds the fetches back, nor a
    slow search update the indexing): back to back while there are some,
    `idle` seconds apart when there are none, as long as a 429 asks."""
    while True:
        try:
            counts = await drain()
        except Exception as exc:
            logger.warning("reference fetch failed: %s", exc)
            counts = {}
        if counts.get("wait"):
            await asyncio.sleep(counts["wait"])
        elif not any(counts.get(k) for k in ("ok", "not_found", "error")):
            await asyncio.sleep(idle)
        else:
            await asyncio.sleep(1)


async def update_contributions(references: dict[str, dict]) -> int:
    """Set `_reference` on the search docs of every contribution citing these
    DOIs, on every node; where search can't be updated, queue a reindex."""
    from fiesta.nodeconfig import get_deployment
    from fiesta.search.client import get_opensearch
    from fiesta.search.documents import set_contribution_reference
    from fiesta.services.revisions import enqueue

    updated = 0
    for node in get_deployment().node_list:
        async with get_sessionmaker(node.node.slug)() as session:
            # By the DOI as normalized: a stored one may be a URL or lower case.
            cited = (
                await session.execute(
                    select(Contribution.id, Contribution.reference_doi).where(
                        Contribution.reference_doi.is_not(None),
                        Contribution.head_revision.is_not(None),
                        Contribution.deleted_at.is_(None),
                    )
                )
            ).all()
            for cid, doi in cited:
                if (reference := references.get(normalize(doi) or "")) is None:
                    continue
                contribution = await session.get(Contribution, cid)
                try:
                    await set_contribution_reference(
                        get_opensearch(), node.search_index, contribution.id, reference
                    )
                    updated += 1
                except Exception as exc:
                    logger.warning(
                        "reference of %s/%s left to a reindex: %s",
                        node.node.slug,
                        contribution.id,
                        exc,
                    )
                    enqueue(session, contribution, kind="index")
            await session.commit()
    return updated


async def request_all() -> dict[str, int]:
    """Ask for the DOI of every contribution on every node (the backfill);
    returns the number of distinct DOIs per node."""
    from fiesta.nodeconfig import get_deployment

    found = {}
    for node in get_deployment().node_list:
        async with get_sessionmaker(node.node.slug)() as session:
            dois = (
                await session.execute(
                    select(Contribution.reference_doi)
                    .where(
                        Contribution.reference_doi.is_not(None),
                        Contribution.reference_doi != "",
                        Contribution.deleted_at.is_(None),
                    )
                    .distinct()
                )
            ).scalars()
            keys = {k for d in dois if (k := normalize(d))}
            for key in keys:
                await request(session, key)
            await session.commit()
            found[node.node.slug] = len(keys)
    return found


async def refresh_all() -> int:
    """Make every fetched DOI due now (a full refresh)."""
    from sqlalchemy import update

    async with get_sessionmaker()() as session:
        result = await session.execute(
            update(DoiReference)
            .where(DoiReference.status != "pending")
            .values(due_at=datetime.now(UTC))
        )
        await session.commit()
        return result.rowcount
