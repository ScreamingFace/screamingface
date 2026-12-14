"""Escaped, script-free citation preview; current metadata on every revision."""

from .page_data import text


def citation_markup(citation: str | None) -> str:
    if not citation or not citation.strip():
        return ""
    # INVARIANT: preview height is bounded in CSS, but the original text is never shortened.
    # WHY code inside pre: preserve an initial newline that HTML would strip directly after pre.
    return (
        '<details class="board-overview__fold" name="benchmark-overview">'
        '<summary><span class="board-overview__title">Sources</span>'
        '<span class="board-overview__hint">Citation</span></summary>'
        '<div class="board-overview__body"><div class="board-citation">'
        '<div class="board-citation__toolbar">'
        '<span class="board-citation__label" id="benchmark-citation-label">'
        "Current benchmark citation</span></div>"
        '<details class="board-citation__preview"><summary>Preview BibTeX</summary>'
        '<pre class="board-citation__text" id="benchmark-citation-text" tabindex="0" '
        'aria-label="Current benchmark citation, scrollable">'
        f"<code>{text(citation)}</code></pre></details></div></div></details>"
    )
