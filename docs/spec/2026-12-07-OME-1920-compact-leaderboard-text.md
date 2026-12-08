# OME-1920 — Compact ranked-table text

Approved by user after Irina's 7 December comment on OME-1920.

- Preserve the current cell padding, font sizes and row controls.
- Limit submission preview to 25 Unicode code points and author preview to 20, counting the final ellipsis inside the limit. CSS also constrains columns by character width.
- Apply to the ranked table (community and imported names). Author labels use existing public-name/full-name rules.
- Preserve visible-prefix links. An adjacent ellipsis opens the complete text and all original links. Hover and focus reveal the same panel; touch opens it, Escape or an outside interaction dismisses it.
- Use native details for click access without JavaScript; enhance positioning so the panel escapes horizontal-table clipping. Full data remains in the document and in original URLs.
- Short values need no disclosure. Unknown author remains an em dash.
- Server output and JavaScript rerender share equivalent markup/limits.
- No model renaming, extra model fields, historic-record changes or compact-padding variant.

Validate visually with public LabBench2 TableQA2 Image data, as requested by Irina; keep snapshots outside the repository.
