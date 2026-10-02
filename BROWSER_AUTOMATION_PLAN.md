# Browser automation: plan

**Update (2026-10-02):** `browse` now runs unattended: the batch pause with the manual HAR save
and the 5-10 min breaks are gone (`--batch` removed), only short per-step pauses remain, and
Windows is kept awake during the run (`SetThreadExecutionState`, `--allow-sleep` to disable).
Sections 5 and 7 below describe the original, more cautious pacing.

**Status (2026-10-02):** phase 1 implemented (`src/har_analyzer/browse/`, `har-analyzer browse`,
`targets --need follows`, `tests/test_browse.py`). Smoke-tested against a local fake of the
profile page and follow dialog in Firefox 158 through `--connect-existing`. Phase 0 against the
real instagram.com (selectors, "see more" button, Network Logger behaviour) is still open.

Goal: for each user in `data/targets.json`, open the profile in the real, logged-in Firefox
Developer Edition, open the follower list and scroll until about 100 followers have been seen,
close it, open the "gefolgt" (following) list and do the same, then go on to the next profile.
The **Network Logger** extension already running in that browser records everything as a HAR
file, so the automation records nothing itself. The resulting `*.har` files go into `source/`
and `har-analyzer run-all` ingests them like any manual capture.

This replaces the console collector's direct API calls (`collector/ig_profile_collector.js`)
with real page use: real headers, real request order, and no hand-built `doc_id` templates.

## 1. Findings

### What one profile visit produces (`network-log-2026-10-02T08-38-42_USER_Follower.har`)

| Step | Requests |
|---|---|
| open profile | `PolarisProfilePageContentQuery`, `PolarisProfilePostsQuery`, highlights, suggested users, … |
| open "gefolgt" | `GET /api/v1/friendships/{id}/following/?count=12` → 12 users, then `POST …/show_many/` |
| scroll | `…/following/?count=12&max_id=12`, `max_id=24`, … (one page per 12 users) |
| open "Follower" | `GET …/followers/?count=12&search_surface=follow_list_page`, then `max_id=250\|<token>`, … |

- The analyzer already handles all of these: `PROFILE_INFO`, media, and the `FOLLOWERS` /
  `FOLLOWING` rules and extractors. The target user comes from the URL path. **No analyzer change
  is needed.**
- About 100 users is about 9 pages per list. With `show_many` and the profile queries, that is
  about 40 API requests per profile.
- The follower response includes `use_clickable_see_more: true` and
  `should_limit_list_of_followers`. For large accounts Instagram may show only part of the list,
  or a "Mehr anzeigen" button instead of loading more when you scroll (see 4.3).
- **HAR size:** this capture is 32 MB for one profile and only 6 list pages: 19 MB video, 9 MB
  images, and 0.09 MB of the JSON we actually need. 100 profiles at this rate would be several GB,
  so media has to be kept out (see 5).

### Firefox and the framework

- **Playwright** cannot drive a stock Firefox, because it needs its own patched build. Without the
  user's profile there is no session and no Network Logger, so Playwright is out.
- **Selenium 4 + geckodriver** can attach to an already running Firefox:
  1. Start Firefox Developer Edition with `-marionette`. Its own profile, session and extensions
     stay as they are.
  2. Connect with geckodriver `--connect-existing --marionette-port 2828`.

  Selenium Manager downloads geckodriver automatically. WebDriver clicks are trusted input
  events, and wheel scrolling is available through the Actions API.
- While Marionette is active, Firefox shows the robot icon and a striped address bar, and it sets
  `navigator.webdriver = true`. Instagram can read this. See 7 for the fallback.

**Recommendation:** Python + Selenium, attached with `--connect-existing`. This fits the existing
Python project and CLI.

## 2. Setup (once per session)

1. Close Firefox Developer Edition, then start it with Marionette:
   `"C:\Program Files\Firefox Developer Edition\firefox.exe" -marionette`
   This uses the `dev-edition-default` profile, so you are already logged in and Network Logger
   is installed.
2. Start Network Logger in that window. Optionally exclude media (see 5).
3. `pip install -e .[automation]` adds `selenium>=4.20`.
4. `har-analyzer targets --limit 100` writes `data/targets.json` (see 6 for a follow-list mode).
5. `har-analyzer browse` (new) connects, opens a new tab of its own and starts. Do not use that tab
   while it runs. Other tabs and windows are fine.

## 3. Flow per profile

