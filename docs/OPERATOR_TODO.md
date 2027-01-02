# Operator TODO

The one place for actions only a human can do: credentials, money, DNS, vendor
registrations, production access, and product judgement calls. A "you'll need to
set X" said in chat and not written here is lost by the next session.
Maintained by `/operator-todo`. Never put a secret VALUE here, only its name.

Last updated: 2026-12-29

## A — Decisions

- [ ] **Approve Phase A (one FIESTA API).** Confirms: node in the path
      (`/v2/{node}/...`), `/api` folds into `/v2`, SPA talks to the API directly,
      SPA node comes from `FIESTA_NODE`. Then Claude starts A1 on a worktree branch.
      Unblocks: ROADMAP Phase A, B1, B3.
- [ ] **Hosting for the FIESTA API and frontends** (where, who pays, how deploys
      run). Unblocks: ROADMAP E1, B2.
- [ ] **Cutover shape**: `dev.earthref.org/<Node>/` first, then `earthref.org/<Node>/`
      as a proxy change (deployment.md) — confirm or change. Unblocks: E4.
- [x] **KdD legacy ownership.** Decided 2026-11-10: map "Roger Nielsen" to `rnielsen`'s
      email (`owner_names`); that day Claude synced all 264 to dev from the laptop (255 +
      9 retried after nginx 502s, 0 quarantined). The MARFIK3 schedule needs the same
      map as `/etc/fiesta/source-kdd-owners.json` (2026-11-10 section below).
      Was: 256 of 264 KdD contributions were bulk-loaded with only
      the display name "Roger Nielsen" and no handle; the shared user index has one
      matching account (`rnielsen`). Approve mapping it with
      `{"owner_names": {"Roger Nielsen": "<that account's email>"}}` in the gitignored
      `migration/kdd/owner_map.json` (`legacy-inventory --owner-map`; owner emails never
      go in checked-in config) so all 264 import; otherwise only the 8 with handles do.
      Since 2026-10-25 the scheduled KdD sync (`configurations/sources/kdd.py`) takes the same file as
      `--owner-map` (on MARFIK3, outside the repo); until then it quarantines those 256
      on every run (local test 2026-10-25: 264 read, 8 applied, 256 quarantined).
      Unblocks: KdD import (M5), a complete KdD mirror.
- [x] **Which CDR is real.** Decided 2026-09-28: import `cdr-3` only (665 contributions,
      bulk-loaded 2025-09-16, what the legacy search page shows). The 58 contributions in
      the `cdr` alias (`cdr-2`, model 1.0, ids overlapping with different content) are left
      behind. No CDR 3.0 model exists anywhere, so FIESTA CDR stays at 1.0: `1.0.json` is
      extended with every table and column cdr-3 carries (only `sections.label` was
      missing), and `legacy.data_model_version: "1.0"` in `configurations/cdr.yaml` imports every
      record as 1.0. CDR has no S3 buckets, so every record exports from the index. The
      contributor handle on every cdr-3 record is `cdr` (no account); decided 2026-09-29
      they go to the OSU-MGR steward account via `owner_handles` in the gitignored
      `migration/cdr/owner_map.json`. Unblocks: CDR import (M5).
