# OME-2084 — Added date display

Irina's OME-2084 requests a single-line calendar date in each leaderboard row's Added column. Filip authorized implementation and explicitly chose full timestamp on hover on 2026-12-02.

Use the existing en-US locale and viewer's local time zone for both formats. Keep the shared formatter's default date/time behavior for submission detail and history. Only leaderboard Added cells opt into date-only formatting. Community rows get the full formatted timestamp in a visible page tooltip; external rows retain the Imported on timestamp text and update-history link. The tooltip opens on hover, focus or tap, supports Escape and outside dismissal, and stays within the viewport outside the scrolling table. Missing/invalid dates remain an em dash. Sort by the original timestamp, never the displayed string.

No API, storage, homepage latest-submissions, or broader row-layout changes.