```
for target in open targets (score order, skipping ones in data/browse_progress.json):
    open https://www.instagram.com/<username>/ in the automation tab
    wait for the profile header; classify the page (4.1) → skip or stop if needed
    read follower / following counts from the header
    if the followers link is clickable and count > 0:
        click a[href="/<username>/followers/"]   → dialog opens
        scroll the dialog until a stop rule fires (4.2)
        close the dialog (Escape, else the close button), check it is gone
        pause 2–5 s
    same for a[href="/<username>/following/"]  ("gefolgt")
    record the result in browse_progress.json
    pause 10–30 s (long break every N profiles, see 5)
```

- **Selectors:** the profile stats row is found by its text, because the follower and following
  entries are `<a href="#" role="link">` (layout of 2026-10-02):
  - "1.698 Beiträge" is a span; "2,9 Mio. Follower" is a link with an exact `title="2.952.848"`;
    "1.220 Gefolgt" is a link.
  - The pattern is number + word (`texts.STAT_WORDS`, German and English).
  - The mutual-followers link ("a, b + 17 weitere Personen sind Follower",
    `href="/<user>/followers/mutualOnly"`) does not match and is never clicked.
  - There is no `<header>` element; "profile loaded" means the stats row is present.
  - Links to `/<user>/followers/` and `/<user>/following/` are still accepted as a fallback.
- **Scroll container:** the descendant of `div[role="dialog"]` whose computed `overflow-y` is
  `auto`/`scroll` and whose `scrollHeight > clientHeight`. A small JS helper finds it, so no
  generated class names are needed.
- **Counting what has been seen:** keep the set of unique profile links in the list, i.e.
  `a[href]` matching `^/[^/]+/$`, excluding the dialog owner. A set still works if Instagram
  virtualizes the list.
- **Scrolling:** wheel actions over the list (`ActionChains.scroll_from_origin`) in random steps
  of 250–600 px, 0.8–2.5 s apart. If wheel scrolling does not trigger loading, fall back to setting
  `scrollTop` with JS.
- **Clicks:** only the two list links, the close button and the profile URL. Never a `button`
  inside the list, because those are "Folgen"/"Entfernen" buttons. The only exception is a
  verified "see more" button (4.3).

## 4. Edge cases

### 4.1 Page state after opening a profile

| State | How to detect | Action |
|---|---|---|
| normal profile | header with the two list links | continue |
| private, not followed | count text exists but is not an `<a>`, or "Dieses Konto ist privat" | log `private`, next profile (profile queries are still recorded) |
| not found / renamed | "Diese Seite ist leider nicht verfügbar" / no header | log `not_found`, next profile |
| count 0 | header count is 0 | skip that list |
| logged out | URL `/accounts/login` | **stop the run** |
| checkpoint | URL `/challenge/` or `checkpoint` | **stop the run** |
| rate limit / action block | dialog "Versuche es später noch einmal", "Wir schränken bestimmte Aktivitäten ein" | **stop the run** and tell the user to wait hours, not minutes |
| page did not load | no header after 20 s | one reload, then log `error` and go on |

The texts depend on the language, so each one lives in a small `{de, en}` table.

### 4.2 When to stop scrolling a list (the first rule that fires wins)

1. **Enough:** seen ≥ target. The target is 100 by default, randomized to 95–110 per list so the
   page count varies. Since rows come in pages of 12, this means about 9 pages.
2. **Fewer than the target:** seen ≥ the header count. Parse the exact number from the `title`
   attribute of the count `span` where present. Otherwise parse the text: `"1.234"`,
   `"12,3 Tsd."`, `"1,2 Mio."`, `"1.2M"`. An abbreviated count is only a lower bound.
3. **End of the list:** a "Vorschläge für dich" / "Suggested for you" heading appears inside the
   dialog. Rows after it are suggestions, not followers, and are not counted.
4. **Stall (large accounts that show only the first ~20–50):** no new rows after 3 scroll steps
   and no loading spinner for about 8 s, while still at the bottom of the list.
5. **Safety caps:** at most 40 scroll steps or 3 minutes per list.

Every stop reason is logged per list (`target`, `count`, `end`, `stall`, `cap`) to tune the rules
after the first runs.

### 4.3 To check in phase 0 (behaviour not visible in the HAR)

- Does a "Mehr anzeigen" / "See more" button appear at the end of a limited follower list
  (`use_clickable_see_more`)? If clicking it loads more users, allow exactly that button
  (matched by text and position after the last row). Otherwise treat it as a stall.
- Does the following dialog have tabs ("Personen" / "Hashtags")? Stay on the people tab.
- Is the list virtualized (rows removed while scrolling)? The counting set covers this either way.
- Does clicking a list link change the URL to `/<username>/followers/`? This is used to check that
  the dialog opened. Opening that URL directly is the fallback if a click does nothing.

## 5. Pacing, chunking and HAR size