- [ ] **CDR: the 665 cdr-3 contributions import invalid against 1.0** (decided
      2026-09-29: import as is; 1.0's `required()` and longitude rules unchanged). The
      2025 bulk load never filled required values: `measurements.experiment`, `quality`,
      `method_codes`, `citations` (all 309,650 rows); `sections.type` (2,769 rows);
      `contribution.lab_names` (665); `cores.method` (664). 561 cores give longitude
      as −180..180 where 1.0 allows 0..360; contribution 88 has no `lat`/`lon`. Decide
      per cause: fill values (a new version of each contribution), relax the rule in the
      model, or leave them flagged. Unblocks: nothing; CDR data quality only.
- [ ] **CDR: OSU-MGR XRF left out of legacy `cdr-3`.** On 2026-10-28 the public XRF
      scans of 46 OSU-MGR cores (164,572 rows) were added to `cdr-3`: appended to 28
      existing contributions and 18 new ones (ids 666–683). Four cores were held back:
      SLOR1909 1PU/3PU/4PU (cdr-3 #590–592), whose existing MST `mbs_corrected` is in
      cm (−104..264) while the XRF is in m, and SLM1801/1UW, which has no OSU-MGR
      section records and so no down-core depth. Decide: convert SLOR1909's MST depths
      to m, or the XRF to cm, then add them; give 1UW section tops in OSU-MGR. Also, 235
      more cores (691 files) have XRF under moratorium, to add as each one lifts.
      Unblocks: complete XRF in CDR.
- [ ] **CDR: cdr-3 #88 (HE0006/2JC) carries XRF that OSU-MGR holds under
      moratorium.** All ten of 2JC's XRF files are in `_moratorium_files` in the
      `osu-mgr` index, and cdr-3 #88 holds 14,022 of those XRF rows. Corrected
      2026-11-10: #88 is the one cdr-3 record that is not activated, so Meteor CDR
      does not publish it (its 682 public contributions are the other 682). Ask the
      OSU-MGR curators whether the moratorium has ended. Until they answer,
      `legacy.exclude_ids: [88]` in `configurations/cdr.yaml` keeps #88 out of FIESTA
      entirely (decided 2026-11-10); remove it from that list to sync it as a private
      contribution, or once released.
- [ ] **Rotate the `fiesta` OpenSearch password.** It is hard-coded in
      `osu-mgr/osu-mgr-pipeline` (`osu_mgr_to_cdr_pipeline.py`, `OPENSEARCH_HOST`,
      committed; private repo). Move it to that repo's `.env` (already loaded) and
      rotate it on MARFIK, then update FIESTA's `.env.prod`. Unblocks: nothing; security.
- [ ] **MagIC contributions with no owner account.** 40 legacy handles (66 contributions)
      match no `er_users` account — deleted account ids such as `user8928` (11 records) and
      `user10068` (4), plus two records with the literal handle `undefined`. Map them with
      `owner_overrides` / `owner_names` / `default_owner` in `configurations/magic.yaml`, or leave
      them out; a re-run of the sync picks them up incrementally. The list with ids is
      produced by `legacy-inventory` (report `errors`). Unblocks: nothing; parity only.
- [x] **ERDA legacy import: apply.** Done 2026-09-29 (run by the user: 2,568
      contributions, 0 errors; index repaired to 2,568/2,568 by `verify-index --fix`).
      `configurations/sources/erda.py` continues from it (section 2026-11-15 below).
      The original plan: (decisions made 2026-09-29: a steward account,
      kept with every owner email in the gitignored `migration/erda/owner_map.json`;
      deferred and lost-file records metadata only; test record 2741 excluded; details
      in `configurations/erda/README.md` "Legacy import"; output in the ERDA import worktree's
      `migration/erda/`). Re-run `legacy-inventory erda … --max-file-mb 100 --owner-map
      ../migration/erda/owner_map.json` (reuses the page/file caches; check the report
      has no `default_owner … not in er_users` error), review `owner_mapping.json` (198 names by exact full name; 21
      unmatched names → steward, 319 records), then `fiesta init` for `erda` on dev (the
      schema does not exist there yet), `ensure-owners … --apply`, `sync-legacy … --apply`,
      and drain the outbox. Unblocks: ERDA import (M5).
- [ ] **ERDA large files into S3** (after the apply above). 258 records were imported
      metadata only because their files are listed over 100 MiB; the record/file list is
      `migration/erda/excluded.json` → `deferred` (329 files). Their listed sizes are
      unreliable: records 1601–1706 (stereo field images) list sizes 1024× too large, so
      the real total is ≈122 GB, not the listed ~76 TB, and 13 TIFFs there are really
      2–3.3 GB — over `legacy.max_file_bytes` (2 GiB) and read whole into memory by
      `sync-legacy`, so raise that limit on a host with the RAM, or leave those 13 on the
      legacy site. To transfer: re-run `legacy-inventory erda --max-file-mb 0
      --max-total-gb 150` (downloads only what is not cached) and `sync-legacy --apply`
      (adds a revision with the files to each record). The 151 `legacy_missing` records
      (149 `10.58052/…` "ArArCALC ERDA Uploader" argon uploads, plus 806 and 1842) have
      no files anywhere we know of; they stay metadata only unless the originals turn up.

## B — Credentials and access (names only)

- [ ] Production Postgres, OpenSearch, and S3 access for the FIESTA API host:
      `FIESTA_DATABASE_URL`, `FIESTA_OPENSEARCH_URL`, `FIESTA_INDEX_PREFIX` (must be
      set on the shared cluster), `FIESTA_S3_BUCKET` + `FIESTA_S3_ACCESS_KEY` /
      `FIESTA_S3_SECRET_KEY` (IAM user scoped to that bucket), `FIESTA_SECRET_KEY`,
      `FIESTA_SMTP_*`. Unblocks: E1, E2.
- [ ] **CORS on the live API** must allow the Vite dev origin (`http://localhost:5173`)
      so frontend contributors can log in from a local SPA (`FIESTA_CORS_ORIGINS`).
      Safe with bearer tokens and no cookies. Unblocks: B2.
- [ ] **EZID account** for DOI minting (username/password names TBD when C1 is built).
      Unblocks: C1 live path.
- [ ] **Sign-in origins on dev (2026-11-24)**: set
      `FIESTA_SIGN_IN_ORIGINS='["https://dev.earthref.org"]'` on the dev API host.
      Sign-in links and provider hand-offs only return to `api.site_url`
      (earthref.org), CORS origins and these, so without it every sign-in on dev
      answers 422. Production needs nothing (earthref.org is `api.site_url`).
- [ ] **Sign-in apps (2026-11-24)** for passwordless sign-in (C2). Until these
      exist only emailed links are offered, which needs working `FIESTA_SMTP_*` on
      dev and production (the API sends sign-in links itself, not the worker).
      Register one OAuth app per provider and set its pair on the API host:
      - Google (Cloud console, OAuth client "Web application"):
        `FIESTA_GOOGLE_CLIENT_ID` / `FIESTA_GOOGLE_CLIENT_SECRET`.
      - Microsoft (Entra ID app registration, account types "any organizational
        directory and personal Microsoft accounts", Web platform):
        `FIESTA_MICROSOFT_CLIENT_ID` / `FIESTA_MICROSOFT_CLIENT_SECRET`. In Token
        configuration add the optional ID-token claims `email`, `given_name`,
        `family_name` and `xms_edov`. Without `xms_edov`, work and school accounts
        cannot sign up directly (their email is not trusted); they sign in by
        email first and connect Microsoft.
      - GitHub (OAuth App, not a GitHub App): `FIESTA_GITHUB_CLIENT_ID` /
        `FIESTA_GITHUB_CLIENT_SECRET`. GitHub takes one callback URL: use the
        host root (`https://earthref.org/`); any path below it is accepted.
      - ORCID (public API client; replaces the old ORCID item):
        `FIESTA_ORCID_CLIENT_ID` / `FIESTA_ORCID_CLIENT_SECRET`
        (`FIESTA_ORCID_URL=https://sandbox.orcid.org` to test on a sandbox client).
      Redirect URI to register with each: `<base>/auth/oauth/<provider>/callback`,
      where `<base>` is `FIESTA_OAUTH_REDIRECT_BASE` if set (recommended: one fixed
      value per host, e.g. `https://earthref.org/MagIC/v2` and
      `https://dev.earthref.org/MagIC/v2`), otherwise the public `/v2` root of the
      node the person signs in from (one URI per node prefix). Unblocks: C2.
- [ ] **Decision (2026-11-24): existing accounts' profiles.** Legacy-synced accounts
      get first/last names from `er_users` (and an affiliation where one exists), but
      most have no affiliation or verified email, so they finish their profile on
      first publication. Confirm that is acceptable, or ask for a bulk email
      telling contributors before the cutover.
- [ ] (Optional, 2026-09-27) Grant the OpenSearch `fiesta` role
      `indices:data/read/scroll/clear`. The search map scrolls its points and the role
      may not clear a scroll (403). The API now ignores that, and each context expires
      after 1 minute, so the map works without it; the grant only frees contexts sooner.
      Since 2026-11-23 the map scrolls only past 10,000 docs and stops trying to clear
      after the first refusal.
- [ ] (Optional, 2026-11-23) If the API logs `index stats refused (indices:monitor/stats)`,
      grant the `fiesta` role `indices:monitor/stats` on the node indices. The map caches
      its points until the index changes, read from index stats; without them cached maps
      expire after 60 s instead, so a newly published contribution can take a minute to
      appear on the public map.

## C — Data

- [x] **Where do the existing contributions live** (files + metadata) and may Claude
      read them to size the import (E2)? — Answered 2026-09-14: legacy OpenSearch index
      `<slug>` + `er_users` on the MARFIK cluster and `<slug>-activated-contributions` /
      `<slug>-contributions` buckets; credentials in `.env.prod`, used via `make fiesta ENV_FILE=`.
- [ ] **Copy EarthRef logins into FIESTA** (2026-09-24): legacy accounts were imported
      without passwords, so every EarthRef login fails. Dry run, then apply:
      `make fiesta ENV_FILE=.env.prod ARGS="sync-legacy-users magic"` and again with
      `--apply`. Re-run until cutover to pick up legacy password changes (legacy wins).
- [ ] **MagIC publications with more than one latest contribution** (2026-11-13,
      judgement call for the MagIC team): 61 reference DOIs on dev have 2 (60) or 3 (1)
      separate version chains, each with a latest version, so the References grid counts
      them and the search shows them all. FIESTA copied legacy MagIC exactly (checked
      against the live legacy search: the same chains are all latest there). Since
      2026-11-13 the MagIC source's `heal_chains` mends the clear cases on every sync: 6
      stale latest flags (a version another follows) and about 15 duplicate chains (the
      same records uploaded again as a new contribution), about 20 DOIs; check its
      `fixup` note in the first run's summary (`--dry-run` shows it without sending).
      Example `10.1016/0031-9201(90)90268-3`: 7551→13156→19187 and 8011→8065→14174→19189
      (2007 and 2009, 40 sites each, India) become one chain; 9595→13855 (2013, 20 sites,
      Tamil Nadu) stays apart. **Left for you, about 41 DOIs** whose latest versions hold
      different records: separate datasets of one publication (leave) or a re-upload that
      also changed the data (say so, and it can be linked by ID in `heal_chains`). List:
      References grid sorted by MagIC, rows with a count above 1. Versions whose parent is
      missing from the legacy index (9595, 8065, 8011, 7551 here) were imported unlinked
      by design.

## 2026-12-30 — KArAr model update (N. Jarboe's 2026-12-30 Meteor model)

FIESTA's `configurations/karar/data_models/1.0.json` now follows earthref/KArAr
`1.0.js` at `e5e34f0`. Found against the live Meteor index (`karar` → `karar-11`,
`dynamic: strict`), read-only, 2026-12-30:

- [x] **Meteor: map the three new citation columns** — done 2026-12-31 (Claude, on the
  user's go-ahead): `decay_con_40k_tot_citation`, `_beta_citation` and `_elect_citation`
  added under `summary.specimens` and `summary._all` as text with a `raw` keyword.
- [x] **Meteor: `specimens.grain_size_large` as a Number** — done 2026-12-31: the index was
  rebuilt as `karar-12` (`karar-11`'s settings and strict mapping, with
  `grain_size_large` mapped `{n, range, vals}` like the other Numbers) and all 13,539
  documents copied, 4,261 with their list of strings turned into that shape (`n` is the
  number of distinct values, not of rows; a re-upload recomputes it). Every document was
  compared, then the `karar` alias moved from `karar-11` to `karar-12`.
- [ ] **Delete `karar-11`** once the live site has been used on `karar-12` for a while;
  until then it is the way back (`karar` alias → `karar-11`). Nothing writes to it.
- [ ] **Look at the live KArAr site after the alias move**: search, a specimen's grain
  size filter, and one upload. Checked against the index only, not in a browser.
- [ ] **Per-hour decay constants.** Existing contributions give `decay_con_39ar`
  (2.94e-7) and `decay_con_37ar` (8.2e-4) per hour; the model now says `1/a`
  (2.58e-3 and 7.2). Nick plans to re-upload the datasets with converted values; the
  FIESTA source sync then brings them over. Until then FIESTA shows per-hour values
  under a per-year unit.
- [x] **Dev backfill** — done 2026-12-30 after PR 331 deployed: `fiesta stamp-ids --apply`
  re-saved the 15 KArAr files holding `decay_con_40k_citation` as
  `decay_con_40k_tot_citation` and `fiesta drain-outbox` reindexed them (a choice: the
  single old citation is filed under the total decay constant; say if it belongs
  elsewhere).

## 2026-12-29 — KArAr `percent_40ar_radiogenic` / `percent_39ar_k` (renamed within 1.0)

- [x] **Bring the stored KArAr files over on dev** — done 2026-12-29: `fiesta stamp-ids
  --apply` re-saved all 29 contributions (27 with the renamed headers; 20 older files
  also gained `contribution_id` / `row_id`) and `fiesta drain-outbox` reindexed them.
  `dev.earthref.org/v2/karar/search/measurements` returns the new names only.
- [x] **Meteor KArAr: add the new columns to the live index mapping** — done 2026-12-29
  (Claude, on the user's go-ahead): `karar-11` (`dynamic: strict`) gained
  `percent_40ar_radiogenic` / `percent_39ar_k` under `summary.measurements` and
  `summary._all`, a copy of the old columns' mapping. earthref/KArAr PR 18 had been
  deployed without it.
- [x] **Meteor KArAr: rewrite the existing data** — done 2026-12-30: the two keys were
  renamed in 12,868 of the index's 13,539 documents (stored rows, the contribution's
  measurements table, `summary.measurements`, `summary._all`) and in one header line of
  35 files (20 in `karar-activated-contributions`, 15 in `karar-contributions`); a second
  dry run finds none left. Originals: `~/.cache/fiesta/karar-percent-rename/` on the dev
  machine (every document and file) and the buckets' object versions. The old names stay
  in the mapping, unused.
- [ ] **Look at the live KArAr site**: a search result's measurements show the two
  columns, and a download validates. The rewrite was checked against the index and
  buckets only, not in a browser.
- [ ] **Google sheet**: it must use these two names (Nick's email spelled one
  `precent_40ar_radiogenic`), or the next paste into `1.0.js` undoes the rename.

## 2026-12-29 — Legacy Meteor apps: server-side sessions

The MagIC, CDR, KArAr and KdD Meteor apps trusted the contributor and user IDs the
browser passed to their server methods. Since 2026-12-29 (MagIC PR 656, CDR PR 2,
KArAr PR 17, KDD PR 2, deployed to production the same day) logging in returns a
signed session and every method is checked against it (`server/methods/auth.js`,
`guards.js` in each repo). Claude verified the deployed apps refuse anonymous calls;
it could not log in as a real user.

- [ ] **Log in on the live site, by password and by ORCID**, then open Private
      Contributions and the account panel, on MagIC and on one other app. A failure
      here blocks every contributor: revert the merge commit on `main` to redeploy
      the previous version.
- [x] **Upload and validate one contribution on the live MagIC site.** Done
      2026-12-29 by Rupert (contribution 21031).
- [ ] **Activate one contribution on the live MagIC site**, and open a private
      contribution through its share link while logged out. These paths were only
      tested as refusals, never for real.
- [ ] **Check for earlier misuse.** Look in the `er_users` index for accounts whose
      email, handle or password changed unexpectedly, and compare contribution
      counts per node against the S3 buckets. Deleting through the old method
      removed search documents only, so the files are still in S3.
- [ ] **Confirm a restorable snapshot of `er_users`** and of each node index exists.
- [x] **Production admins on the Meteor apps.** Decided 2026-12-29: none. Admin
      actions wait for FIESTA; `settings.admins` stays unset, so on the live Meteor
      sites nobody can deactivate a contribution or edit another contributor's
      private one (a development server still can).
- [x] **Nick's FIESTA-API patches** (protect published contributions, bulk upload,
      safe contribution IDs). Decided 2026-12-30: not applied. FIESTA-API PR 25
      (deployed 2026-12-30) keeps the uploaded contribution row (reference,
      lab_names, author, description) on `PUT`/`PATCH /v1/MagIC/private`, sends an
      upload to a published contribution into a new private one, and refuses to
      delete a published contribution. No bulk endpoint: a client uploads one
      contribution at a time.
- [x] **Upload one file with a contribution row through `api.earthref.org`.** Done
      2026-12-30 by Rupert (contribution 21032): reference, lab names, author and
      description persisted and show in the private workspace on the MagIC site.
- [x] **Old API's public reads.** `GET /v1/MagIC/data?id=<id>` returned any
      contribution, private or published, without a login or private key. Fixed
      2026-12-30 (FIESTA-API PR 26, deployed): only a published contribution, or
      one whose private key matches, is returned. Checked live: private IDs and a
      wrong key return 204, a published ID 200. `/search` and `/download` already
      filtered on published.
- [ ] **Check for earlier reads of private data through that endpoint**, if the
      API's access logs (ECS/CloudWatch) go back far enough: requests to
      `/v1/MagIC/data?id=` for IDs that were private at the time.
- [ ] Left open in the old API: two simultaneous `POST /v1/MagIC/private` calls can
      get the same ID (upload one at a time), and a file that does not parse still
      returns 202.
- [ ] Known gaps left open: PmagPy plot images of a private contribution are still
      readable by contribution ID, and KArAr's `esGetMeasurementsForExperiment`
      reads by experiment name without a contribution check.

### 2026-12-31 — second round (Nick's re-check)

The public search methods passed the caller's query and index to OpenSearch and
skipped their published-only filter for some argument shapes: logged out, a crafted
`esPage` returned private contributions, private keys included (confirmed live on
MagIC before the fix). Fixed and deployed to all four apps 2026-12-31: search guard,
fixed zip file name, handles with contributions cannot be claimed (MagIC PR 657, CDR
PR 3, KArAr PR 19, KDD PR 3); an activated contribution's data, reference and
description are refused server-side (MagIC PR 658, CDR PR 4, KArAr PR 20, KDD PR 4).
Claude verified live that the crafted searches are refused and public search works;
it could not test anything that needs a login.

- [ ] **Upload, validate and activate one contribution on the live MagIC site**, and
      edit the name and lab names of a published one. PRs 658/4/20/4 put a
      published-contribution check on the upload, summary, reference, description
      and activate methods; a private contribution must still pass all of them.
      Revert the merge commit on `main` if a contributor is blocked.
- [ ] **Decide: rotate private keys.** Every private contribution's `_private_key`
      was readable through the search methods until 2026-12-31, and a key opens the
      contribution on the site, through `api.earthref.org` (`/v1/MagIC/data?key=`)
      and, after the next sync, in FIESTA. Rotating means new share links for
      contributors who have sent theirs to reviewers.
- [ ] **Check the Meteor server logs for crafted searches** (`esPage`/`esScroll`
      log their arguments): `queries` that is not a list, or a `terms` clause on
      `_private_key` holding an object.
- [ ] **Confirm who holds the `magic` account** (`er_users` id 6382). 5,957 MagIC
      contributions are attributed to `@magic`; whoever logs in as it owns them.
- [ ] **Decide: FIESTA follow-ups from the same audit** (nothing exposes private
      data): `/v1` search passes raw `query_string` (hidden fields of published
      documents can be probed, costly regex allowed, raw OpenSearch errors
      returned); `/v2` free text and `range=` can probe `_private_key` of published
      documents; the legacy sync reassigns a contribution when its legacy handle
      resolves to a different account; handles are unique case-sensitively but
      matched case-insensitively at login (a second `RMinnett` breaks handle logins
      for `rminnett`).

## 2026-12-04 — CDR cruise on sections and measurements

- [ ] **Rebuild the CDR search index on dev** once the "CDR cruise on sections and
      measurements" PR has deployed (`make fiesta ENV_FILE=.env.prod NODE=cdr
      ARGS="rebuild --yes"`). Sections and measurements now inherit their core's
      cruise into `summary._all.cruise` (`search.inherit` in `configurations/cdr.yaml`).
      Until the rebuild, the Cruise tile and the Data grid's Cruise column are empty
      on sections and measurements indexed before the deploy.

## 2026-11-29 — Old earthref.org Oracle account password expired

Every Perl page on `https://earthref.org/` (the home page, `/ERDA/…`, `/GERMRD/…`)
answers HTTP 200 with `Can't connect to database: ORA-28001: the password has
expired`. The database is up, but the account the CGI app connects as has passed its
profile's `PASSWORD_LIFE_TIME`.

- [ ] **Reset the CGI app's Oracle password** (needs DBA access on the old Oracle
      host; the account name and password live in the Perl app's DBI config, not in any
      FIESTA repo). As a DBA: `ALTER USER <app_user> IDENTIFIED BY "<current
      password>";` keeps the app's config unchanged (if the profile refuses the reuse,
      set a new password and update the config). So it does not expire again, give the
      account a profile with no expiry: `CREATE PROFILE cgi_app LIMIT
      PASSWORD_LIFE_TIME UNLIMITED;` then `ALTER USER <app_user> PROFILE cgi_app;`.
      Check with `SELECT username, account_status, expiry_date FROM dba_users WHERE
      username = '<APP_USER>';` (want `OPEN`, no expiry date), then load
      `https://earthref.org/ERDA/1/`.
- [ ] **Until it is fixed, don't run the crawlers with a refresh.** The scheduled
      ERDA and RD syncs are harmless: ERDA's `legacy.sync` is disabled, and a normal run
      finds no new ids on the error page. RD reads its cached pages. But
      `configurations/sources/erda.py --refresh-all` would mark every cached record as
      not live (records are left alone, but their first-seen times are reset).
      `configurations/sources/rd.py --refresh` would overwrite the cached GERMRD pages
      with the error page. "ERDA large files into S3" (section A) downloads from the old
      site and waits for this fix too.

## 2026-11-20 — MagIC 3.0 pole reliability columns (MagIC issue #634)

- [ ] **Add the new columns to the live Meteor `magic` index mapping, then deploy
      MagIC.** The index is `dynamic: "strict"`, so once Meteor runs the new
      model (MagIC PR #638), a contribution that uses a new column fails to
      index until the mapping has it. From a checkout of that PR's branch:
      `npm run -s data-model:mapping -- --base origin/master > mapping.json`,
      then `curl -X PUT "$OPENSEARCH/magic/_mapping" -H 'Content-Type: application/json' --data-binary @mapping.json`
      (if `magic` is an alias, aim at the concrete index behind it). It adds 11 fields under
      `summary.{locations,sites,specimens,_all}`: the four #634 columns plus the seven
      added on `main` in September–October, which are re-sent unchanged if they are
      already mapped. No reindex is needed. FIESTA needs nothing: its mapping is
      dynamic and its model was updated in the same change.
- [x] **Data model sheet: set Type = String** for the three `*_criteria` columns.
      Done 2026-11-20. Still open there: the examples `101101` (`pole_vv_q_criteria`,
      7 criteria) and `011001` (`pole_bc_q_criteria`, 5 criteria) have the wrong
      length; 3.0.js keeps `0101101` and `11001`, so `data-model:build --check`
      reports those two until the sheet matches.

## 2026-11-17 — Core row ids (row numbers and /<Node>/<id>.<row_id> links)

- [ ] **Rebuild search on dev for the nodes whose data model has no `row_id` column.**
      Once the "Core row ids" PR has deployed, run `fiesta rebuild` for `geomagia` and
      `rd` (`make fiesta ENV_FILE=.env.prod NODE=geomagia ARGS="rebuild --yes"`, then
      `rd`; a rebuild other items owe covers it too). Until then their search page's
      Data view has no row numbers; the contribution modal's tabs and the
      `/<Node>/<id>.<row_id>` links work without it. Nodes whose files already carry a
      `row_id` (MagIC 3.0, CDR, KArAr, KdD, ERDA, SC, OSU-MGR) need nothing. Production
      needs the same at cutover. Claude needs nothing after this.

## 2026-11-16 — CDR XRF columns and depth plots

- [ ] **OSU-MGR pipeline: magnetic susceptibility mapping.** If OSU-MGR MST data is
      added to CDR, check `osu-mgr-pipeline/cdr_preview/parsers.py` first: it maps both
      Geotek `MS1` (loop) and `MS2` (point sensor) to `mag_susc_chi_mass`, so one
      overwrites the other. Geotek MS is usually volume susceptibility, not mass χ.
      Decide with the curators which sensor goes where, and whether CDR needs a
      volume-susceptibility column. Claude adds the column once decided. Unblocks:
      correct susceptibility for OSU-MGR MST in CDR.

## 2026-11-16 — Upload size limit

- [ ] **Keep the upload limit in step on fiesta-ct.** `FIESTA_MAX_UPLOAD_BYTES` (512 MiB,
      added in PR #224) caps uploads and `POST /upgrade` in the API; the SPA image's nginx
      allows the same (`client_max_body_size 512m`). Check that the deploy proxy in front
      of dev.earthref.org (and the static server `deploy-fiesta.sh` configures) also
      allows 512 MiB request bodies, and change all three together from now on.
      Check: an upload between the proxy's old limit and 512 MiB gets the API's answer,
      not a 413 from nginx.

## 2026-11-16 — References, Users and Admin at the FIESTA portal (root)

References, Users and Admin (super admin settings and every node's settings page) are
FIESTA pages at the root of the origin, FIESTA-branded: the portal bar and the user
menu link `dev.earthref.org/references`, `/users`, `/admin`, `/admin/nodes/<slug>` from
every node. Locally (`make up`) that already works. On dev the root redirects to
`/MagIC/` and `/references` is a 404, so **those links 404 on dev until this is done**
(the old `/MagIC/admin` etc. still load if typed).

- [ ] **fiesta-ct: serve a FIESTA portal build at `/`.** In `deploy-fiesta.sh`, add one
      more `vite build` with the default base (`/`), its `fiesta-env.js` listing every
      served node (`window.__FIESTA__={"node":"magic","apiUrl":"","nodes":"magic,kdd,cdr,karar,erda,osu-mgr,sc,geomagia,rd"}`),
      and in nginx route `location = /`, `/references`, `/users`, `/admin` and
      `/admin/` (prefix) to its `index.html` (with `ssi on` like the node locations) —
      **case-insensitively** since PR "clean URLs" (2026-11-17): the SPA now links
      `/References`, `/Users`, `/Admin/Nodes`, `/Admin/Accounts`, so use
      `location ~* ^/(references|users|admin)(/|$)` — plus
      its `/assets/`, `/fiesta-env.js` and `/version.json` (`no-store`); drop the `/` →
      `/MagIC/` redirect. `/v2/` already proxies to the API at the root. Check:
      `https://dev.earthref.org/admin` shows the FIESTA header and the node list.

## 2026-11-15 — Crawlers: page heads, sitemaps, robots.txt, llms.txt

Contribution pages now carry their title, description, canonical link and schema.org
JSON-LD in server-rendered HTML (nginx SSI from `/v2/seo/head` and `/body`), and the API
serves robots.txt, per-node sitemaps and llms.txt. The frontend image's nginx does all
of it; the static server on fiesta-ct is configured by `deploy-fiesta.sh`, outside this
repo. See docs/deployment.md, "Crawlers".

- [ ] **fiesta-ct static server**: add `ssi on` to each node's SPA location, the
      `<base>v2/seo/` location (with `Accept-Encoding ""` and the short timeouts), the
      `X-Forwarded-Prefix` header on the `<base>v2/` proxies, and the `/robots.txt`,
      `/llms.txt`, `/<Key>/sitemap.xml|llms.txt` locations, as in the deployment.md
      snippet. Check: `curl -s https://dev.earthref.org/MagIC/<id> | grep ld+json`
      prints the script tag (dev pages also say `noindex`, as they should).
- [ ] **At the earthref.org cutover**: route `earthref.org/robots.txt` and
      `/llms.txt` to the API (or merge the legacy robots.txt into it), then submit
      `https://earthref.org/<Key>/sitemap.xml` for each node in Google Search Console
      and Bing Webmaster Tools, and check one contribution page in Google's Rich
      Results Test (Dataset). Until then production runs Meteor and none of this is live.
- [ ] **Decide on AI crawlers**: robots.txt welcomes every crawler (GPTBot, ClaudeBot,
      PerplexityBot, Google-Extended, CCBot …). Say if any should be refused; it is
      one line per agent in `fiesta.apps.routers.seo.robots`.

## 2026-11-15 — ERDA source sync

`configurations/sources/erda.py` mirrors the legacy ERDA archive (earthref.org/ERDA)
into FIESTA ERDA, continuing from the September bulk import (configurations/erda/README.md
"Ongoing sync"). Since that import the legacy site gained records 2784–2789 and an edit
to 2783.

- [ ] **Serve ERDA on dev.** `https://dev.earthref.org/v2/erda/...` answers "unknown
      repository 'erda'": add `erda` to `FIESTA_NODE` on fiesta-ct (as for GEOMAGIA and
      RD), restart the API, and check `https://dev.earthref.org/v2/erda/search/contribution`
      answers 200. The schema, bucket prefix and index `fiesta-erda` already exist (2026-09-29);
      a `fiesta rebuild` for `erda` is still owed by the age-interval item above.
- [ ] **ERDA owner email moves.** 64 records (2518–2783, MagNetZ seminars) belong to a
      contributor whose er_users email changed from an fsu.edu to a tufts.edu address
      since the import; the first sync moves them to the account with the new email, as
      MagIC's 30 moves were on 2026-11-09. Approve, or pin the old account with
      `owner_names` in the owner map.
- [ ] **ERDA sync on the ops worker.** `/etc/fiesta/source-erda.env` (FIESTA_SOURCE_API,
      FIESTA_SOURCE_EMAIL/PASSWORD of `source-sync@earthref.org`, plus the
      FIESTA_OPENSEARCH_* read credentials for `er_users`), `/etc/fiesta/source-erda-owners.json`
      (the gitignored `migration/erda/owner_map.json`: steward `default_owner`), and the
      state directory `/var/lib/fiesta-ops/sources/erda` seeded with the bulk import's
      snapshot (`pages/`, `files/` and their `index.json`, 6.7 GB; without it the first
      run re-crawls ~4,900 pages and re-downloads ~7 GB, and every record's `created_at`
      becomes that day). Then enable `legacy.sync` (daily at 09:50 UTC) on the admin
      page's Data source tab.

## 2026-11-15 — RD node (GERM Reservoir Database)

`configurations/rd.yaml` hosts the legacy GERM Reservoir Database
(earthref.org/GERMRD): one contribution per reservoir, keeping the legacy reservoir
ID, mirrored by `configurations/sources/rd.py` from the legacy pages.
`publish.web: false`: dev serves its API, and its SPA only to local stacks. See
configurations/rd/README.md.

- [ ] **Serve RD on dev.** Add `rd` to `FIESTA_NODE` on fiesta-ct (it narrows dev's
      API, as for GEOMAGIA above), run `fiesta init` for it, restart the API, and
      check `https://dev.earthref.org/v2/rd/search/contribution` answers 200.
- [ ] **Steward account**: whose EarthRef account owns the RD contributions
      (`/etc/fiesta/source-rd-owners.json`, `default_owner`) and is RD node admin.
      Until decided, the first sync uses `source-sync@earthref.org`, as GEOMAGIA's did.
- [ ] **First sync on dev** once dev serves the node: Run now on the admin page's
      Data source tab (the first run fetches about 1,500 legacy pages into
      `/var/lib/fiesta-ops/sources/rd`, ~15 min), or Claude runs it from the laptop.
      The legacy database is frozen, so `legacy.sync` can stay off afterwards.
- [ ] **Decide whether `earthref.org/GERMRD/<id>/` redirects to the FIESTA
      contribution with the same ID.** RD is public in the web app since
      2026-12-08 (`publish.web: true` in `configurations/rd.yaml`, served on
      dev.earthref.org).
- [ ] **Rebuild the RD search index on dev** once the "RD reservoir cross-section"
      PR has deployed (`make fiesta ENV_FILE=.env.prod NODE=rd ARGS="rebuild --yes"`).
      The Reservoir, Isotope and Ratio filters read columns derived at indexing
      (`reservoir_path`, `isotope`, `ratio`); until the rebuild they count nothing.
- [ ] **Anthony: check the reservoir placements** in `configurations/rd/reservoirs.json`
      (the legacy hierarchy, plus 151 later reservoirs placed by name; see
      configurations/plugins/earth-section/README.md) and which node each drawn region
      stands for (`plugins.earth-section.regions` in `configurations/rd.yaml`).
- [ ] **Name the `¿` values.** The legacy database lost two isotope names to `¿`
      (`¿` and `¿-Pb`, Pb isotope parameters such as µ or κ); someone who knows the
      source tables says which, and the sync maps them (configurations/rd/README.md).

## 2026-11-13 — Age intervals (`summary._interval.age`)

- [ ] **Rebuild the MagIC, KArAr, ERDA and SC search indexes on dev** once the "age
  intervals" PR has deployed (`make fiesta ENV_FILE=.env.prod NODE=magic ARGS="rebuild --yes"`,
  then `karar`, `erda`, `sc`). Search docs now carry each row's age interval in years BP
  (`summary._interval.age`); the Age filter, Age tile, age sort and MagIC's Age map color
  read it. Until the rebuild, records indexed before the deploy show "No Age", sort
  without an age, and the Age filters match nothing on them. The API adds the index
  template on its own, so contributions indexed after the deploy are fine. Production
  needs the same rebuild at cutover. Claude needs nothing after this.

## 2026-11-16 — Age filter fixes (negative ages, uncertainty roll-up)

- [ ] **Rebuild the MagIC, KArAr, ERDA and SC search indexes on dev** once the "age
  filter fixes" PR has deployed (`make fiesta ENV_FILE=.env.prod NODE=magic ARGS="rebuild --yes"`,
  then `karar`, `erda`, `sc`; one rebuild also covers the 2026-11-13 item above if it is
  still open). The shape of `summary._interval.age` is unchanged, but its values are
  not: a lone `age_low`/`age_high` in years AD now points the right way, a young age's
  2σ window stops at the present instead of running to negative ages, and KArAr leaves
  measurement step ages out of its specimens', samples' and contributions' ages. Until
  the rebuild, docs indexed before the deploy keep the old intervals (the Age filter
  can match a KArAr contribution by a stray step age, and histograms reach below zero).
  Production needs the same rebuild at cutover. Claude needs nothing after this.
  Status 2026-12-15: MagIC is done (the 2026-11-19 rebuild); KArAr is still open. Its dev
  docs (indexed 2026-10-21) have no `summary._interval` at all, so on dev KArAr's Age
  filter shows "No values for this search" and any Age range matches nothing.

## 2026-11-18 — Pole A95 filter on the locations' column

- [x] **Rebuild the MagIC search index on dev** (done 2026-11-19 from the laptop, on
  PR #274's code: 7,698 contributions, 8,489,023 docs, about 8 hours, no bulk call
  retried; the alias `fiesta-magic` is on `fiesta-magic-build-0547657ae1ca48169e8ae9baa9e10a31`,
  and all 1,436 pole docs with an A95 carry `summary._num.pole_alpha95`) once the "Poles view: the Locations
  level's filters" PR has deployed (`make fiesta ENV_FILE=.env.prod NODE=magic ARGS="rebuild --yes"`;
  one rebuild also covers the open MagIC items above). Pole docs now carry their
  location's filter fields (`summary._num`, `_all`, `_has`, positions), which those
  indexed before the deploy do not have. Until the rebuild the Poles view's filters
  match and count no such pole, and since an unfiltered Poles view of more than 1,000
  poles opens on Pole A95 ≤ 10°, the view opens empty (clearing the filter shows the
  poles). Two rebuilds from the laptop on 2026-11-19 (PR #268's code) failed on a 10 s
  OpenSearch bulk timeout about ten minutes in, leaving the live index as it was; the
  same PR raises the bulk timeout to 120 s. Production needs the same rebuild at cutover.
- [ ] **Decide what to do with the two unaliased MagIC indices on the dev cluster**:
  `fiesta-magic-build-338271b603be4f59993151820cacdb0a` (created 2026-10-01, 9.2 GB) and
  `fiesta-magic-build-223703d4316e421e8a3d0bcd8cc865d4` (11.8 GB, the live index until
  the 2026-11-19 rebuild). A rebuild moves the alias and keeps the index it replaced, so
  each one leaves about 11 GB behind; both have the live index's doc count, and deleting
  them frees the space (the second is the only way back to the pre-rebuild index).

## 2026-11-13 — dev host unresponsive

- [ ] **Check fiesta-ct (dev.earthref.org).** From about 20:51 UTC every API request
      timed out (MagIC included), and deploy run 43505392525 (main bd2ee6f) hung in
      "Pull, test, build, swap" for 27 minutes, then failed with no log, as when the
      runner loses contact. The previous deploy (ea5d284, 20:43) was healthy. Look at
      the host's memory/load and the API, runner and Postgres/OpenSearch services; once
      the runner is back, the queued deploy (or a re-run of the latest main) brings dev
      up to date, including GEOMAGIA data model 1.0 (PR #191).

## 2026-11-13 — GEOMAGIA node

`configurations/geomagia.yaml` hosts GEOMAGIA50's archeomagnetic and volcanic
records (one contribution per reference, its records as sites), mirrored by
`configurations/sources/geomagia.py` from its MySQL catalogue, or from the public
2019 CSV export until there is access to the catalogue. `publish.web: false`: dev
serves its API, and its SPA only to local stacks. See configurations/geomagia/README.md.

- [x] **Ask Max for a full GEOMAGIA `mysqldump` with data.** Received 2026-11-13
      (72 tables, 12,529 records in 858 references); the MySQL reader was built and
      checked against it. It holds personal data (`uploader` emails, `access_log`):
      it stays in `~/.cache/fiesta/sources/geomagia/` on the dev machine, never in git.
- [ ] **A SELECT-only account on the GEOMAGIA MySQL catalogue** and a network path
      from the ops host (`MARFIK3`). It needs SELECT on `archeodij`, `refs`, `uploader`,
      `aa_locations`, `comp_reference`, `archeodij_edit_history` and the lookup tables
      (`error_type`, `dating_methods`, `pi_methods`, `alteration_monit_corr`,
      `md_checks`, `anisotropy_correction`, `measurement_use_status`, `cooling_rate`,
      `dm_methods`, `dm_analysis`, `specimen_types`, `materials`,
      `14c_calibration_software`, `14c_calibration_dataset`), or on the whole schema.
      Its settings go in `/etc/fiesta/source-geomagia.env` (root:fiesta, 0640) as
      `GEOMAGIA_MYSQL_HOST`, `GEOMAGIA_MYSQL_PORT`, `GEOMAGIA_MYSQL_USER`,
      `GEOMAGIA_MYSQL_PASSWORD`, `GEOMAGIA_MYSQL_DATABASE` (names only here); with
      `GEOMAGIA_MYSQL_HOST` set, the scheduled run reads the database.
- [ ] **Serve GEOMAGIA on dev.** `https://dev.earthref.org/v2/geomagia/...` answers
      404 "unknown repository 'geomagia'" although main's `configurations/fiesta.yaml`
      lists it and deploys succeed: dev's API serves only magic, karar, kdd and cdr
      (osu-mgr, sc and erda are 404 too), so `FIESTA_NODE` on fiesta-ct narrows it. Add
      `geomagia` there (and run `fiesta init` for it if the deploy script only inits
      the listed nodes), restart the API, and check
      `https://dev.earthref.org/v2/geomagia/search/contribution` answers 200.
- [ ] **Steward account**: Max's EarthRef account as the owner of every GEOMAGIA
      contribution (`/etc/fiesta/source-geomagia-owners.json`, `default_owner`) and as
      GEOMAGIA node admin. Until it exists, the first dev sync uses
      `source-sync@earthref.org` as the owner (decided 2026-11-13); a later sync with
      Max's `default_owner` moves them.
- [ ] **First sync on dev**, from the database (858 contributions) once dev serves the
      node: Run now on the admin page's Data source tab once the SELECT-only account
      exists, or, before that, Claude can run it from the laptop against Max's dump
      (rehearsed on a local stack 2026-11-13: 858 applied, 0 errors, 8.5 min; a second
      run found all 858 unchanged). Then check dev indexed them. Without the
      database, from the CSV: put `geomagia.csv`
      (`https://geomagia.gfz.de/docs/geomagia50_v3_24072017_download.csv`) and
      `studies.html` (a saved `studies.php`) in the ops state dir
      `/var/lib/fiesta-ops/sources/geomagia/` (667 contributions). Once dev has synced
      from the database, never run the CSV again: its 2019 records would replace newer
      ones.
- [ ] **Ask Max about codes with no lookup entry** in the database: 311 records whose
      `specimen_types` and 249 whose `materials` show as `Unknown` (GEOMAGIA code -1 in
      `SPECIMEN_TYPE_ID` / `MATERIAL_ID`), all uploaded 2019–2020 (neither lookup table
      has a -1 row; is it "No measurement"?), and the one negative `k` (-47.4,
      reference 774). They show as validation errors. The 2019 CSV's `Unknown`
      `demag_method`s (codes 101/103) are fixed in the database.
- [ ] **Decide when GEOMAGIA goes public** (`publish.web: true` in geomagia.yaml),
      with the GEOMAGIA team.
- [ ] **Rebuild GEOMAGIA's search index once the `geomag-series` plugin is on dev**
      (2026-11-14): its derived refinements (Data Type, Paleointensity Method Family,
      Multi-Domain Checks, Cooling Rate Correction, Age Error, Directional Specimens or
      Samples) are indexed with each site, so until `fiesta rebuild --yes` runs for
      `geomagia` on dev (and on any stack serving it) those sidebar filters show no
      values; the Plots tab, site-name and radius searches work without it. Done when
      `https://dev.earthref.org/v2/geomagia/search/sites?size=1&facet=data_type` lists
      Intensity and Direction.
- [ ] **Put the field models in dev's storage** for the Sites level's Field Models tab
      (2026-11-14, `field-models` plugin; until then the tab says no models are
      installed). On fiesta-ct, once dev serves GEOMAGIA: `sudo apt install
      libarchive-tools` (bsdtar, for the two RAR archives), then with the API's
      environment (its S3 settings) loaded:
      `cd /srv/fiesta/current/fiesta/backend && FIESTA_CONFIG_FILE=../../configurations/fiesta.yaml uv run python ../../configurations/plugins/field-models/fetch_models.py --node geomagia --upload --cache /var/tmp/field-models-cache`.
      It downloads ~310 MB from GFZ, EarthRef ERDA and the Potsdam Kalmag service (one
      request per model and statistic), checks every pinned sha256, and writes ~360 MB
      under `geomagia/field-models/` (22 models, `catalog.json` last); exit status 0
      and "wrote ... catalog.json (22 models)". Done when
      `https://dev.earthref.org/v2/geomagia/plugins/field-models/catalog` lists 22
      models. Production later: the same command with production's settings. Five
      catalogue models have no public source (ARCH-UK.1, ARCH3K.1e, SED3K.1e,
      CALS3K.3e, BIGMUDI4k.1); ask the GEOMAGIA team whether their authors would
      publish them (configurations/plugins/field-models/README.md).

## 2026-11-13 — OpenAlex reference metadata

Each reference DOI is now also looked up in OpenAlex (more author ORCIDs, the
larger citation count, abstract / citations per year / open access on the
contribution panel), and refreshed weekly instead of monthly. Migration 0007
made every cached DOI due, so the next reference drain fetches all ~2,500 again.

- [ ] **Drain the references on dev once** (until the worker below runs as a
      service): `fiesta enrich-references` against dev's database from a machine
      with its credentials. About 2,500 DOIs, two requests each; a few minutes.
- [ ] **Optional: an OpenAlex API key** (free, openalex.org/settings/api) as
      `FIESTA_OPENALEX_API_KEY` in the API and worker environment. Without one the
      lookups use OpenAlex's anonymous allowance, which covered these requests on
      2026-11-13; check openalex.org's current terms for regular use.
- [ ] **Allow outbound HTTPS to `api.openalex.org`** from the worker host (beside
      Crossref and DataCite, below).

## 2026-11-11 — Repository layout: `configurations/` + `fiesta/`

The repo now has `configurations/` (was `config/` and `sources/`), `fiesta/`
(was `backend/`, `frontend/`, `scripts/` and the compose files) and `docs/` (now
also holding ROADMAP, development, deployment, CONTRIBUTING, release notes).
Every path outside the repo has to follow; the layout PR waits for the first item.

- [ ] **Update `/srv/fiesta/bin/deploy-fiesta.sh` on fiesta-ct before the layout PR
      merges** (it is not in the repo, so CI cannot fix it). In each release dir:
      `uv sync` / ruff / pytest run in `fiesta/backend` (ruff over
      `. ../../configurations/sources ../../configurations/plugins`), `npm ci` and the
      per-node vite builds in `fiesta/frontend`, and `FIESTA_CONFIG_FILE` is
      `<release>/configurations/fiesta.yaml`. Sync scripts are found at
      `configurations/sources/` beside it (unset `FIESTA_SOURCES_DIR` if it points at
      `<release>/sources`). Then the API/worker units: `WorkingDirectory` and
      `ExecStart` under `/srv/fiesta/current/fiesta/backend`, and any relative
      `FIESTA_CONFIG_FILE=../config/fiesta.yaml` becomes `../../configurations/fiesta.yaml`.
      Unblocks: merging the layout PR (otherwise every dev deploy fails until it is done).
- [ ] **MARFIK3 ops checkout** (`/srv/fiesta-ops/FIESTA`): after pulling the layout
      change, `cd fiesta/backend && uv sync --frozen`, and point `fiesta-ops-worker`'s
      `WorkingDirectory`/`ExecStart` at `/srv/fiesta-ops/FIESTA/fiesta/backend` with
      `FIESTA_CONFIG_FILE=../../configurations/fiesta.yaml` (the unit below is updated).
      Same for the fiesta-ct watchdog unit.
- [ ] **`FIESTA_GITHUB_CONFIG_PATH`**: if the dev API's env sets it to `config`, change
      it to `configurations` (the new default) or delete it, otherwise admin-UI node
      publication opens PRs against the old path.
- [ ] **Your clone**: after pulling, delete the old `backend/.venv` and
      `frontend/node_modules`, and repoint the shell's `VIRTUAL_ENV` (it names
      `FIESTA/backend/.venv`). Also update `.claude/settings.json` allowlist entries
      written as `cd backend && …` / `cd frontend && …`.

## 2026-11-10 — Numeric range filters (`summary._num`)

- [ ] **Rebuild every node's search index on dev** once the "numeric range filters" PR
  has deployed (`make fiesta ENV_FILE=.env.prod NODE=magic ARGS="rebuild --yes"`, then
  each other node: `kdd`, `cdr`, `karar`, `erda`, `osu-mgr`, `sc`). Search docs now
  carry `summary._num.<column>`, each data-model number column as numbers (MagIC ages
  in years BP), mapped as `double` by a new index template. Only a rebuild gives an
  existing index the template and re-summarizes old contributions. Until then, the new
  range filters (MagIC: Age, Paleointensity, VADM, Declination, Inclination, …) and the
  "Numeric" column picker find no values on records indexed before the deploy, and
  their histograms are empty. Publication Year works without the rebuild. Production
  needs the same rebuild at cutover. Claude needs nothing after this.
  The same one rebuild (after the "with / without data filter" PR has deployed too)
  also gives the docs `summary._has.<table>` (each table's columns with data, a
  `keyword` template): until then MagIC's "With / Without Data" filter lists no
  columns with records, and ticking one empties the results.

## 2026-11-10 — Poles, Rock Magnetism and PmagPy plots computed by PmagPy

- [ ] **Rebuild MagIC's search index on dev** once the "plugins on PmagPy" PR has
  deployed (`make fiesta ENV_FILE=.env.prod NODE=magic ARGS="rebuild --yes"`; one
  rebuild also covers the Martian item below). The rebuild recreates the index, which
  is the only way it gets the new `_geometry` mapping (stored, never indexed). Pole
  docs then carry their α95 / dp-dm rings, and `rock_mag` docs carry the projected
  V1/V3 axes and the axes derived from `aniso_s` tensors. Until the rebuild, the poles
  map draws points with no outlines, and the Rock Magnetism stereonet shows its empty
  message. Production needs the same rebuild at cutover.
- [ ] **Decide: anisotropy axes from eigenparameters when `aniso_tilt_correction` is
  blank.** FIESTA keeps them (treats blank as geographic). PmagPy's `aniso_magic`
  treats blank as specimen coordinates (−1), which would drop the axes of every
  legacy row that leaves the column blank. Tensor-derived axes already follow PmagPy.

## 2026-11-13 — VGPs on the Poles view

- [ ] **Rebuild MagIC's search index on dev** once the "VGPs on the Poles view" PR has
  deployed (`make fiesta ENV_FILE=.env.prod NODE=magic ARGS="rebuild --yes"`; the same
  rebuild covers the 2026-11-10 PmagPy item above if that one is still open). Pole docs
  then carry their sites' VGPs in `summary.poles._geometry.vgps`. The index mapping is
  unchanged. Until the rebuild, the Poles map and the pole thumbnails show no VGPs and
  the VGPs toggle stays hidden. Production needs the same rebuild at cutover. Claude
  needs nothing after this.

## 2026-11-10 — Inherited geography and Plot tile thumbnails

- [ ] **Rebuild each node's search index on dev** once the "inherit geography" and
  "plot tile" PRs have deployed (`make fiesta ENV_FILE=.env.prod NODE=magic
  ARGS="rebuild --yes"`, then each other node; the MagIC rebuilds above cover both if
  run after the deploys). Site, sample and specimen docs then carry the geology and
  geography of the location above them (Geography tile and its filters), and MagIC's
  `pmag_plots` docs carry the contribution-level thumbnails the Plot tile draws. Until
  the rebuild, samples and specimens show "No Geographic Data". The Contributions
  grid's Plot tiles still draw, but each one is computed from its file on first view
  (up to a few seconds) instead of read from the index. Production needs the same
  rebuild at cutover.

## 2026-11-10 — Martian records back on Earth

- [ ] **Rebuild the magic and karar search indexes on dev** once the "remove the Mars
  map" PR has deployed (`make fiesta ENV_FILE=.env.prod NODE=magic ARGS="rebuild --yes"`,
  then `NODE=karar`). `search.bodies` no longer maps `Martian` to Mars, since those
  samples are meteorites positioned where they were found. Until the rebuild, any
  Martian location already indexed keeps its `_body_point` on Mars. The SPA has no
  Mars map any more, so those rows are missing from the search map and from area
  filters.

