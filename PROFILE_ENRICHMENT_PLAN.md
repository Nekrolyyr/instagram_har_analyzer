# Profile enrichment: plan

Goal: for users that are already in the dataset but whose profile was never opened
(`users.profile_fetched = 0`), fetch the profile data automatically. The result is a `.har`
file in `source/` that `har-analyzer run-all` ingests like any browser capture.

## 1. Findings

### What the browser does (`network-log-2026-10-01T14-38-53_USER.har`)

Opening a profile triggers these Instagram calls (other calls are UI noise):

| Call | Endpoint | Variables | Already handled by the analyzer |
|---|---|---|---|
| `PolarisUserHoverCardContentV2Query` | `/api/graphql` | `{"userID": id}` | yes, `PROFILE_INFO` (small header, no counts) |
| `PolarisProfilePageContentQuery` | `/api/graphql` | `{"id": id, "enable_integrity_filters": true, __relay_internal__pv__…}` | yes, `PROFILE_INFO`, sets `profile_fetched = 1` |
| `PolarisProfilePostsQuery` | `/graphql/query` | `{"data": {"count": 12, …}, "username": name, …}` | yes, media rule (first 12 posts) |
| `PolarisProfilePostsTabContentQuery_connection` | `/graphql/query` | same, plus `after` cursor, `first: 12` | yes, media rule (next pages) |
| `PolarisProfileSuggestedUsersWithPreloadableQuery`, `…StoryHighlightsTray…`, `…NoteBubble…`, `…SchoolPartnerBadge…` | `/api/graphql` | user id | context or drop |

All of them are form-encoded POSTs. Besides `variables` and `doc_id`, the request needs these
session values:

- body: `fb_dtsg`, `lsd`, `jazoest`, `av`, `__user`, `__a`, `__comet_req`, `__hs`, `__rev`,
  `__spin_*`, … (`__dyn`/`__csr` are bundle hints and are most likely optional)
- headers: `X-CSRFToken` (= `csrftoken` cookie), `X-FB-LSD`, `X-IG-App-ID` (`936619743392459`),
  `X-FB-Friendly-Name`, `X-ASBD-ID`
- cookies: `sessionid`, `csrftoken`, `ds_user_id`, … The browser sends these automatically
  with a same-origin `fetch`.

### What the analyzer needs from a HAR entry

`ingest/classifier.py` and `ingest/pipeline.py` read only:
`startedDateTime`, `request.method`, `request.url`, `request.postData.text` (with
`fb_api_req_friendly_name`, `doc_id` and `variables`), `request.headers`/`cookies` (only for
`ds_user_id`, used to detect the viewer), `response.status`, `response.content.mimeType` and
`response.content.text`. Ingest stores no headers or cookies.

So **no analyzer change is needed to ingest the result**. Every call the collector makes is
already covered by an existing keep rule and extractor.

### Size of the job

`03_dataset.sqlite` contains 30,726 users. 518 of them have `profile_fetched = 1`, so about
**30,200 profiles** are missing. At a safe pace of roughly 200 to 400 profiles per hour per account,
fetching all of them would take days. Instagram blocks faster crawling (HTTP 429,
"Please wait a few minutes", checkpoint, or a logged-out account). That's why the
**priority order** of the targets matters as much as the collector itself.

## 2. Approach options

| | A. In-browser collector (recommended) | B. Playwright-driven Firefox | C. Python `requests` with copied cookies |
|---|---|---|---|
| Authentication | Uses your logged-in Firefox Dev Edition tab. Nothing to copy. | Separate Playwright Firefox build with its own profile. Log in once. | Copy cookies, `fb_dtsg` and `lsd` by hand. They expire. |
| Token refresh | Reads tokens from the page and re-reads them from a fresh `GET /` | The browser handles it | Has to be built and maintained |
| Fidelity | Same endpoints and `doc_id`s as the web app, 1 to 3 calls per user | Real page navigation, about 10 calls per user | Same as A, but not a browser fingerprint |
| HAR output | The script writes it (Network Logger can run alongside as a backup) | `record_har_path`, built in | Synthetic |
| Effort / risk | Low / low | Medium / low (heavier, slower) | Medium / high (detection, token breakage) |