- **Pauses:** 2–5 s between the two lists and 10–30 s between profiles. Every 20 profiles
  (`--batch`), a 5–10 min break. Optional daily cap, `--max-profiles`, default 150.
- **Chunking:** we do not know whether Network Logger can save on its own (open question 1).
  Until then, after each batch the script pauses and prints "Save the HAR in Network Logger, clear
  the log, press Enter". This keeps each file at a manageable size and means a crash costs at most
  one batch. Progress is saved before the pause.
- **Keeping media out of the HAR:**
  - If Network Logger can filter by type, exclude image, media and font.
  - In any case, set `media.autoplay.default = 5` (block all autoplay) in `about:config` for this
    profile, so profile grids and reels do not stream video.
  - Ingest already discards media with its prefilter, but it still has to stream through the file.
- **Window:** keep the window visible, not minimized. Instagram and Firefox slow down background
  tabs, and the list loads only when it is in view.

## 6. Code layout

```
src/har_analyzer/browse/
    __init__.py
    driver.py     connect to the running Firefox (Service args --connect-existing/--marionette-port),
                  open the automation tab, reconnect if needed
    page.py       Instagram page object: page-state check (4.1), header counts, list links,
                  dialog / scroll container / row links, close; all texts in one {de, en} table
    lists.py      scroll loop and stop rules (4.2); a pure state machine fed by
                  "rows seen / spinner / end marker" snapshots, so it can be unit tested
    runner.py     target loop, pacing, batches, stop on blocking states, progress file
    progress.py   data/browse_progress.json: user_id → {status, followers_seen, following_seen,
                  stop reasons, visited_at}
cli.py            new command:  har-analyzer browse [--targets data/targets.json]
                  [--followers 100] [--following 100] [--limit N] [--allow-sleep]
                  [--max-profiles 150] [--marionette-port 2828] [--dry-run]
pyproject.toml    optional dependency group  automation = ["selenium>=4.20"]
```

- `--dry-run` opens profiles and reports page state and counts, but does not open any lists.
- **Target selection:**
  - `targets` currently picks users with `profile_fetched = 0`. A user whose profile was fetched
    but whose follow lists never were would be left out.
  - Add `targets --need follows`: select users without `follows` rows from the `followers_list` /
    `following_list` sources, with the same score order.
  - Users fetched in the meantime drop out after `run-all` + `targets`, as now.
  - `browse_progress.json` only prevents repeats inside a series of runs.

### Tests

- Unit:
  - count parsing (`"1.234"`, `"12,3 Tsd."`, `"1,2 Mio."`, `"987"`, title attribute)
  - the stop-rule state machine with scripted snapshot sequences (reaches target, small list,
    suggestions marker, stall, caps)
  - page-state classification on small saved HTML snippets
  - progress file resume
- No automated browser tests. Phase 0 and phase 2 are manual runs.

## 7. Phases

| Phase | Content | Done when |
|---|---|---|
| 0 – spike (manual + small script) | Start with `-marionette`, connect, open 3 profiles (small, medium, >100k followers, one private). Confirm Network Logger records the automation tab with response bodies. Check `navigator.webdriver`. Answer the questions in 4.3. Measure HAR size with autoplay off. | Selectors and stop signals confirmed; HAR of the spike ingests and gives `follows` rows |
| 1 – implementation | `browse` package, CLI, `targets --need follows`, unit tests, README section | tests pass, `--dry-run` works on 5 targets |
| 2 – trial run | 20 profiles, 1 batch; check stop reasons and `run-all` results (followers/following per profile ≈ min(100, count)) | numbers match, no blocks |
| 3 – normal use | batches of 20, at most ~150 profiles per day | — |

**Fallback if Instagram reacts to `navigator.webdriver`** (login checks or blocks during phase 0
or 2): the same flow as a small temporary WebExtension, loaded through `about:debugging`. A
background script steps through `targets.json` with `tabs.update`, and a content script clicks
and scrolls. No WebDriver is involved, so `navigator.webdriver` stays false. The stop rules and
the page object carry over almost unchanged, since they are DOM logic.

## 8. Open questions

1. Can Network Logger save automatically or on a schedule, or exclude media types? If not, the
   batch pause with a manual save stays.
2. Does Network Logger record all tabs, or only the tab or window it was started in? This decides
   whether the automation tab needs to be opened before starting the logger.
3. Should the old console collector's "Open 100 tabs" button be removed once this works? The
   direct-API collector itself can stay as a faster fallback.

## 9. Risks

Automated browsing goes against Instagram's terms of use and can get the account restricted. The
pacing above is cautious, but it does not guarantee anything. Use small runs, stop on the first
block, and prefer an account you can afford to lose.