## 2026-09-11 — MARFIK legacy app deploys

- [ ] **Fix the deploy checkout permissions on MARFIK and re-run the four Deploy
      workflows.** Every `main` push on 2026-09-11 failed inside
      `/home/earthref/bin/deploy-app.sh` at "fetching origin/main": MagIC with
      `insufficient permission for adding an object to repository database
      .git/objects`, CDR/KArAr/KdD with `unable to append to
      '.git/logs/refs/remotes/origin/main': Permission denied`. The runs from
      2026-09-10 22:18 UTC succeeded, so something since then wrote to those
      long-lived checkouts as a different user (a manual `git fetch`/`pull` as
      root or earthref, most likely). On the host: `chown -R` each app checkout
      back to the runner's user, then re-run the failed `Deploy` runs from the
      Actions tab (MagIC 34620748778, CDR 34621097555, KArAr 34621148511, KDD
      34621202148) or push an empty commit. Unblocks: the `assetUrl` fix (MagIC
      #598 and the matching commits on the other three repos) that makes the
      About/news/technology images, FIESTA header logo and ORCID icon render
      under the `/MagIC` (etc.) path prefix. After: Claude checks the four
      sites' About pages and closes this item.

## 2026-09-12 — Phase A one-API deploy script

- [ ] **Update the production deploy script for the one FIESTA API.**
      `/srv/fiesta/bin/deploy-fiesta.sh` on the `fiesta-ct` runner (not in this
      repo) still starts a per-node uvicorn process and proxies `/api`. Phase A
      is now one process: change it to run a single
      `uvicorn fiesta.apps.api:create_app` with
      `FIESTA_CONFIG_FILE=config/fiesta.yaml` (optionally `FIESTA_NODE` to narrow
      the set), proxy `<base>v1/` to that process instead of `/api`, and build
      each node's SPA with `VITE_NODE=<slug>` (or serve `fiesta-env.js` per node)
      so each frontend resolves its node and API origin. See deployment.md,
      "The production deploy script". Unblocks: E1 rollout on the current host.

## 2026-09-24 — Admin settings (super admins, node admins, node editing)

- [ ] **GitHub token for node publications.** Create a fine-grained token with
      Contents + Pull requests write on `earthref/FIESTA`, and set
      `FIESTA_GITHUB_TOKEN` and `FIESTA_CONFIG_PUBLISH=github` in the production
      API **and** worker env (the worker opens the PR). Optionally turn on "Allow
      auto-merge" in the repository settings and set `FIESTA_GITHUB_AUTO_MERGE=true`.
      Until this is done, publications still go live, but their revisions show
      "not written to git" and `configurations/` falls behind the live nodes. After: Claude
      publishes a no-op settings change on one node and checks that the
      `node-config/<slug>` PR opens with the `internal` label.
- [ ] **Name the first super admin(s) on production.** Either `fiesta create-user
      EMAIL NAME --admin` on the API host, or set `users.is_admin = true` for an
      existing EarthRef account. Super admins then grant node admins in `/<Key>/admin`.
      Product call: who gets super admin and who administers each node.
- [ ] **Deploy script, in addition to the 2026-09-12 item:** keep running `fiesta init`
      on every deploy (it imports `configurations/` into Postgres and brings up nodes created
      in the UI), and run the worker **without** `FIESTA_NODE` so it listens on every
      queue, including queues of nodes published later. The script still builds one
      SPA per node listed in `configurations/fiesta.yaml`, so a node created in the UI appears
      on the website only after its PR is merged and deployed.

## 2026-09-28 — Geospatial filter across levels

- [ ] **Rebuild each node's search index once this is deployed** (`fiesta rebuild
  --yes` per node, on dev and production). Search docs now get a position on
  every level (a specimen takes its sample's) and contribution docs carry all
  of their rows' positions. Until the rebuild, the area filter drops the
  levels without coordinates (specimens, measurements, ...) and matches a
  contribution by its first position only.

## 2026-09-30 — Locations mapped at their sites, no boxes

- [ ] **Rebuild MagIC's and OSU-MGR's search indexes once this is deployed**
  (`fiesta rebuild --yes`, dev and production; the dev rebuild below covers
  it if it runs after this deploy). A location (or cruise) doc's `_geo_point`
  becomes its sites' and samples' (cores', dives') positions, and the maps no
  longer draw boxes. Until the rebuild, a location is a single point at its
  box's centre, which is on the far side of the world when its `lon_w` and
  `lon_e` are swapped.

## 2026-09-30 — Lunar and Martian globes

- [ ] **Rebuild the dev search indexes** (`make fiesta ENV_FILE=.env.prod
  NODE=<slug> ARGS="rebuild --yes"` for karar, kdd, cdr, osu-mgr, erda, magic;
  this also covers the 2026-09-28 item above). The code and the node config
  (`search.bodies`) reached dev with the 2026-09-30 08:27 UTC deploy, and
  `fiesta init` on dev reported the config already imported; but the index
  still has the 7 Lunar MagIC locations (20329, 20328 ×3, 19955, 19781, 12366)
  in `_geo_point`, so they are drawn on Earth until the rebuild. Claude's
  attempt was blocked by the auto-mode classifier. The Moon/Mars basemaps are
  public services (OpenPlanetaryMap on CARTO, NASA Solar System Treks, USGS
  Astrogeology WMS) with no key; dev already serves `/v2/basemap/moon`.

## 2026-09-28 — Reference enrichment (Crossref/DataCite)

- [ ] **Run `fiesta worker` as a service on fiesta-ct** (blocker for everything
      after an upload: parsing, validation, indexing, and now reference metadata).
      The deploy script swaps the release and restarts the API only; nothing starts
      the worker, so dev has been drained by hand from a laptop. A systemd unit
      beside the API's, restarted by `deploy-fiesta.sh` after `fiesta init`:
      `ExecStart=/srv/fiesta/current/fiesta/backend/.venv/bin/fiesta worker`,
      `WorkingDirectory=/srv/fiesta/current/fiesta/backend`, the API's `EnvironmentFile`,
      `FIESTA_CONFIG_FILE=../../configurations/fiesta.yaml`, no `FIESTA_NODE` (every node's
      queue plus `default`; since 2026-10-01 never `ops`, which belongs to the
      MARFIK3 ops worker, and a node published in the admin UI is picked up by an
      in-process restart, not by listening on all queues), `Restart=always`
      (paths as the API's unit has them; these are inferred from the release
      layout, not read off the host). It starts the outbox poller itself.
- [ ] **Allow outbound HTTPS from the worker host** to `api.crossref.org` and
      `api.datacite.org`. Crossref's polite pool identifies us by
      `FIESTA_SMTP_FROM`; set it to an address someone reads if Crossref ever
      needs to reach us.

## 2026-09-28 — MapLibre poles view and Rock Magnetism view

- [ ] **Rebuild MagIC's search index once this is deployed** (`fiesta rebuild
  --yes` for magic, on dev and production; one rebuild also covers the item
  above). The `rock-mag` plugin's `rock_mag` docs exist only for contributions
  processed after deploy until then, so the home page's Rock Magnetism card
  opens an empty view.
- [ ] **Rebuild every node's search index after the records-and-rows change**
  (`fiesta rebuild --yes` per node, dev and production; covers the two rebuild
  items above). A level's rows sharing a name are now one doc, so Summaries
  counts records and Data (then Rows) their rows. Until the rebuild, old one-row docs
  show Summaries = Data, and the Rock Magnetism view says nothing is indexed.
- [ ] **Check the Rock Magnetism view against real use** with a rock magnetist
  (e.g. on dev after the rebuild): the panel set, and the rule that reads a
  contribution's coercivities/MDFs as mT when their median is above 1 T.

## 2026-09-28 — interactive PmagPy plots (`pmag-plots`)

- [ ] **Rebuild MagIC's search index once this is deployed** (`fiesta rebuild
  --yes` for magic, dev and production; one rebuild covers the items above).
  The contribution modal's plot tabs are counted from `pmag_plots` docs, which
  exist only for contributions processed after deploy until then, so older
  contributions show no plot tabs.
- [ ] **Have a paleomagnetist look over the plot tabs** on dev after the
  rebuild (Zijderveld axis convention, Arai pTRM-check drawing, which levels
  Equal Area offers), and choose what comes next: VGP Map and Anisotropy
  (the other legacy plot types), plots in the search view across
  contributions, or PmagPy itself on the backend for interpretation
  statistics (it would add matplotlib, pandas and scipy to the API).

## 2026-09-30 — Seamount Catalog (SC) node

- [ ] **Import the catalog on production.** Pick the steward account the 33
  region contributions belong to (the legacy pages name no contributors), then
  `python3 fiesta/scripts/sc-legacy-catalog.py --cache ../migration/sc/pages
  --inventory ../migration/sc --owner <steward email>` and `make fiesta
  ENV_FILE=.env.prod NODE=sc ARGS="sync-legacy ../migration/sc/inventory.json"`
  (add `--apply` once the dry run reads right). See `configurations/sc/README.md`.
- [ ] **Find the map images and grids.** They were served from
  `erda.sdsc.edu/maps/<area>/{JPG,GRD}/` (404 now) and earthref.org answers the
  same paths with HTML. If they survive on MARFIK or an SDSC backup, say where;
  the SC `maps` rows carry each file's name and legacy file id to attach them by.
- [ ] **Route `earthref.org/SC/` to FIESTA at that node's cutover.**
  `publish.web` is true in `configurations/sc.yaml` since 2026-12-08 (served on
  dev.earthref.org); the legacy CGI catalog still answers at `earthref.org/SC/`
  in production until the proxy is switched.

## 2026-10-01 — Scheduled operations on MARFIK3

`fiesta ops-worker` runs the jobs in `configurations/ops/schedules.yaml` (first:
`osu-mgr-incremental`, daily 10:00 UTC) and posts ✅/❌ to the MARFIK monitor
channel; see [ops-scheduler.md](ops-scheduler.md). Nothing runs until these are
done. Paths below (`/srv/fiesta-ops`, `/etc/fiesta`, user `fiesta`) are
suggestions; keep whatever MARFIK3 already uses and adjust the units to match.

- [ ] **Create the Slack app in the EarthRef workspace.** api.slack.com/apps →
      Create New App (from scratch) in the EarthRef workspace, e.g. "FIESTA ops";
      OAuth & Permissions → Bot Token Scopes: `chat:write` only; Install to
      Workspace; copy the Bot User OAuth Token (`xoxb-…`). In the EarthRef
      workspace's MARFIK monitor channel run `/invite @FIESTA ops` (without the
      invite every post fails with `not_in_channel`, which the ops worker logs).
      Put the channel's ID (channel details → bottom of the About tab, `C…`) in
      `configurations/ops/schedules.yaml` as `slack.channel` via a PR; until then the
      worker only logs its messages. Secret name: `FIESTA_SLACK_BOT_TOKEN`.
- [ ] **Check out and sync FIESTA on MARFIK3** (the ops worker reads
      `configurations/ops/schedules.yaml` and `configurations/fiesta.yaml` from it):
      `git clone https://github.com/earthref/FIESTA /srv/fiesta-ops/FIESTA`,
      then `cd /srv/fiesta-ops/FIESTA/fiesta/backend && uv sync --frozen`. Nothing
      deploys it yet: after a merge that changes `fiesta/backend/` or the schedules
      file, `git pull && uv sync --frozen && systemctl restart fiesta-ops-worker`
      (or extend the deploy workflow to MARFIK3 later).
- [ ] **Check out and sync osu-mgr-pipeline on MARFIK3** at the schedule's
      `cwd` (confirm `/srv/osu-mgr-pipeline` or change `cwd` in the schedules
      file): `git clone https://github.com/osu-mgr/osu-mgr-pipeline
      /srv/osu-mgr-pipeline && cd /srv/osu-mgr-pipeline && uv sync` (the command
      runs `.venv/bin/python`), then its `.env` with the OpenSearch and AWS/S3
      credentials it uses today (the pipeline loads it itself; FIESTA's
      variables are not passed to it). Check by hand once, as the service user:
      `.venv/bin/python osu_mgr_pipeline.py --incremental --since 72h --dry-run`.
      It must never run concurrently with itself, so stop any other cron or
      manual schedule for it once this one is live.
- [ ] **Env file `/etc/fiesta/ops-worker.env`** (owner root, group `fiesta`,
      mode 0640):

      ```
      FIESTA_DATABASE_URL=<same value as the FIESTA API's: the database whose procrastinate tables the jobs live in>
      FIESTA_SLACK_BOT_TOKEN=xoxb-…
      ```
- [ ] **Network access from MARFIK3**: FIESTA's Postgres (host and port of
      `FIESTA_DATABASE_URL`, plus any `pg_hba`/security-group rule for MARFIK3's
      address), the OpenSearch cluster and S3 (`s3.amazonaws.com` and the
      bucket's regional endpoint) for the pipeline, and `slack.com:443`.
- [ ] **systemd unit for the ops worker on MARFIK3**, modelled on the
      fiesta-ct worker unit above; `/etc/systemd/system/fiesta-ops-worker.service`:

      ```ini
      [Unit]
      Description=FIESTA ops worker (scheduled operations, ops queue)
      Wants=network-online.target
      After=network-online.target

      [Service]
      Type=simple
      User=fiesta
      Group=fiesta
      WorkingDirectory=/srv/fiesta-ops/FIESTA/fiesta/backend
      EnvironmentFile=/etc/fiesta/ops-worker.env
      Environment=FIESTA_CONFIG_FILE=../../configurations/fiesta.yaml
      ExecStart=/srv/fiesta-ops/FIESTA/fiesta/backend/.venv/bin/fiesta ops-worker
      Restart=always
      RestartSec=10
      # a stop gives running jobs 30 s (--graceful-timeout), then stops their
      # process groups and reports them interrupted; the cgroup kill is the backstop
      KillMode=control-group
      TimeoutStopSec=120

      [Install]
      WantedBy=multi-user.target
      ```

      `systemctl daemon-reload && systemctl enable --now fiesta-ops-worker`;
      `journalctl -u fiesta-ops-worker -f` shows each job's output. Then
      `fiesta ops-run osu-mgr-incremental` (same directory and env) to see a
      ✅ in the channel, and `fiesta ops-status` for the history. Run only one
      ops worker.
- [ ] **Missed-run timer on fiesta-ct** (a dead MARFIK3 cannot report itself).
      Needs `FIESTA_SLACK_BOT_TOKEN` in the env file it uses, `slack.com:443`
      from fiesta-ct, and the same `FIESTA_DATABASE_URL` as the ops worker (if
      fiesta-ct's API uses a different database, point this unit at the ops
      worker's). `/etc/systemd/system/fiesta-ops-watchdog.service`:

      ```ini
      [Unit]
      Description=FIESTA missed-run check for scheduled operations

      [Service]
      Type=oneshot
      User=<the API unit's user>
      WorkingDirectory=/srv/fiesta/current/fiesta/backend
      EnvironmentFile=<the API unit's env file>
      Environment=FIESTA_CONFIG_FILE=../../configurations/fiesta.yaml
      ExecStart=/srv/fiesta/current/fiesta/backend/.venv/bin/fiesta ops-watchdog --post --every 3600
      # exit 1 means "something is overdue" and was posted to Slack
      SuccessExitStatus=1
      ```

      and `fiesta-ops-watchdog.timer`:

      ```ini
      [Unit]
      Description=Hourly FIESTA missed-run check

      [Timer]
      OnCalendar=hourly
      AccuracySec=1min

      [Install]
      WantedBy=timers.target
      ```

      `systemctl enable --now fiesta-ops-watchdog.timer`.
- [ ] **Optional, in osu-mgr-pipeline:** have `--incremental` write a JSON
      object of its counts (cruises reprocessed, docs indexed, warnings) to the
      path in `FIESTA_OPS_SUMMARY_JSON`, or print it as its last stdout line, so
      the ✅ message carries them. Without it the message has only the duration.

## 2026-10-22 — Self-hosted runners vs. fork PRs

FIESTA, MagIC, CDR, KArAr and KDD are public, and the `marfik-deploy` (org
level, MARFIK) and `fiesta-ct` runners are self-hosted. No deploy.yml has a
`pull_request` trigger, but that does not protect the runners: GitHub runs the
workflow files *from the PR*, so a fork PR can add
`.github/workflows/x.yml` with `on: pull_request` and
`runs-on: [self-hosted, marfik-deploy]`, and it runs on MARFIK. Today only a
first-time contributor's PR waits for approval (MagIC, CDR, KArAr and KDD are
still `first_time_contributors`; FIESTA requires approval for every external
contributor since 2026-10-26). fiesta-ct has the guard (2026-10-26, see Done);
MARFIK still needs it, and the rest are layers on top.

- [ ] **Install the pre-job guard on MARFIK** (done on fiesta-ct). It refuses
      every job whose workflow is not on an allowlist of
      `<repo>/.github/workflows/deploy.yml@refs/heads/<branch>` refs; a fork PR's
      ref is `…@refs/pull/<n>/merge`, so it can never match. As root, with
      `<runner dir>` the directory holding the runner's `config.sh` and `.env`:
      `install -o root -g root -m 0755 fiesta/scripts/runner-job-guard.sh /etc/github-runner/job-guard.sh`
      (from a FIESTA checkout after this PR merges), then
      `/etc/github-runner/allowed-workflows` (root-owned, 0644 — the runner
      user must be able to read it but not change it). On MARFIK:

      ```
      earthref/MagIC/.github/workflows/deploy.yml@refs/heads/main
      earthref/MagIC/.github/workflows/deploy.yml@refs/heads/dev
      earthref/CDR/.github/workflows/deploy.yml@refs/heads/main
      earthref/CDR/.github/workflows/deploy.yml@refs/heads/dev
      earthref/KArAr/.github/workflows/deploy.yml@refs/heads/main
      earthref/KDD/.github/workflows/deploy.yml@refs/heads/main
      ```

      On fiesta-ct: `earthref/FIESTA/.github/workflows/deploy.yml@refs/heads/main`.
      Then append
      `ACTIONS_RUNNER_HOOK_JOB_STARTED=/etc/github-runner/job-guard.sh` to
      `<runner dir>/.env` and restart the runner service
      (`sudo ./svc.sh stop && sudo ./svc.sh start` in `<runner dir>`). Check it
      by re-running the last successful `Deploy` on each repo: its "Set up
      runner" step shows the hook and the deploy proceeds. A refused job fails
      with `runner-job-guard: refusing job: …` in that step. A new deploying
      workflow or branch needs a line here first.
- [ ] **Require approval for all outside contributors' workflows** on MagIC,
      CDR, KArAr and KDD (FIESTA done 2026-10-26; each repo → Settings → Actions → General →
      "Approval for running fork pull request workflows from contributors" →
      "Require approval for all external contributors"; or
      `gh api -X PUT repos/earthref/<repo>/actions/permissions/fork-pr-contributor-approval -f approval_policy=all_external_contributors`).
      Claude's attempt on 2026-10-22 was blocked by its permission settings.
      Never approve a fork PR's run without reading its `.github/` changes.
- [ ] **Restrict the `marfik-deploy` runner's group** (org admin: github.com/
      organizations/earthref/settings/actions/runner-groups). Put the runner in
      its own group with Repository access = MagIC, CDR, KArAr, KDD only, and,
      if the plan offers it, Workflow access = the `deploy.yml@refs/heads/main`
      / `@refs/heads/dev` refs above. The `admin:org` scope Claude's `gh` token
      lacks is needed to read or change this.
      The earthref org is on GitHub Free (checked 2026-10-22), which as far as
      Claude knows has only the Default runner group and no workflow
      restriction; the pre-job guard covers the same risk until a plan change.

