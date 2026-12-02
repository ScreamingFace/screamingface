# OME-2084 — Added date display

Irina's OME-2084 requests a single-line calendar date in each leaderboard row's Added column. Filip authorized implementation and explicitly chose full timestamp on hover on 2026-12-02.

Use the existing en-US locale and viewer's local time zone for both formats. Keep the shared formatter's default date/time behavior for submission detail and history. Only leaderboard Added cells opt into date-only formatting. Community rows get the full formatted timestamp as their title; external rows retain their existing Imported on timestamp and update-history link. Missing/invalid dates remain an em dash. Sort by the original timestamp, never the displayed string.

No API, storage, homepage latest-submissions, or broader row-layout changes.
