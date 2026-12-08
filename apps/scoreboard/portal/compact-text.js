/* keep linked evidence intact while shortening the ranked-table preview. */
(function (root) {
  'use strict';
  function clipParts(parts, limit) {
    var truncated = Array.from(parts.map(function (p) { return p.text; }).join('')).length > limit;
    var remaining = truncated ? limit - 1 : Infinity;
    var short = [];
    parts.forEach(function (part) {
      var chars = Array.from(part.text), selected = chars.slice(0, remaining).join('');
      if (selected) short.push({ text: selected, href: part.href, fullLabel: part.text, rel: part.rel });
      remaining -= Array.from(selected).length;
    });
    return { short: short, full: parts, truncated: truncated };
  }
  var active = null, listening = false, restoring = false;
  function close(restore) {
    if (!active) return;
    var item = active;
    active = null;
    item.details.open = false;
    item.pinned = false;
    if (restore && item.panel.contains(document.activeElement)) {
      restoring = true; item.summary.focus({ preventScroll: true }); restoring = false;
    }
  }
  function position(item) {
    var rect = item.wrap.getBoundingClientRect();
    var width = item.panel.offsetWidth, height = item.panel.offsetHeight;
    item.panel.style.left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)) + 'px';
    var top = rect.top >= height + 8 ? rect.top - height + 1 : rect.bottom - 1;
    item.panel.style.top = Math.max(8, Math.min(top, window.innerHeight - height - 8)) + 'px';
  }
  function show(item) {
    if (restoring) return;
    if (active !== item) { close(false); active = item; }
    item.details.open = true;
    position(item);
  }
  function bind(wrap) {
    var details = wrap.querySelector('details');
    if (!details || wrap.dataset.compactReady) return;
    wrap.dataset.compactReady = 'true';
    var item = { wrap: wrap, details: details, summary: details.querySelector('summary'), panel: details.querySelector('.compact-text__full'), pinned: false };
    wrap.addEventListener('pointerenter', function (event) { if (event.pointerType !== 'touch') show(item); });
    wrap.addEventListener('pointerleave', function (event) {
      if (!item.pinned && !wrap.contains(document.activeElement) && !wrap.contains(event.relatedTarget) && active === item) close(false);
    });
    wrap.addEventListener('focusin', function () { show(item); });
    wrap.addEventListener('focusout', function (event) { if (!wrap.contains(event.relatedTarget) && active === item) close(false); });
    item.summary.addEventListener('click', function (event) {
      event.preventDefault();
      if (active === item && item.pinned) close(false);
      else { show(item); item.pinned = true; }
    });
    if (!listening) {
      listening = true;
      document.addEventListener('keydown', function (event) { if (event.key === 'Escape') close(true); });
      document.addEventListener('pointerdown', function (event) { if (active && !active.wrap.contains(event.target)) close(false); });
      window.addEventListener('resize', function () { close(false); });
      window.addEventListener('scroll', function (event) {
        if (!active || active.panel.contains(event.target)) return;
        if (active.wrap.isConnected && active.wrap.contains(document.activeElement)) position(active);
        else close(false);
      }, true);
    }
  }
  function partsOf(node, href, result, rel) {
    if (node.nodeType === 3) { result.push({ text: node.textContent, href: href, rel: rel }); return; }
    var next = node.tagName === 'A' ? node.getAttribute('href') : href;
    Array.from(node.childNodes).forEach(function (child) { partsOf(child, next, result, node.tagName === 'A' ? node.getAttribute('rel') : rel); });
  }
  function create(content, limit, label) {
    var P = root.ScorePortal, parts = [];
    partsOf(content, undefined, parts);
    var clipped = clipParts(parts, limit);
    if (!clipped.truncated) return content;
    var wrap = P.el('div', 'compact-text compact-text--' + limit);
    var preview = P.el('span', 'compact-text__short');
    clipped.short.forEach(function (part) {
      if (part.href) {
        var link = P.link(null, part.href, part.text);
        link.setAttribute('aria-label', part.fullLabel);
        if (part.rel) link.setAttribute('rel', part.rel);
        preview.appendChild(link);
      } else preview.appendChild(document.createTextNode(part.text));
    });
    var details = P.el('details', 'compact-text__details');
    var summary = P.el('summary', null, '…');
    summary.setAttribute('aria-label', 'Show full ' + label);
    var full = P.el('span', 'compact-text__full');
    full.setAttribute('role', 'group'); full.setAttribute('aria-label', 'Full ' + label);
    full.appendChild(content);
    details.appendChild(summary); details.appendChild(full);
    wrap.appendChild(preview); wrap.appendChild(details);
    wrap.title = parts.map(function (p) { return p.text; }).join('');
    bind(wrap);
    // Native title is the no-script fallback; enhanced content is hoverable and dismissible.
    wrap.removeAttribute('title');
    return wrap;
  }
  function init(scope) {
    scope.querySelectorAll('.compact-text').forEach(function (wrap) { bind(wrap); wrap.removeAttribute('title'); });
  }
  var api = { clipParts: clipParts, create: create, init: init, close: close };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else { root.SFCompactText = api; root.ScorePortal.ready(function () { init(document); }); }
})(typeof window !== 'undefined' ? window : globalThis);