## 2026-10-25 — Contribution modes and the KdD data source

Nodes now run in public-contributions or data-source mode
([data-sources.md](data-sources.md)). Since 2026-10-26 `configurations/fiesta.yaml` says
`source`, so dev mirrors every node and refuses uploads with no env change (when a
node cuts over: `source,karar=public` there, or `FIESTA_CONTRIBUTIONS_MODE` on a
host). Each node's sync schedule is on its admin page's **Data source** tab
(`legacy.sync`, off by default); that tab also shows the last runs. Synced
records are parsed and indexed by the node's worker, so the "Run `fiesta worker`
as a service on fiesta-ct" item above applies here too.

- [x] **Create the KdD sync account on dev** (done 2026-11-09: `source-sync@earthref.org`,
      node admin of every node). Was: a dedicated account (e.g. a `sources@`
      address you control), made a KdD node admin in `/admin` — not a super admin.
      Its email and password go only in the MARFIK3 env file below.
- [ ] **`/etc/fiesta/source-kdd.env` on MARFIK3** (root:fiesta, 0640), the
      `kdd-source` schedule's `env_file`: `FIESTA_SOURCE_API=https://dev.earthref.org`,
      `FIESTA_SOURCE_EMAIL`, `FIESTA_SOURCE_PASSWORD` (the account above),
      `FIESTA_OPENSEARCH_URL` with read access to the legacy `kdd` and `er_users`
      indices, `FIESTA_S3_ACCESS_KEY` / `FIESTA_S3_SECRET_KEY` / `FIESTA_S3_REGION`
      that can read `kdd-activated-contributions`, and `FIESTA_S3_ENDPOINT=` (empty,
      AWS). Never `FIESTA_DATABASE_URL`: the script writes only through the API.
      Create `/var/lib/fiesta-ops/sources/kdd` owned by the ops service user.