**Recommendation: A.** It stays inside your existing workflow (Firefox Dev Edition, a
logged-in session, HAR files in `source/`). Authentication is a non-issue because the
requests are same-origin `fetch` calls from the instagram.com tab. It also makes the fewest
requests per profile. Option B is the fallback if Instagram starts rejecting direct GraphQL calls
that aren't preceded by a page navigation.

## 3. Design (option A)

```
har-analyzer targets  ──►  data/targets.json  ──►  collector (in the IG tab)  ──►  source/*_USER-collector.har
        ▲                  (users + query templates)       fetch() + build HAR                │
        └───────────────────────── har-analyzer run-all ◄──────────────────────────────────────┘
```

### 3.1 Analyzer side: new command `har-analyzer targets`

New module `src/har_analyzer/targets.py` with a CLI subcommand.

```
har-analyzer targets [--limit 300] [--min-score 1] [--include-private] [--posts 0|1|N]
                     [--out data/targets.json]
```

1. **Select** users from `03_dataset.sqlite` where `profile_fetched = 0`, and exclude the viewer.
2. **Rank** them by how relevant they are to the analysis, computed from data already in the
   dataset:
   `score = 3*comments + 2*mentions + likes + follows_edges + tags + coauthored`.
   Write the highest scores first. `--min-score` drops users that appear only once, for example
   in a single follower list.
3. **Query templates**: for each needed `api_name` (`PolarisProfilePageContentQuery`,
   `PolarisProfilePostsQuery`, `PolarisProfilePostsTabContentQuery_connection`), read the
   **newest** frame from `01_frames.sqlite` and take its `doc_id`, `path` and `variables`. Replace
   the id, username and cursor with placeholders. The collector then always uses the
   `doc_id`s and relay flags of your latest capture. That handles the doc_id drift the
   filter already warns about. Recording a new manual `_USER` capture refreshes the templates.
4. Output:
   ```json
   {"generated_at": "...", "viewer_id": "...",
    "queries": {"profile": {"path": "/api/graphql", "friendly_name": "...", "doc_id": "...", "variables": {...}},
                "posts": {...}, "posts_next": {...}},
    "options": {"posts_pages": 1, "delay_ms": [8000, 20000], "batch_size": 100},
    "targets": [{"user_id": "199608268", "username": "izzymalek", "score": 17}, ...]}
   ```
   `targets.json` contains personal data, so it is written to `data/`, which is git-ignored.

Tests: `tests/test_targets.py` (ranking, exclusions, template placeholders) with the existing
synthetic fixtures.

### 3.2 Collector: `collector/ig_profile_collector.js`

A single plain JS file, pasted into the DevTools console of a logged-in `www.instagram.com`
tab. Console code is not subject to the page's CSP. Steps:

1. **Load the targets**: inject a small overlay with a file picker for `targets.json`. A
   `fetch` to localhost would be blocked by Instagram's CSP. The overlay shows progress and has
   Start, Pause, Stop and Save HAR buttons.
2. **Get the session values**:
   - `csrftoken` and `ds_user_id` from `document.cookie`
   - `fb_dtsg` and `lsd` from the page HTML (`"DTSGInitialData",[],{"token":"…"}`,
     `"LSD",[],{"token":"…"}`), with fallback to `require("DTSGInitialData")` when it's available
   - `jazoest` computed from `fb_dtsg` (`"2" + sum of char codes`)
   - `__hs`, `__rev`, `__spin_r/b/t`, `__hsi` from the page's `SiteData` config
   - **Refresh**: on an auth or token error (`401`, `"error": 1357004`, a login redirect), fetch
     `GET https://www.instagram.com/` as text, extract the tokens again and retry once. The page
     doesn't need to be reloaded, so the script keeps running.
3. **Per target** (in score order):
   1. `profile` query with `{id}`. This yields the full header and sets `profile_fetched` after
      ingest.
   2. If `posts_pages > 0`, the account isn't private and `media_count > 0`: run the `posts`
      query with `{username}`. Then run `posts_next` with the returned `end_cursor` up to
      `posts_pages - 1` times.
   3. Wait a random delay from `delay_ms`. After every `batch_size` users, take a longer break
      (for example 5 to 10 minutes).
