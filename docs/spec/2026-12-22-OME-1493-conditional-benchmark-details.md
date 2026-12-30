# OME-1493 — conditional benchmark details

Approved by the user on 22 December after the latest-main audit. This supersedes
the original sidebar layout for this slice: extend the existing collapsed Sources
section, preserving the compact default layout and existing overview/citation.

- Display only available safe source links and nonblank licence/notes, authors,
  inspect porters and contributors. Render all supplied text as text.
- Display positive integer case counts; with an overview, reuse its Cases fact;
  otherwise include Cases in Sources. The count belongs to the selected revision.
- Published human/frontier scores must be finite numbers in [0, 1], including zero.
  Use the portal score formatter (not a percentage conversion), retain safe source
  links, and omit absent model/month details. These are reference scores, not live
  submissions or guaranteed comparable runs. Display supplied YYYY-MM dates.
- Show only the recognized saturation classifications open/saturated, unchanged
  from the API; do not calculate it in the UI. Explain that it reflects published
  frontier data, not current leaderboard submissions. Unknown/future values omitted.
- Label provenance as current benchmark metadata on every revision. Historical
  revisions do not have historical provenance snapshots.
- Show a nonblank content warning before Sources/results. No warning container if absent.
- One Sources fold only, collapsed by default; omit it when no usable content.
  No placeholders or empty labels, no duplicate citation controls/case counts.
- Native citation fallback still works without JavaScript. Other metadata is
  progressive enhancement using the existing leaderboard payload.

Non-goals: summary API/catalogue badges, taxonomy, Run/Colab, metadata correction,
new storage/migrations, changes to benchmark grading or comparison calculations.

Engine contract checked: provenance.py defines reference scores on the headline
metric, normalized to [0,1]; saturation derives from the stored published frontier
with a 0.10 headroom threshold. Values can be old; date/source are displayed as
supplied and never represented as freshly measured. No universal accuracy claim.