- [ ] **Run it once by hand on MARFIK3**, as the service user from
      `/srv/fiesta-ops/FIESTA/fiesta/backend` with that env file loaded:
      `.venv/bin/python ../../configurations/sources/kdd.py --state-dir /var/lib/fiesta-ops/sources/kdd --dry-run`,
      then without `--dry-run` (both read `/etc/fiesta/source-kdd.env`, e.g. via
      `set -a; . /etc/fiesta/source-kdd.env; set +a`). Expect 0 applied (Claude's dev
      run of 2026-11-10 landed all 264) and 0 quarantined with the owner map below. Then on `/KdD/admin/nodes/kdd?section=source` tick "Sync on a
      schedule", Save to Draft and publish; the ops worker picks it up within a
      minute, no restart.
- [ ] **Check the dev reverse proxy's request body limit** for
      `PUT /v2/*/source/records/*` (multipart). KdD files are tens of KB; MagIC's
      reach hundreds of MB when its source sync follows.

## 2026-11-07 — MagIC data source, hourly

`configurations/sources/magic.py` keeps dev MagIC in step with Meteor MagIC. Its schedule
`magic-source` is already on in git (`legacy.sync`: `enabled: true`, `40 * * * *`),
so it starts with the MARFIK3 ops worker (§2026-10-01) as soon as the env file
below exists; untick "Sync on a schedule" on `/MagIC/admin/nodes/magic?section=source`
to pause it. Synced records still need the fiesta-ct worker (§2026-09-28), or
dev must be drained by hand. A read-only comparison on 2026-11-07 found 7,614 of
the 7,658 bulk-imported records unchanged, 40 new contributions and 35 changed,
so the first run sends about 75 records.

