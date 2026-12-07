/* public homepage activity, rendered from the catalogue's single response. */
(function () {
  "use strict";
  var P = window.ScorePortal;
  var L = window.SFLeaderboardLogic;
  function node(id) { return document.getElementById(id); }
  function utcTime(value, dateOnly) {
    var date = new Date(value);
    if (!value || !Number.isFinite(date.getTime())) return null;
    var options = { timeZone: "UTC", day: "2-digit", month: "short" };
    if (!dateOnly) { options.hour = "2-digit"; options.minute = "2-digit"; options.hourCycle = "h23"; }
    var time = P.el("time", "", date.toLocaleString("en-GB", options));
    time.setAttribute("datetime", value);
    time.setAttribute("title", date.toISOString().slice(0, 19).replace("T", " ") + " UTC");
    return time;
  }
  function submissionRow(row) {
    var tr = P.el("tr", "");
    var date = P.el("td", "mono");
    var time = utcTime(row.submitted_at, false);
    if (time) date.appendChild(time); else date.textContent = "—";
    tr.appendChild(date);
    tr.appendChild(P.el("td", "activity-submitter", P.formatSubmitter(row.submitted_by)));
    tr.appendChild(P.el("td", "mono", row.spec_id));
    var board = P.el("td", "");
    // A submitted revision can be unknown to the registry; the benchmark's main
    // page is always a valid destination, including for unranked historical runs.
    board.appendChild(P.link("", P.boardHref(row.benchmark_id), row.benchmark_name));
    tr.appendChild(board);
    tr.appendChild(P.el("td", "mono numeric", Number.isFinite(row.score) ? row.score.toFixed(4) : "—"));
    tr.appendChild(P.el("td", "mono numeric", L.formatCost(row)));
    var rank = P.el("td", "activity-rank" + (row.rank === 1 ? " activity-winner" : ""), row.rank == null ? "—" : "#" + row.rank);
    if (row.rank == null) rank.setAttribute("title", "This submission is not in the current ranking.");
    if (row.new_best) rank.appendChild(P.el("span", "activity-new-best", "New best"));
    tr.appendChild(rank);
    return tr;
  }
  function loading() {
    node("activity-totals").hidden = true;
    node("activity-recent").hidden = true;
    P.showLoading(node("activity-status"), "Loading recent submissions…");
  }
  function render(data) {
    var totals = data.totals;
    node("total-benchmarks").textContent = P.formatQuestions(totals.benchmarks_with_scores);
    node("total-submissions").textContent = P.formatQuestions(totals.submissions);
    node("total-authors").textContent = P.formatQuestions(totals.authors);
    P.clear(node("total-latest"));
    var latest = utcTime(totals.latest_result, true);
    if (latest) node("total-latest").appendChild(latest); else node("total-latest").textContent = "—";
    P.clear(node("activity-rows"));
    data.latest_submissions.forEach(function (row) { node("activity-rows").appendChild(submissionRow(row)); });
    node("activity-totals").hidden = false;
    node("activity-recent").hidden = !data.latest_submissions.length;
    if (data.latest_submissions.length) P.setStatus(node("activity-status"), null);
    else P.showEmpty(node("activity-status"), "No fusion submissions yet.");
  }
  function error() {
    node("activity-totals").hidden = true;
    node("activity-recent").hidden = true;
    P.showError(node("activity-status"), "Could not load recent activity — try again later.");
  }
  window.SFHomepageActivity = { loading: loading, render: render, error: error };
})();