4. **Guard rails**:
   - `429`, `"Please wait a few minutes"`, `checkpoint_required`, `login_required`, or a
     redirect to `/accounts/login` → **stop immediately**, save the HAR and show the reason.
     Don't retry automatically into a block.
   - A hard cap per run (`--limit` in `targets`, default 300).
   - Exponential backoff for `5xx` responses.
   - Progress (done user ids) in `localStorage`, so a reload can resume. The real resume source
     is the dataset itself: after `run-all`, `targets` no longer lists users that were fetched.
5. **Build the HAR**: for each request, push an entry with exactly the fields listed in §1.
   Additionally:
   - `log.creator = {"name": "har-analyzer-collector", "version": "1"}`
   - `request.headers` contains `X-FB-Friendly-Name`, and `request.cookies` contains only
     `ds_user_id` (needed for viewer detection). **No** `sessionid`, `csrftoken`, `fb_dtsg` or
     `lsd`: they are removed from `postData` before writing. The collector HAR then contains no
     session secrets, unlike the Network Logger files.
   - `response.content.text` = raw response text, `mimeType` taken from the response header.
6. **Save**: download it as a Blob,
   `network-log-<ISO timestamp>_USER-collector.har`, automatically every `batch_size` users and
   on stop. Move the files into `source/`. If Firefox's download folder is set to `source/`,
   no manual step is needed.

Network Logger can keep running in parallel. It records the same `fetch` calls, so it is a
backup if the collector's own HAR export fails.

### 3.3 Workflow

```bash
har-analyzer targets --limit 300 --posts 1      # writes data/targets.json
# Firefox Dev Edition, logged-in instagram.com tab → DevTools console → paste collector,
# pick data/targets.json, Start. Wait for "done" or "stopped: rate limit".
har-analyzer run-all                            # ingests the new *_USER-collector.har
har-analyzer check                              # users.profile_fetched should increase
```

Repeat per session or per day. Each run picks the next most relevant users that are still
missing.

### 3.4 Analyzer touch-ups (small)

- README: new section "Profile enrichment", plus the `targets` command in the CLI table.
- `v_coverage` or a new `v_enrichment` line: profiles fetched vs. total, by score bucket.
- Optional: store `log.creator.name` in `ingested_files`, so you can tell collector captures
  from manual ones.
- Test: a small synthetic collector HAR in `tests/` that is ingested through the normal pipeline
  and asserts `profile_fetched = 1`. This guards the HAR format contract.

## 4. Implementation order

1. **Spike (about 30 min, manual)**: in the console, send one `PolarisProfilePageContentQuery` with
   the minimal parameter set (`fb_dtsg`, `lsd`, `jazoest`, `av`, `__user`, `__a=1`,
   `__comet_req`, `doc_id`, `variables` + headers) and check whether it returns `data.user`. This
   shows which `__*` parameters are really required, and it is the main technical risk.
2. `har-analyzer targets` plus tests.
3. Collector: tokens, a single request, HAR builder. Test with 5 users, then `run-all` and
   check the result in `users`.
4. Collector: loop, delays, guard rails, overlay, chunked saving, resume.
5. Posts paging option.
6. README, coverage view, format-contract test.

## 5. Risks and open points

- **Account risk**: automated requests violate Instagram's terms of use and can get the
  account rate-limited, checkpointed or disabled. Use conservative defaults (8 to 20 s per profile,
  300 per run) and stop on the first warning sign. A secondary account is advisable.
- **Private accounts**: the header (counts, bio) is visible, but posts are not. The collector
  skips posts for them.
- **Renamed or deleted users**: `profile` uses the id, so renames are fine and show up in
  `username_history`. A deleted account returns `user: null`, which the extractor already
  treats as empty.
- **doc_id / parameter churn**: templates come from the newest capture. If a query starts
  failing, record a new manual `_USER` HAR and run `targets` again.
- **Personal data (GDPR)**: you are systematically collecting data about third parties. The existing
  safeguards (git-ignored `source/`/`data/`, `--pseudonymize` export) still apply, and
  `targets.json` belongs to the same category.
