/* A native disclosure also works in initial HTML without JavaScript.
 * Model routes are declarations for the ranked run, never parsed from its name.
 */
(function () {
  "use strict";
  function create(entry) {
    if (!entry || entry.external || entry.candidate_kind !== "fusion") return null;
    var routes = Array.isArray(entry.declared_models) ? Array.from(new Set(
      entry.declared_models.filter(function (route) { return typeof route === "string" && route.trim(); })
    )) : [];
    var node = document.createElement(routes.length ? "details" : "span");
    node.className = routes.length ? "model-details" : "model-details-unavailable meta";
    if (!routes.length) {
      node.textContent = "Models unavailable";
      return node;
    }
    var summary = document.createElement("summary");
    summary.textContent = routes.length + " declared model" + (routes.length === 1 ? "" : "s");
    node.appendChild(summary);
    var list = document.createElement("ul");
    list.className = "model-details__list";
    routes.forEach(function (route) {
      var item = document.createElement("li");
      var code = document.createElement("code");
      // Hide routing noise in the label; identity and counting still use the full route.
      var prefix = "openrouter/";
      code.textContent = route.startsWith(prefix) ? (route.slice(prefix.length) || route) : route;
      code.setAttribute("title", route);
      item.appendChild(code);
      list.appendChild(item);
    });
    node.appendChild(list);
    var note = document.createElement("p");
    note.className = "model-details__note meta";
    note.textContent = "Declared by the submitter; not verified execution.";
    node.appendChild(note);
    return node;
  }
  window.SFModelDetails = { create: create };
}());