- [x] **Make the sync account a MagIC node admin** on dev (2026-11-09):
      `source-sync@earthref.org` ("FIESTA sync", id 5423) is a node admin of every
      served node (magic, kdd, cdr, karar, erda, osu-mgr, sc), not a super admin.
      Its password is in the main checkout's gitignored `migration/kdd/source-sync.env`;
      use the same values in `/etc/fiesta/source-<slug>.env` on MARFIK3.
- [ ] **`/etc/fiesta/source-magic.env` on MARFIK3** (root:fiesta, 0640): the same
      variables as `source-kdd.env`, with OpenSearch read on `magic` and `er_users`
      and S3 read on `magic-activated-contributions`, `magic-contributions` and
      `magic-private-contributions`. Create `/var/lib/fiesta-ops/sources/magic`
      owned by the ops service user. Optional: copy this machine's
      `.claude/worktrees/karar-legacy-sync/migration/magic/hashes.json` into it,
      or the first run downloads ~2.5 GB from S3 just to hash it.
- [ ] **Run it once by hand on MARFIK3** (as for KdD):
      `.venv/bin/python ../../configurations/sources/magic.py --state-dir /var/lib/fiesta-ops/sources/magic --dry-run`,
      then without `--dry-run`. Dev was caught up from the laptop on 2026-11-09
      (77 applied, 74 quarantined, `missing_from_source: 9`, errors 19014 and 19020:
      no S3 object and no indexed tables in Meteor), so expect only what changed
      since, but a cold state dir still takes ~30 min. The script exits 1 while
      those two errors stand.
