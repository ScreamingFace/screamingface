/* ScreamingFace Leaderboard Portal — shared utilities + index page.
 *
 * One global namespace, no modules/build tooling. `main.js` owns generic
 * fetching/formatting/DOM/badge/deep-link helpers (the "port" that
 * `benchmark.js` and `spec.js` depend on) plus the index-page rendering.
 *
 * Security posture: every value that originates from the API is community
 * submitted and therefore untrusted. It is written to the DOM exclusively via
 * textContent / createTextNode and attribute setters — never innerHTML — so a
 * malicious spec_id / url4_expression / submitter cannot inject markup.
 */
window.ScorePortal = (function () {
  "use strict";

  var EM_DASH = "—";
  var PORTAL_LOCALE = "en-US";

  /* ---- API base resolution -------------------------------------------- */
  // 1. Explicit override for local smoke tests or alternate deployments.
  // 2. Same-origin when served by the scoreboard app.
  // 3. Local dev fallback for file:// usage.
  function getApiBase() {
    if (window.SCOREBOARD_API_BASE) {
      return String(window.SCOREBOARD_API_BASE).replace(/\/$/, "");
    }
    if (window.location.protocol === "http:" || window.location.protocol === "https:") {
      return window.location.origin;
    }
    return "http://localhost:9106";
  }

  /* ---- fetch ----------------------------------------------------------- */
  // Throws an Error carrying `.status` (0 for network/parse failures) so each
  // page can map it to a specific user-facing message.
  var initialData;
  function hasInitialData(path) {
    // An explicit alternate API must not be mixed with data from the page's origin.
    if (window.SCOREBOARD_API_BASE) return false;
    if (initialData === undefined) {
      var node = document.getElementById("portal-data");
      try { initialData = node ? JSON.parse(node.textContent) : null; }
      catch (_) { initialData = null; }
    }
    return !!initialData && Object.prototype.hasOwnProperty.call(initialData, path);
  }

  function fetchJson(path) {
    if (hasInitialData(path)) {
      var data = initialData[path];
      delete initialData[path];
      return Promise.resolve(data);
    }
    var url = getApiBase() + path;
    return fetch(url, { headers: { Accept: "application/json" } }).then(
      function (response) {
        if (!response.ok) {
          var err = new Error("Request failed with status " + response.status);
          err.status = response.status;
          return response
            .text()
            .catch(function () { return ""; })
            .then(function (body) {
              err.body = body;
              throw err;
            });
        }
        return response.text().then(function (body) {
          if (!body) return null;
          try {
            return JSON.parse(body);
          } catch (e) {
            var perr = new Error("Invalid JSON response");
            perr.status = 0;
            throw perr;
          }
        });
      },
      function (networkErr) {
        var err = new Error(networkErr && networkErr.message ? networkErr.message : "Network error");
        err.status = 0;
        throw err;
      }
    );
  }

  /* ---- board addresses ------------------------------------------------- */
  // board-url.js owns both forms of a board address. Where it is absent the page still works
  // at the older benchmark.html?id=<id> form.
  var BoardUrl = window.SFBoardUrl || null;
  function boardId() {
    return BoardUrl ? BoardUrl.idFromLocation(window.location) : getParam("id");
  }
  function boardHref(id) {
    return BoardUrl ? BoardUrl.boardHref(id, window.location) : "benchmark.html?id=" + encodeURIComponent(id);
  }
  // True at /benchmarks/<id>/, where the server has already described the board in the head.
  function atBoardAddress() {
    return !!(BoardUrl && window.location && BoardUrl.idFromPath(window.location.pathname));
  }
  // A link to another portal page that still resolves from /benchmarks/<id>/.
  function pageHref(file) {
    return BoardUrl ? BoardUrl.pageHref(file, window.location) : file;
  }

  /* ---- query params ---------------------------------------------------- */
  function getParam(name) {
    return new URLSearchParams(window.location.search).get(name);
  }
  function requireParam(name) {
    var value = getParam(name);
    if (value === null || value === "") {
      var err = new Error("Missing required query parameter: " + name);
      err.missingParam = name;
      throw err;
    }
    return value;
  }

  /* ---- DOM helpers ----------------------------------------------------- */
  function clear(node) {
    if (!node) return;
    while (node.firstChild) node.removeChild(node.firstChild);
  }
  // Create an element with an optional class and text content (text only).
  function el(tag, className, textValue) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (textValue !== undefined && textValue !== null) {
      node.textContent = String(textValue);
    }
    return node;
  }
  function link(className, href, label) {
    var a = document.createElement("a");
    if (className) a.className = className;
    a.setAttribute("href", href);
    a.textContent = String(label);
    return a;
  }
  // Returns a normalized http(s) URL string, or null for anything else.
  // Untrusted, API-provided absolute URLs (e.g. a benchmark's dataset_url) must
  // pass through this before becoming an anchor href, so a javascript:, data:,
  // or vbscript: URL can never be made clickable. Our own links are relative
  // (…html?…, "/") and do not use this — only externally-sourced absolute
  // URLs do.
  //
  // The value must already be an ABSOLUTE http(s) URL — no base is passed to `new URL`.
  // Resolving against `window.location.href` turned a bare domain ("alice.example") or even a
  // bare number (42) into a working-looking link on our own origin instead of null. A stored row
  // can hold exactly that kind of junk. Userinfo (`https://trusted.example@evil.test/`) is
  // rejected too: unparsed, that reads as a link to `trusted.example` but navigates to
  // `evil.test`.
  function httpUrlOrNull(value) {
    if (typeof value !== "string" || value === "") return null;
    var u;
    try {
      u = new URL(value);
    } catch (e) {
      return null;
    }
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    if (u.username !== "" || u.password !== "") return null;
    return u.href;
  }

  // The link to the paper behind a score, or null when there is nothing safe
  // to link. `paper_url` is submitter-supplied, so it goes through `httpUrlOrNull` like every
  // other external URL; the API refuses non-http(s) on write, but this must not depend on that.
  function paperLink(value) {
    var href = httpUrlOrNull(value);
    if (href === null) return null;
    var a = link(null, href, href);
    a.setAttribute("rel", "noopener noreferrer nofollow");
    return a;
  }

  /* ---- status / loading / error / empty -------------------------------- */
  // A status region is a single element that toggles between loading/error/
  // empty states. Passing kind === null hides it (data is ready to show).
  function setStatus(node, kind, message) {
    if (!node) return;
    if (kind === null) {
      node.hidden = true;
      node.className = "state";
      node.textContent = "";
      return;
    }
    node.hidden = false;
    node.className = "state state-" + kind;
    node.textContent = message;
    node.setAttribute("role", kind === "error" ? "alert" : "status");
  }
  function showLoading(node, message) { setStatus(node, "loading", message || "Loading…"); }
  function showError(node, message) { setStatus(node, "error", message || "Something went wrong."); }
  function showEmpty(node, message) { setStatus(node, "empty", message || "Nothing here yet."); }

  // Translate a fetch error into a page-appropriate message.
  function describeError(err, opts) {
    opts = opts || {};
    if (err && err.missingParam) return opts.missingParam || ("Missing “" + err.missingParam + "”.");
    if (err && err.status === 404) return opts.notFound || "Not found.";
    return opts.generic || "Could not load — try again later.";
  }

  /* ---- formatters ------------------------------------------------------ */
  function formatPercent(value) {
    if (typeof value !== "number" || isNaN(value)) return EM_DASH;
    return (value * 100).toFixed(1) + "%";
  }
  // A benchmark score is benchmark-native: fractional for
  // DRACO, negative for HealthBench — so it renders as a plain number, never as a
  // percentage. formatPercent stays for genuine shares (e.g. the frontier's
  // open_share); do not point it at a score again.
  // Up to 6 significant digits, mirroring the SDK's score formatter so a tester
  // sees the same figure in the notebook report, the submit receipt, the board
  // widget and this portal.
  function formatScore(value) {
    if (typeof value !== "number" || isNaN(value)) return EM_DASH;
    return String(parseFloat(value.toPrecision(6)));
  }
  function formatQuestions(total) {
    if (typeof total !== "number" || isNaN(total)) return EM_DASH;
    return total.toLocaleString(PORTAL_LOCALE);
  }
  function formatDate(value, dateOnly) {
    if (!value) return EM_DASH;
    var d = new Date(value);
    if (isNaN(d.getTime())) return EM_DASH;
    var options = { year: "numeric", month: "short", day: "numeric" };
    if (!dateOnly) {
      options.hour = "2-digit";
      options.minute = "2-digit";
    }
    return d.toLocaleString(PORTAL_LOCALE, options);
  }
  function formatTimestamp(value) {
    if (!value) return EM_DASH;
    var d = new Date(value);
    if (isNaN(d.getTime())) return EM_DASH;
    return d.toLocaleString(PORTAL_LOCALE, {
      year: "numeric", month: "short", day: "numeric",
      hour: "2-digit", minute: "2-digit", timeZoneName: "shortOffset",
    });
  }
  // One page-level tooltip avoids clipping inside the horizontally scrolling table.
  var dateTooltip = null;
  var dateTooltipTarget = null;
  function hideDateTooltip() {
    if (dateTooltip) dateTooltip.hidden = true;
    if (dateTooltipTarget) dateTooltipTarget.removeAttribute("aria-describedby");
    dateTooltipTarget = null;
  }
  function positionDateTooltip() {
    var rect = dateTooltipTarget.getBoundingClientRect();
    var width = dateTooltip.offsetWidth, height = dateTooltip.offsetHeight;
    dateTooltip.style.left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)) + "px";
    // Touch the trigger so the pointer can move onto the tooltip without crossing a gap.
    var top = rect.top >= height + 8 ? rect.top - height + 1 : rect.bottom - 1;
    dateTooltip.style.top = Math.max(8, Math.min(top, window.innerHeight - height - 8)) + "px";
  }
  function handleDateTooltipScroll() {
    // Tab can scroll the date into view after focus has already opened its tooltip.
    if (dateTooltipTarget && dateTooltipTarget === document.activeElement) positionDateTooltip();
    else hideDateTooltip();
  }
  function showDateTooltip(target) {
    if (!dateTooltip) {
      dateTooltip = el("div", "added-date-tooltip");
      dateTooltip.id = "added-date-tooltip";
      dateTooltip.setAttribute("role", "tooltip");
      document.body.appendChild(dateTooltip);
      dateTooltip.addEventListener("pointerleave", function (event) {
        if (dateTooltipTarget !== document.activeElement && event.relatedTarget !== dateTooltipTarget) hideDateTooltip();
      });
      document.addEventListener("keydown", function (event) {
        if (event.key === "Escape") hideDateTooltip();
      });
      document.addEventListener("pointerdown", function (event) {
        if (dateTooltipTarget && !dateTooltipTarget.contains(event.target) && !dateTooltip.contains(event.target)) hideDateTooltip();
      });
      window.addEventListener("scroll", handleDateTooltipScroll, true);
      window.addEventListener("resize", hideDateTooltip);
    }
    hideDateTooltip();
    dateTooltipTarget = target;
    dateTooltip.textContent = target.getAttribute("data-timestamp");
    dateTooltip.hidden = false;
    target.setAttribute("aria-describedby", dateTooltip.id);
    positionDateTooltip();
  }
  function createAddedDateCell(value, prefix) {
    var label = formatDate(value, true);
    var cell = el("td", "added-date");
    if (label === EM_DASH) {
      cell.textContent = EM_DASH;
      return cell;
    }
    var date = el("time", "added-date__value", label);
    date.setAttribute("datetime", new Date(value).toISOString());
    date.setAttribute("data-timestamp", (prefix || "") + formatTimestamp(value));
    date.tabIndex = 0;
    date.addEventListener("pointerenter", function () { showDateTooltip(date); });
    date.addEventListener("focus", function () { showDateTooltip(date); });
    date.addEventListener("click", function () { showDateTooltip(date); });
    date.addEventListener("blur", hideDateTooltip);
    date.addEventListener("pointerleave", function (event) {
      if (document.activeElement !== date && (!dateTooltip || !dateTooltip.contains(event.relatedTarget))) hideDateTooltip();
    });
    cell.appendChild(date);
    return cell;
  }
  function formatProviders(list) {
    if (!Array.isArray(list) || list.length === 0) return EM_DASH;
    return list.join(", ");
  }
  // Privacy note: a null submitter renders as an em dash. Never "Anonymous" —
  // let the absence speak for itself.
  function formatSubmitter(value) {
    if (value === null || value === undefined || value === "") return EM_DASH;
    return String(value);
  }
  // `authors_metadata` is keyed by the SAME published name `values` carries (the
  // store masks both the same way), so a plain lookup by author string pairs each name with its
  // entry. An author with a safe http(s) `website` renders as a link, labelled with `full_name`
  // when the submitter gave one and the published name otherwise; everyone else renders as
  // plain text, exactly as before. Returns a plain inline wrapper (built with `el`, like every
  // other node in this file) rather than a bare fragment, so no caller or test harness needs a
  // `document.createDocumentFragment` it never had to provide before.
  function formatAuthors(values, metadata) {
    var wrap = el("span");
    if (!Array.isArray(values) || values.length === 0) {
      wrap.appendChild(document.createTextNode(EM_DASH));
      return wrap;
    }
    metadata = metadata && typeof metadata === "object" ? metadata : {};
    values.forEach(function (value, index) {
      if (index > 0) wrap.appendChild(document.createTextNode(", "));
      var name = String(value);
      var entry = metadata[value];
      var website = entry && typeof entry === "object" ? httpUrlOrNull(entry.website) : null;
      var label =
        entry && typeof entry === "object" && typeof entry.full_name === "string" && entry.full_name
          ? entry.full_name
          : name;
      if (website === null) {
        wrap.appendChild(document.createTextNode(label));
        return;
      }
      var a = link(null, website, label);
      a.setAttribute("rel", "noopener noreferrer nofollow");
      wrap.appendChild(a);
    });
    return wrap;
  }
  function formatCredit(entry, names) {
    names = names || formatAuthors(entry.authors, entry.authors_metadata);
    // Credit may differ from the submitter; composition does not establish a person's role.
    return window.SFCompactText ? window.SFCompactText.create(names, 20, "credit list") : names;
  }
  function formatCount(value, singular, plural) {
    var count = typeof value === "number" && !isNaN(value) ? value : 0;
    return count.toLocaleString(PORTAL_LOCALE) + " " + (count === 1 ? singular : plural);
  }

  /* ---- badges & deep links -------------------------------------------- */
  // Returns a square gain-colored "verified" mark only when
  // verified_by_screamingface === true; otherwise an em dash (no badge —
  // absence means unverified).
  //
  function createVerifiedBadge(isVerified) {
    if (isVerified === true) return el("span", "badge-verified", "✓ verified");
    return document.createTextNode(EM_DASH);
  }
  // Copy-to-clipboard button that places the RAW url4_expression on the
  // clipboard — the exact string pasted into the desktop app's Eval Studio
  // "URL4 expression" field. We copy it verbatim (no encoding, no sf://run
  // wrapper): a url4 spec can contain / ( ) ! $ # : and must survive intact.
  var copyStatus = null;
  function createCopyButton(specId, expression, opts) {
    opts = opts || {};
    var label = opts.label || "Copy";
    var btn = el("button", opts.compact ? "btn ghost" : "btn", label);
    btn.type = "button";
    // `ariaLabel` and `title` let another copy action (the Reproduce button) reuse this one, with
    // the same copied/failed feedback, while naming what it copies.
    var ariaLabel = opts.ariaLabel || "Copy the URL4 expression for " + specId;
    btn.setAttribute("aria-label", ariaLabel);
    // Mount an empty live region before interaction so clipboard outcomes can be announced
    // without moving focus. Share it across all copy buttons on the page.
    if (!copyStatus && document.body) {
      copyStatus = el("span", "sr-only", "");
      copyStatus.setAttribute("role", "status");
      copyStatus.setAttribute("aria-live", "polite");
      copyStatus.setAttribute("aria-atomic", "true");
      document.body.appendChild(copyStatus);
    }
    if (opts.title) btn.title = opts.title;
    btn.addEventListener("click", function () {
      function done(ok) {
        var feedback = ok ? "copied" : "copy failed";
        btn.textContent = ok ? (opts.copiedLabel || "✓ copied") : "copy failed";
        if (opts.onResult) opts.onResult(ok, expression);
        btn.setAttribute("aria-label", feedback + ": " + ariaLabel);
        if (copyStatus) {
          // A separate update lets an identical outcome be announced on a second click too.
          copyStatus.textContent = "";
          setTimeout(function () {
            copyStatus.textContent = label + " for " + specId + ": " + feedback;
          }, 50);
        }
        setTimeout(function () {
          btn.textContent = label;
          btn.setAttribute("aria-label", ariaLabel);
        }, 1600);
      }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(expression).then(
          function () { done(true); },
          function () { done(false); }
        );
      } else {
        done(false);
      }
    });
    return btn;
  }

  /* ---- benchmark tab strip (shared by benchmark.html) ------------------ */
  // A curated shortlist leads the strip as prominent tabs; the long tail folds into one
  // "More benchmarks" dropdown so the page reads tight instead of wrapping ~65 equal-weight links
  // across eight rows. Which boards lead (and in what order) is editorial curation sourced from
  // leaderboard-logic's FEATURED_BENCHMARK_IDS — not hardcoded here; this renderer still draws
  // only what partitionFeatured hands it, catalog-driven as before.
  function renderTabStrip(container, benchmarks, activeId) {
    if (!container) return;
    clear(container);
    // Drop private boards first, exactly as the index catalogue does, so the strip and the index
    // show the same set — a private challenge board never appears as a tab or in the "More" list.
    var listed = window.SFLeaderboardLogic.listedBenchmarks(benchmarks || []);
    var split = window.SFLeaderboardLogic.partitionFeatured(listed);
    split.featured.forEach(function (b) {
      var a = link(null, boardHref(b.id), b.display_name || b.id);
      if (b.id === activeId) a.setAttribute("aria-current", "page");
      container.appendChild(a);
    });
    if (split.rest.length) {
      container.appendChild(buildMoreMenu(split.rest, listed, activeId));
    }
  }

  // The non-featured boards as a "More benchmarks" disclosure. The button sits at the end of the tab
  // strip; opening it drops an absolutely-positioned overlay (anchored under the button, lifted
  // above the page) — a search field over a single vertical, scrollable column of every rest board.
  // Each entry is a plain link, so navigation, middle-click and focus handling come for free.
  //
  // WHY the button names the active board when it is non-featured: landing on e.g. ?id=mmlu leaves
  // no featured tab marked, so the control itself must read "MMLU" rather than a bare
  // "More benchmarks", or the reader has no on-screen cue for where they are.
  //
  // Returns a fragment of [button, panel]; the panel is positioned relative to the .tabstrip
  // (see portal.css .tabstrip-more-panel). It is a disclosure, not a menu: the button carries
  // aria-expanded + aria-controls, and Escape / a click or tab away from the control closes it.
  function buildMoreMenu(rest, listed, activeId) {
    var activeBoard = null;
    rest.forEach(function (b) { if (b.id === activeId) activeBoard = b; });

    var frag = document.createDocumentFragment();
    var button = el("button", "tabstrip-more-btn",
      (activeBoard ? (activeBoard.display_name || activeBoard.id) : "More benchmarks") + " ▾");
    button.type = "button";
    button.setAttribute("aria-expanded", "false");
    button.setAttribute("aria-controls", "tabstrip-more-panel");

    var panel = el("div", "tabstrip-more-panel");
    panel.id = "tabstrip-more-panel";
    panel.hidden = true;
    var search = el("input", "tabstrip-more-search");
    search.type = "search";
    search.setAttribute("placeholder", "Search benchmarks…");
    search.setAttribute("aria-label", "Search benchmarks");
    var list = el("div", "tabstrip-more-list");
    panel.appendChild(search);
    panel.appendChild(list);

    function renderList(query) {
      clear(list);
      // WHY: featured tabs must be searchable too; blank queries retain the overflow list.
      var pool = query.trim() ? listed : rest;
      var matches = window.SFLeaderboardLogic.filterBenchmarks(pool, query);
      if (!matches.length) {
        list.appendChild(el("div", "tabstrip-more-empty", "No benchmark matches."));
        return;
      }
      matches.forEach(function (b) {
        // textContent via link(), never innerHTML — display_name is community-submitted (see header).
        var a = link("tabstrip-more-item", boardHref(b.id), b.display_name || b.id);
        if (b.id === activeId) a.setAttribute("aria-current", "page");
        list.appendChild(a);
      });
    }

    function open() {
      panel.hidden = false;
      button.setAttribute("aria-expanded", "true");
      search.value = "";
      renderList("");
      search.focus();
    }
    function close() {
      panel.hidden = true;
      button.setAttribute("aria-expanded", "false");
    }

    button.addEventListener("click", function () { if (panel.hidden) open(); else close(); });
    search.addEventListener("input", function () { renderList(search.value); });
    // Escape closes from anywhere in the control and returns focus to the button.
    function onKeydown(e) { if (e.key === "Escape" && !panel.hidden) { close(); button.focus(); } }
    button.addEventListener("keydown", onKeydown);
    // WHY: result links bubble to the panel, not to their sibling search input.
    panel.addEventListener("keydown", onKeydown);
    // Close when focus leaves the control entirely — e.g. tabbing past the last link — so the overlay
    // never lingers over the page.
    function onFocusOut(e) {
      var to = e.relatedTarget;
      if (!panel.hidden && (!to || (!button.contains(to) && !panel.contains(to)))) close();
    }
    button.addEventListener("focusout", onFocusOut);
    panel.addEventListener("focusout", onFocusOut);
    // A click outside the button and the panel also dismisses an open panel.
    document.addEventListener("click", function (e) {
      if (!panel.hidden && !button.contains(e.target) && !panel.contains(e.target)) close();
    });

    frag.appendChild(button);
    frag.appendChild(panel);
    return frag;
  }

  /* ---- ready ----------------------------------------------------------- */
  function ready(fn) {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", fn);
    } else {
      fn();
    }
  }

  /* ---- index page ------------------------------------------------------ */
  // "Subtitle" is not an explicit Benchmark field, so description is its single source here.
  function benchmarkSubtitle(b) {
    return b.description || null;
  }

  function benchmarkFacts(b) {
    var facts = el("div", "card-facts");
    if (Number.isSafeInteger(b.case_count) && b.case_count > 0) {
      facts.appendChild(el("span", "card-case-count", b.case_count.toLocaleString(PORTAL_LOCALE) +
        (b.case_count === 1 ? " case" : " cases")));
    }
    // The API assesses current scope and scale; old responses must not guess from a score.
    var assessed = b.score_status === "near_ceiling" || b.score_status === "below_90";
    var label = assessed ? (b.score_status === "near_ceiling" ? "Near ceiling" : "Below 90%") : "Not assessed";
    var verdict = el("span", "card-score-status", label);
    verdict.setAttribute("title", assessed ?
      "Based on the best reproducible score for the current revision. Near ceiling means at least 90% on a metric with a maximum of 1; below 90% means less than 90%." :
      "Requires an eligible reproducible score for the current registered revision and a supported metric with a maximum of 1.");
    facts.appendChild(verdict);
    return facts;
  }

  // Match the server card when six significant digits would cross a score label boundary.
  function cardScore(value) {
    var formatted = formatScore(value);
    if (value < 0.9 && formatted === "0.9") return "<0.9";
    if (value > 1 && formatted === "1") return ">1";
    return formatted;
  }

  // One catalogue card. The whole card is the link to the board: title + focus + up to 100
  // characters of description + best reproducible. Every value is written via textContent (el),
  // never innerHTML — display_name / focus / description are community-submitted (see file header).
  function benchmarkCard(b, board) {
    var card = document.createElement("a");
    card.className = "card";
    card.setAttribute("href", boardHref(b.id));

    // Title row: the board name with a gold open-arrow at the right — the one accent plus the
    // "open me" affordance, the way the docs cards carry their arrow.
    var head = el("div", "card-head");
    head.appendChild(el("div", "card-title", b.display_name || b.id));
    var go = el("span", "card-go", "→");
    go.setAttribute("aria-hidden", "true");
    head.appendChild(go);
    card.appendChild(head);

    // Focus: short editorial line; omitted (not em-dashed) on a card so an absent one leaves no gap.
    if (b.focus) card.appendChild(el("div", "card-focus", b.focus));
    var desc = benchmarkSubtitle(b);
    if (desc) card.appendChild(el("div", "card-desc", SFLeaderboardLogic.truncate(desc, 100)));
    var facts = benchmarkFacts(b);
    if (facts) card.appendChild(facts);

    // Best reproducible footer: formatScore, not formatPercent — scores are benchmark-native and
    // can be fractional or negative. Em dash when the board is empty or the fetch failed.
    var best = board && typeof board.best === "number" ? board.best : null;
    var bestRow = el("div", "card-best");
    bestRow.appendChild(el("span", "card-best-label", "Best reproducible"));
    bestRow.appendChild(el("span", "card-best-val mono", cardScore(best)));
    card.appendChild(bestRow);
    // Attribute only the exact score this card shows, never a stale holder.
    var holder = board && board.holder;
    if (holder && best !== null && holder.score === best) {
      var credit = el("div", "card-holder");
      credit.appendChild(el("span", "card-holder-spec", holder.spec_id));
      credit.appendChild(el("span", "", "by " + formatSubmitter(holder.submitted_by)));
      card.appendChild(credit);
    }
    return card;
  }

  function comparisonNote(row) {
    var metadata = row.metadata || {};
    var note = metadata.comparison_note;
    if (typeof note !== "string" || !note.trim()) {
      note = metadata.comparison && metadata.comparison.prompt_note;
    }
    return typeof note === "string" ? note.trim() : "";
  }

  /* ---- public surface -------------------------------------------------- */
  var api = {
    getApiBase: getApiBase,
    fetchJson: fetchJson,
    hasInitialData: hasInitialData,
    getParam: getParam,
    requireParam: requireParam,
    boardId: boardId,
    boardHref: boardHref,
    atBoardAddress: atBoardAddress,
    pageHref: pageHref,
    clear: clear,
    el: el,
    link: link,
    httpUrlOrNull: httpUrlOrNull,
    comparisonNote: comparisonNote,
    paperLink: paperLink,
    setStatus: setStatus,
    showLoading: showLoading,
    showError: showError,
    showEmpty: showEmpty,
    describeError: describeError,
    formatPercent: formatPercent,
    formatScore: formatScore,
    formatQuestions: formatQuestions,
    formatDate: formatDate,
    formatTimestamp: formatTimestamp,
    createAddedDateCell: createAddedDateCell,
    formatProviders: formatProviders,
    formatSubmitter: formatSubmitter,
    formatAuthors: formatAuthors,
    formatCredit: formatCredit,
    formatCount: formatCount,
    createVerifiedBadge: createVerifiedBadge,
    createCopyButton: createCopyButton,
    renderTabStrip: renderTabStrip,
    benchmarkCard: benchmarkCard,
    ready: ready,
    EM_DASH: EM_DASH,
  };

  return api;
})();
