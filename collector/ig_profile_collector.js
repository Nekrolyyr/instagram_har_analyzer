/*
 * Instagram profile collector for har-analyzer.
 *
 * Paste this whole file into the DevTools console of a logged-in https://www.instagram.com/ tab
 * (Firefox Developer Edition, F12 → Console). A small panel appears in the top right corner:
 *   1. file picker – pick data/targets.json (written by `har-analyzer targets`)
 *   2. "Test 1"    – fetch only the first open target (no waiting)
 *   3. "Start"     – work through the targets in score order
 *   4. "Save HAR"  – download what has been collected so far (also done automatically)
 * Move the downloaded *_USER-collector.har files into source/ and run `har-analyzer run-all`.
 *
 * The requests are same-origin fetch() calls from this tab, so the browser adds the session
 * cookies. The written HAR contains only what the analyzer reads: URL, friendly name, doc_id,
 * variables, the ds_user_id cookie (viewer detection) and the response – no session tokens.
 */
(() => {
  "use strict";

  if (window.__igpc) {
    console.warn("[collector] already loaded – reload the page to start over");
    return;
  }
  if (location.hostname !== "www.instagram.com") {
    alert("Run the collector in a https://www.instagram.com/ tab.");
    return;
  }

  const DONE_KEY = "har_analyzer_collector_done";
  const STOP_REASONS = {
    user: "Stopped by user",
    rate_limit: "Rate limit (HTTP 429 / 'Please wait a few minutes')",
    checkpoint: "Checkpoint / challenge – open Instagram manually and resolve it",
    logged_out: "Logged out – log in again and reload the collector",
    auth: "Session tokens rejected even after a refresh",
  };

  const state = {
    config: null,          // parsed targets.json
    session: null,         // request parameters taken from the page
    entries: [],           // HAR entries not yet saved
    pendingDone: [],       // user ids whose data is in `entries`
    done: loadDone(),      // user ids already saved in an earlier chunk
    running: false,
    paused: false,
    stopRequested: false,
    req: 0,
    stats: { users: 0, requests: 0, errors: 0, saved: 0 },
  };
  window.__igpc = state;

  // ------------------------------------------------------------------ utilities

  const sleepUntil = async (ms, label) => {
    const end = Date.now() + ms;
    while (Date.now() < end) {
      if (state.stopRequested) return;
      if (!state.paused) setStatus(`${label} – ${Math.ceil((end - Date.now()) / 1000)} s`);
      await new Promise((r) => setTimeout(r, 500));
      while (state.paused && !state.stopRequested) await new Promise((r) => setTimeout(r, 500));
    }
  };
  const randomIn = ([lo, hi]) => Math.round(lo + Math.random() * (hi - lo));
  const cookie = (name) => {
    const m = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));
    return m ? decodeURIComponent(m[1]) : null;
  };
  const harTimestamp = () => new Date().toISOString().slice(0, 19).replace(/:/g, "-");

  function loadDone() {
    try {
      return new Set(JSON.parse(localStorage.getItem(DONE_KEY) || "[]"));
    } catch (e) {
      return new Set();
    }
  }

  function storeDone() {
    try {
      localStorage.setItem(DONE_KEY, JSON.stringify([...state.done]));
    } catch (e) {
      console.warn("[collector] could not store progress", e);
    }
  }

  // Replace placeholder strings ("{user_id}", "{username}", "{after}") in template variables.
  function substitute(value, values) {
    if (typeof value === "string" && Object.prototype.hasOwnProperty.call(values, value)) return values[value];
    if (Array.isArray(value)) return value.map((v) => substitute(v, values));
    if (value && typeof value === "object") {
      const out = {};
      for (const [k, v] of Object.entries(value)) out[k] = substitute(v, values);
      return out;
    }
    return value;
  }

  // Instagram prefixes some responses with "for (;;);" and may stream NDJSON chunks.
  function parseBody(text) {
    const clean = text.replace(/^for \(;;\);/, "").trim();
    try {
      return JSON.parse(clean);
    } catch (e) {
      try {
        return JSON.parse(clean.split("\n")[0]);
      } catch (e2) {
        return null;
      }
    }
  }

  // ------------------------------------------------------------------ session parameters

  const first = (html, re) => {
    const m = html.match(re);
    return m ? m[1] : null;
  };

  function sessionFromHtml(html) {
    const s = {
      fb_dtsg: first(html, /"DTSGInitialData",\[\],\{"token":"([^"]+)"/),
      lsd: first(html, /"LSD",\[\],\{"token":"([^"]+)"/),
      av: first(html, /"NON_FACEBOOK_USER_ID":"(\d+)"/),
      __hs: first(html, /"haste_session":"([^"]+)"/),
      __rev: first(html, /"client_revision":(\d+)/) || first(html, /"server_revision":(\d+)/),
      __hsi: first(html, /"hsi":"(\d+)"/),
      __comet_req: first(html, /"comet_env":(\d+)/),
      __ccg: first(html, /"connectionClass":"(\w+)"/),
      __spin_r: first(html, /"__spin_r":(\d+)/),
      __spin_b: first(html, /"__spin_b":"(\w+)"/),
      __spin_t: first(html, /"__spin_t":(\d+)/),
      app_id: first(html, /"X-IG-App-ID":"(\d+)"/),
      bloks_version: first(html, /"versioningID":"(\w+)"/),
    };
    return s.fb_dtsg && s.lsd ? s : null;
  }

  function sessionFromPage() {
    const fromHtml = sessionFromHtml(document.documentElement.innerHTML);
    // The page's module system holds the current tokens (they rotate); prefer them if available.
    try {
      const req = window.require;
      if (typeof req === "function") {
        const dtsg = req("DTSGInitialData");
        const lsd = req("LSD");
        if (dtsg && dtsg.token && lsd && lsd.token) {
          return { ...(fromHtml || {}), fb_dtsg: dtsg.token, lsd: lsd.token, from: "page modules" };
        }
      }
    } catch (e) {
      /* module system not reachable – use the HTML values */
    }
    return fromHtml ? { ...fromHtml, from: "page html" } : null;
  }

  async function refreshSession() {
    const resp = await fetch("https://www.instagram.com/", { credentials: "include" });
    if (/\/accounts\/login/.test(resp.url)) throw stop("logged_out");
    if (/\/challenge/.test(resp.url)) throw stop("checkpoint");
    const s = sessionFromHtml(await resp.text());
    if (!s) throw stop("auth");
    state.session = { ...(state.session || {}), ...s, from: "refreshed html" };
    log(`session refreshed (${state.session.from})`);
  }

  function jazoest(dtsg) {
    let sum = 0;
    for (let i = 0; i < dtsg.length; i++) sum += dtsg.charCodeAt(i);
    return "2" + sum;
  }

  // ------------------------------------------------------------------ requests

  class Stop extends Error {}
  const stop = (reason) => new Stop(reason);

  function formBody(query, variables) {
    const s = state.session;
    state.req += 1;
    const params = {
      av: s.av,
      __d: "www",
      __user: "0",
      __a: "1",
      __req: state.req.toString(36),
      __hs: s.__hs,
      dpr: String(Math.round(window.devicePixelRatio || 1)),
      __ccg: s.__ccg || "EXCELLENT",
      __rev: s.__rev,
      __hsi: s.__hsi,
      __comet_req: s.__comet_req || "7",
      fb_dtsg: s.fb_dtsg,
      jazoest: jazoest(s.fb_dtsg),
      lsd: s.lsd,
      __spin_r: s.__spin_r,
      __spin_b: s.__spin_b,
      __spin_t: s.__spin_t,
      fb_api_caller_class: "RelayModern",
      fb_api_req_friendly_name: query.friendly_name,
      server_timestamps: "true",
      variables: JSON.stringify(variables),
      doc_id: query.doc_id,
    };
    const body = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined) body.append(k, v);
    return body;
  }

  // Only the parameters the analyzer reads end up in the HAR file.
  function harPostText(query, variables) {
    return new URLSearchParams({
      fb_api_caller_class: "RelayModern",
      fb_api_req_friendly_name: query.friendly_name,
      server_timestamps: "true",
      variables: JSON.stringify(variables),
      doc_id: query.doc_id,
    }).toString();
  }

  function recordEntry(url, query, variables, started, elapsed, resp, text) {
    const postText = harPostText(query, variables);
    state.entries.push({
      startedDateTime: started.toISOString(),
      time: elapsed,
      request: {
        method: "POST",
        url,
        httpVersion: "HTTP/2",
        headers: [{ name: "X-FB-Friendly-Name", value: query.friendly_name }],
        cookies: [{ name: "ds_user_id", value: cookie("ds_user_id") || "" }],
        queryString: [],
        postData: { mimeType: "application/x-www-form-urlencoded", text: postText },
        headersSize: -1,
        bodySize: postText.length,
      },
      response: {
        status: resp.status,
        statusText: resp.statusText,
        httpVersion: "HTTP/2",
        headers: [],
        cookies: [],
        content: {
          size: text.length,
          mimeType: (resp.headers.get("content-type") || "text/javascript").split(";")[0],
          text,
        },
        redirectURL: "",
        headersSize: -1,
        bodySize: text.length,
      },
      cache: {},
      timings: { send: 0, wait: elapsed, receive: 0 },
    });
  }

  // Classify a response: "ok", "retry_auth", "retry_server", or throw a Stop.
  function verdict(resp, text, body) {
    if (/\/accounts\/login/.test(resp.url)) throw stop("logged_out");
    if (/\/challenge/.test(resp.url)) throw stop("checkpoint");
    if (resp.status === 429) throw stop("rate_limit");
    const head = text.slice(0, 2000);
    if (/Please wait a few minutes|"spam":true/i.test(head)) throw stop("rate_limit");
    if (/checkpoint_required|challenge_required|"checkpoint_url"/.test(head)) throw stop("checkpoint");
    if (/"require_login":true|login_required/.test(head)) throw stop("logged_out");
    if (resp.status >= 500) return "retry_server";
    if (resp.status === 401 || resp.status === 403) return "retry_auth";
    // 1357001 = not logged in, 1357004 / 1357005 = invalid or expired fb_dtsg / lsd
    const errors = (body && (body.errors || (body.error ? [body] : []))) || [];
    const codes = errors.map((e) => Number(e.code || e.error)).filter(Boolean);
    if (codes.some((c) => [1357001, 1357004, 1357005].includes(c))) return "retry_auth";
    return "ok";
  }

  async function call(key, values) {
    const query = state.config.queries[key];
    const variables = substitute(query.variables, values);
    const url = "https://www.instagram.com" + query.path;
    let authRetried = false;
    for (let attempt = 0; attempt < 4; attempt++) {
      if (state.stopRequested) throw stop("user");
      const headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "X-FB-Friendly-Name": query.friendly_name,
        "X-CSRFToken": cookie("csrftoken") || "",
        "X-IG-App-ID": state.session.app_id || state.config.options.app_id,
        "X-FB-LSD": state.session.lsd,
        "X-ASBD-ID": state.config.options.asbd_id,
        ...(query.headers || {}),
      };
      if (headers["X-Root-Field-Name"] && state.session.bloks_version) {
        headers["X-BLOKS-VERSION-ID"] = state.session.bloks_version;
      }
      const started = new Date();
      const resp = await fetch(url, { method: "POST", credentials: "include", headers, body: formBody(query, variables) });
      const text = await resp.text();
      const elapsed = Date.now() - started.getTime();
      state.stats.requests += 1;
      const body = parseBody(text);
      const v = verdict(resp, text, body);
      if (v === "ok") {
        recordEntry(url, query, variables, started, elapsed, resp, text);
        if (!body || body.errors) {
          state.stats.errors += 1;
          log(`${query.friendly_name}: response with errors – ${text.slice(0, 200)}`);
        }
        return body;
      }
      if (v === "retry_auth") {
        if (authRetried) throw stop("auth");
        authRetried = true;
        log(`${query.friendly_name}: HTTP ${resp.status}, refreshing session tokens`);
        await refreshSession();
        continue;
      }
      const wait = 30000 * 2 ** attempt;
      log(`${query.friendly_name}: HTTP ${resp.status}, retrying in ${wait / 1000} s`);
      await sleepUntil(wait, "server error, waiting");
    }
    state.stats.errors += 1;
    return null;
  }

  // ------------------------------------------------------------------ per user

  async function collectUser(target) {
    const options = state.config.options;
    const profile = await call("profile", { "{user_id}": target.user_id });
    const user = profile && profile.data && profile.data.user;
    if (!user) return "no profile returned (deleted, blocked or unavailable)";
    const username = user.username || target.username;
    const following = user.friendship_status && user.friendship_status.following;
    if (!(options.posts_pages > 0)) return "profile";
    if (user.is_private && !following) return "profile (private)";
    if (user.media_count === 0) return "profile (no posts)";

    let page = await call("posts", { "{username}": username });
    let pages = 1;
    while (pages < options.posts_pages) {
      const conn = page && page.data && page.data.xdt_api__v1__feed__user_timeline_graphql_connection;
      const info = conn && conn.page_info;
      if (!info || !info.has_next_page || !info.end_cursor) break;
      await sleepUntil(randomIn(options.page_delay_ms), `@${username}: next posts page`);
      if (state.stopRequested) break;
      page = await call("posts_next", { "{username}": username, "{after}": info.end_cursor });
      pages += 1;
    }
    return `profile + ${pages} posts page(s)`;
  }

  function openTargets() {
    return state.config.targets.filter((t) => !state.done.has(t.user_id) && !state.pendingDone.includes(t.user_id));
  }

  async function run(limit) {
    if (state.running) return;
    if (!state.config) return alert("Pick data/targets.json first.");
    state.running = true;
    state.stopRequested = false;
    state.paused = false;
    updateButtons();
    const options = state.config.options;
    const queue = openTargets().slice(0, limit || undefined);
    let sinceBatch = 0;
    try {
      state.session = state.session || sessionFromPage();
      if (!state.session) await refreshSession();
      log(`session parameters from ${state.session.from}; ${queue.length} targets queued`);
      for (let i = 0; i < queue.length; i++) {
        const target = queue[i];
        setStatus(`${i + 1}/${queue.length}: @${target.username} (score ${target.score})`);
        const result = await collectUser(target);
        state.pendingDone.push(target.user_id);
        state.stats.users += 1;
        log(`@${target.username}: ${result}`);
        updateStats();
        if (i === queue.length - 1 || state.stopRequested) break;
        sinceBatch += 1;
        if (sinceBatch >= options.batch_size) {
          saveHar();
          sinceBatch = 0;
          await sleepUntil(randomIn(options.batch_pause_ms), "batch break");
        } else {
          await sleepUntil(randomIn(options.delay_ms), "waiting");
        }
        if (state.stopRequested) break;
      }
      setStatus(state.stopRequested ? "stopped" : "done");
    } catch (e) {
      if (e instanceof Stop) {
        const reason = STOP_REASONS[e.message] || e.message;
        setStatus(`STOPPED: ${reason}`);
        log(`stopped: ${reason}`);
        if (e.message !== "user") alert(`Collector stopped: ${reason}`);
      } else {
        setStatus(`ERROR: ${e.message}`);
        console.error("[collector]", e);
      }
    } finally {
      saveHar();
      state.running = false;
      updateButtons();
    }
  }

  // ------------------------------------------------------------------ HAR file

  function saveHar() {
    if (!state.entries.length) return;
    const har = {
      log: {
        version: "1.2",
        creator: { name: "har-analyzer-collector", version: "1" },
        pages: [],
        entries: state.entries,
      },
    };
    const blob = new Blob([JSON.stringify(har)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `network-log-${harTimestamp()}_USER-collector.har`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    const href = a.href;
    setTimeout(() => URL.revokeObjectURL(href), 60000);
    log(`saved ${a.download} (${state.entries.length} requests, ${state.pendingDone.length} users)`);
    for (const id of state.pendingDone) state.done.add(id);
    storeDone();
    state.stats.saved += state.pendingDone.length;
    state.entries = [];
    state.pendingDone = [];
    updateStats();
  }

  window.addEventListener("beforeunload", (e) => {
    if (state.entries.length) {
      e.preventDefault();
      e.returnValue = "";
    }
  });

  // ------------------------------------------------------------------ panel

  const ui = {};

  function el(tag, style, text) {
    const node = document.createElement(tag);
    if (style) node.style.cssText = style;
    if (text) node.textContent = text;
    return node;
  }

  function button(label, onClick) {
    const b = el("button", "margin:2px;padding:3px 8px;font:12px sans-serif;cursor:pointer", label);
    b.addEventListener("click", onClick);
    return b;
  }

  function setStatus(text) {
    ui.status.textContent = text;
  }

  function log(text) {
    console.log("[collector]", text);
    ui.log.textContent = (`${new Date().toLocaleTimeString()} ${text}\n` + ui.log.textContent).slice(0, 8000);
  }

  function updateStats() {
    const total = state.config ? state.config.targets.length : 0;
    const open = state.config ? openTargets().length : 0;
    const s = state.stats;
    ui.stats.textContent =
      `targets ${total} · open ${open} · this run ${s.users} users / ${s.requests} requests / ` +
      `${s.errors} errors · unsaved ${state.pendingDone.length} · saved ${s.saved}`;
  }

  function showDelay() {
    const d = state.config && state.config.options.delay_ms;
    ui.delay.value = d ? (d[0] === d[1] ? String(d[0]) : `${d[0]}-${d[1]}`) : "";
  }

  function updateButtons() {
    ui.start.disabled = ui.test.disabled = state.running;
    ui.pause.disabled = ui.stop.disabled = !state.running;
    ui.pause.textContent = state.paused ? "Resume" : "Pause";
  }

  function buildPanel() {
    const panel = el("div",
      "position:fixed;top:8px;right:8px;z-index:2147483647;width:420px;background:#fff;color:#111;" +
      "border:1px solid #888;border-radius:6px;padding:8px;font:12px sans-serif;box-shadow:0 2px 8px #0005");
    panel.appendChild(el("div", "font-weight:bold;margin-bottom:4px", "har-analyzer profile collector"));

    const file = el("input");
    file.type = "file";
    file.accept = ".json,application/json";
    file.addEventListener("change", async () => {
      const f = file.files[0];
      if (!f) return;
      try {
        const config = JSON.parse(await f.text());
        if (!config.queries || !Array.isArray(config.targets)) throw new Error("not a targets.json");
        state.config = config;
        showDelay();
        log(`loaded ${config.targets.length} targets (generated ${config.generated_at})`);
        const viewer = cookie("ds_user_id");
        if (config.viewer_ids && config.viewer_ids.length && !config.viewer_ids.includes(viewer)) {
          log(`note: logged in as ${viewer}, earlier captures used ${config.viewer_ids.join(", ")}`);
        }
      } catch (e) {
        state.config = null;
        alert("Could not read targets.json: " + e.message);
      }
      updateStats();
    });
    panel.appendChild(file);

    const row = el("div", "margin-top:4px");
    ui.test = button("Test 1", () => run(1));
    ui.start = button("Start", () => run(0));
    ui.pause = button("Pause", () => {
      state.paused = !state.paused;
      setStatus(state.paused ? "paused" : "resumed");
      updateButtons();
    });
    ui.stop = button("Stop", () => {
      state.stopRequested = true;
      state.paused = false;
    });
    const save = button("Save HAR", saveHar);
    const reset = button("Reset progress", () => {
      if (!confirm("Forget which targets were already collected in this browser?")) return;
      state.done = new Set();
      storeDone();
      updateStats();
    });
    const close = button("×", () => {
      if (state.running) return alert("Stop the collector first.");
      saveHar();
      panel.remove();
      delete window.__igpc;
    });
    [ui.test, ui.start, ui.pause, ui.stop, save, reset, close].forEach((b) => row.appendChild(b));
    panel.appendChild(row);

    const delayRow = el("div", "margin-top:4px", "pause between users (ms): ");
    ui.delay = el("input", "width:110px;font:12px monospace");
    ui.delay.placeholder = "500 or 500-2000";
    ui.delay.title = "fixed pause or a random range; applies from the next user on";
    ui.delay.addEventListener("change", () => {
      const m = ui.delay.value.trim().match(/^(\d+)(?:\s*-\s*(\d+))?$/);
      if (!m || !state.config) {
        showDelay();
        return;
      }
      const low = Number(m[1]);
      const high = m[2] === undefined ? low : Math.max(low, Number(m[2]));
      state.config.options.delay_ms = [low, high];
      log(`pause between users set to ${low === high ? low : low + "-" + high} ms`);
      showDelay();
    });
    delayRow.appendChild(ui.delay);
    panel.appendChild(delayRow);

    ui.status = el("div", "margin-top:4px;font-weight:bold", "pick data/targets.json");
    ui.stats = el("div", "margin-top:2px;color:#444");
    ui.log = el("pre", "margin:4px 0 0;max-height:180px;overflow:auto;white-space:pre-wrap;font:11px monospace;background:#f4f4f4;padding:4px");
    panel.append(ui.status, ui.stats, ui.log);
    document.body.appendChild(panel);
    updateButtons();
    updateStats();
  }

  buildPanel();
  log(`ready – ${state.done.size} targets already collected in this browser`);
})();
