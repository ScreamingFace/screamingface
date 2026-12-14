/* Each management URL belongs to one score. Only the authenticated read supplies form values. */
(function () {
  "use strict";
  const byId = id => document.getElementById(id);
  const fields = ["authors", "paper_url", "authors_metadata", "paper_metadata", "variant_note"];
  const path = location.pathname.match(/^\/v1\/scores\/([0-9a-f-]{36})\/manage$/i);
  const status = message => { byId("status").textContent = message; };
  if (!path) { status("Open a submission from its run history."); return; }
  const score = "/v1/scores/" + path[1];
  let original = {};
  async function request(url, options = {}) {
    const response = await fetch(url, { cache: "no-store", ...options });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      if (response.status === 403) throw new Error("Only the signed-in submitter can manage this run.");
      if (response.status === 404) throw new Error("This submission is unavailable.");
      const detail = body.detail;
      const message = Array.isArray(detail) ? detail.map(issue => issue.loc.slice(1).join(".") + " — " + issue.msg).join(" ") : (detail && detail.message) || detail;
      throw new Error(typeof message === "string" ? message : "Request failed (" + response.status + ").");
    }
    return response.status === 204 ? null : response.json();
  }
  async function load() {
    const data = await request(score + "/owner-metadata");
    byId("run").textContent = data.spec_id;
    const runDate = new Date(data.submitted_at).toLocaleString();
    byId("date").textContent = data.benchmark_id + " · " + runDate;
    byId("confirm-run").textContent = data.spec_id + " · " + runDate;
    byId("fusion").hidden = !data.is_fusion;
    byId("history").href = "/spec.html?" + new URLSearchParams({ benchmark: data.benchmark_id, spec: data.spec_id });
    byId("history").hidden = false;
    fields.forEach(key => {
      let value = data[key] || "";
      if (key === "authors") value = data.authors.join("\n");
      if (key.endsWith("_metadata") && value) value = JSON.stringify(value, null, 2);
      byId(key).value = value;
      original[key] = value;
    });
    byId("controls").hidden = false;
  }
  function changes() {
    const patch = {};
    for (const key of fields) {
      const value = byId(key).value.trim();
      if (value === original[key]) continue;
      if (key === "authors") patch[key] = value.split(/\n/).map(s => s.trim()).filter(Boolean);
      else if (key.endsWith("_metadata")) {
        try { patch[key] = value ? JSON.parse(value) : null; }
        catch (_) { throw new Error("Enter valid JSON for " + key.replace("_", " ") + "."); }
      } else patch[key] = value || null;
    }
    // A replacement paper object also replaces its URL. Keep the dedicated link input authoritative.
    if ("paper_metadata" in patch) {
      const url = byId("paper_url").value.trim();
      if (patch.paper_metadata !== null) {
        if (typeof patch.paper_metadata !== "object" || Array.isArray(patch.paper_metadata)) throw new Error("Paper metadata must be a JSON object.");
        delete patch.paper_metadata.url;
        if (url) patch.paper_metadata.url = url;
      } else if (url) {
        // An empty object clears the extra keys while retaining the link.
        patch.paper_metadata = { url };
      }
    }
    return patch;
  }
  function send(method, payload) {
    return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) };
  }
  byId("edit").addEventListener("submit", async event => {
    event.preventDefault();
    const button = byId("edit").querySelector("button");
    button.disabled = true;
    try {
      const patch = changes();
      if (!Object.keys(patch).length) { status("No changes to save."); return; }
      await request(score + "/manage", send("PATCH", patch));
      await load();
      status("Changes saved.");
    } catch (error) { status(error.message); }
    finally { button.disabled = false; }
  });
  const dialog = byId("confirmation");
  byId("withdraw").onclick = () => dialog.showModal();
  byId("cancel").onclick = () => dialog.close();
  byId("confirm").onclick = async () => {
    byId("confirm").disabled = true;
    try {
      await request(score, send("DELETE", { confirmed: true }));
      byId("controls").hidden = true;
      status("Submission withdrawn.");
    } catch (error) { status(error.message); }
    finally { dialog.close(); byId("confirm").disabled = false; }
  };
  load().then(() => status("")).catch(error => status(error.message));
})();