- [x] **Decide what an `er_users` email change means** (§A; 2026-11-09: follow
      the new email, applied in the laptop run). 30 MagIC
      contributions changed owner email in `er_users` since September (17 from
      one fsu.edu address to tufts.edu, 11 from a ucsd.edu address to an
      unrelated gmail.com one, 2 others). The importer matches owners by
      email, so the sync moves them to an account for the new address (created
      without a password if missing) and leaves the old FIESTA account as it is.
      Either accept that or merge the accounts before the first run.

## 2026-10-26 — SPA shell caching on fiesta-ct

- [ ] **Send `Cache-Control: no-cache` for the SPA shell on dev.earthref.org.**
      The host nginx on `fiesta-ct` (not in this repo) serves `/<Node>/` HTML
      with only `Last-Modified`/`ETag`, so browsers may heuristically cache
      `index.html` for hours, and after a deploy a stale shell points at
      hashed chunks the release swap removed ("Failed to fetch dynamically
      imported module"). In each node's SPA-fallback location add
      `add_header Cache-Control "no-cache";` (as `fiesta/frontend/nginx.conf.template`
      now does); keep `assets/` at `public, immutable`. Optional: have
      `deploy-fiesta.sh` copy the previous release's `assets/` into the new one
      so tabs open across a deploy keep working without a reload. After:
      `curl -sI https://dev.earthref.org/MagIC/search` shows `no-cache`.

## 2026-11-10 — KArAr, KdD and CDR synced to dev; their schedules

On 2026-11-10 Claude ran `configurations/sources/karar.py`, `kdd.py` and the new `cdr.py` from the
laptop against dev (as `source-sync@earthref.org`): KArAr 29 applied, KdD 264 (owner
map: "Roger Nielsen" → `rnielsen`), CDR 682, every contribution Meteor CDR publishes (owner map: handle `cdr` →
`admin@osu-mgr.org`; the unactivated #88 withheld by `legacy.exclude_ids`). `admin@osu-mgr.org` had no
EarthRef account, so the CDR owner map declares it under `owner_accounts` and dev
created it, without a password, on the first record. The owner maps are in the
`node-source-syncs` worktree's gitignored `migration/<slug>/owner_map.json`.

- [ ] **Owner maps on MARFIK3** for the scheduled runs (the ops config's
      `owner_map: /etc/fiesta/source-{slug}-owners.json`, root:fiesta 0640):
      `source-kdd-owners.json` = `{"owner_names": {"Roger Nielsen": "<rnielsen's email>"}}`;
      `source-cdr-owners.json` = `{"owner_handles": {"cdr": "admin@osu-mgr.org"},
      "owner_accounts": {"admin@osu-mgr.org": {"name": "OSU Marine and Geology Repository"}}}`.
      KArAr needs none. Without them the schedules quarantine those records.
- [ ] **`/etc/fiesta/source-karar.env` and `source-cdr.env` on MARFIK3**, as for KdD:
      OpenSearch read on `karar` / `cdr-3` and `er_users`; S3 read on
      `karar-activated-contributions` and `karar-contributions` (CDR has no bucket).
      Then enable each node's schedule on its admin **Data source** tab when wanted.
- [ ] **Give `admin@osu-mgr.org` a login** when OSU-MGR staff need it: it owns all CDR
      contributions on dev but has no password (a password reset to that mailbox).

## Done

- [x] **CDR XRF element columns approved and added** (2026-11-16, PR #241): the user
      asked for the columns the XRF contributions carry; 25 elements and the
      scanner's normalisation columns are now in `configurations/cdr/data_models/1.0.json`,
      so FIESTA's CDR import no longer flags them. CDR rebuilt on dev 2026-11-16
      (`fiesta-cdr-build-b5e41653…`, 682 contributions, 18 min) and locally; dev search
      returns `si`, `ba`, `la`, `nd` for contribution 668. Rebuild again at the production cutover.

- [x] **Branch protection and Actions token on FIESTA** (2026-10-22): ruleset
      "Protect main" (PR + 1 approval + `CI` + `check-labels`, admin bypass PR-only),
      default `GITHUB_TOKEN` read-only, workflows cannot approve PRs.
- [x] **Pre-job guard on fiesta-ct** (2026-10-26): `fiesta/scripts/runner-job-guard.sh`
      installed as `/etc/github-runner/job-guard.sh`, allowlist
      `earthref/FIESTA/.github/workflows/deploy.yml@refs/heads/main`, wired via
      `ACTIONS_RUNNER_HOOK_JOB_STARTED`; the runner refuses every other workflow.
- [x] **Fork-PR approval on FIESTA** (2026-10-26): `all_external_contributors`
      (verified via the API), so every fork PR's CI waits for a maintainer.
- [x] **Write collaborators on FIESTA** (decided 2026-10-26): njarboe,
      Swanson-Hysell and osu-argon keep write access; new developers work from
      forks (CONTRIBUTING.md). `main` is protected by the ruleset above; the
      runner guard covers workflows they push on other branches.

## Phase M — live migration and recovery gates

- [ ] Supply and verify each node's full source inventory (public/private buckets,
      pipeline indices, metadata export contracts, available historical objects,
      attachment keys and deletion markers). Review ownership/account mappings and
      DOI/version links; approve explicit exceptions for unavailable history.
- [ ] Provide scoped legacy source-read and FIESTA destination-write credentials
      through environment/secret management. Confirm production bucket Versioning
      and retention preserve every retained revision and its processing artifacts.
- [ ] Set Postgres backup/WAL archive destinations, retention, RPO/RTO, matching
      object retention and application-image retention. Rehearse an isolated full
      restore with `fiesta verify-storage`, rebuild and outbox replay.
- [ ] Size full-inventory imports and allowed-ID search filters on a production-sized
      rehearsal; set batch sizes and operational limits before enabling live traffic.
- [ ] Approve per-node write freeze, final sync/reconciliation, traffic switch and
      rollback window. Disable legacy sync at cutover; preserve new FIESTA revisions
      if rolling back after accepting writes. See [storage-and-migration.md](storage-and-migration.md).
