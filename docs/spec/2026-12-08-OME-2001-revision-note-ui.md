# OME-2001 — Display each revision's change note

Approved direction: user requested the remaining UI implementation on 8 December after code inspection. This is the scoreboard portion of PR 3 under existing OME-2001.

Show a compact “What changed: <note>” paragraph beneath revision controls. Reuse typography, spacing and neutral text tokens. Display the exact note associated with the board response's revision, rather than assuming the dropdown's current revision and loaded results agree. Render it as plain text and allow wrapping on mobile. No tooltip or extra disclosure is needed for these short notes.

While another board is loading, remove the old explanation. A missing, empty or non-string note leaves no visible paragraph. Delayed responses cannot restore a previous revision's explanation. If the list request fails, retain an already correct server-rendered note only while its initial board remains displayed; a different network-loaded board must not inherit it.

Initial public HTML includes the matching note, including historical links, so it remains readable without JavaScript. Read notes before the board response's final visibility check, and select using the returned revision. Do not fetch a full counted revision list just to render one note.

Keep existing case-count inference notices separate. Preserve ranking, revision selection, privacy, API contracts and the database schema. Engine-owned description cleanup is a separate piece of OME-2001 and this PR does not close the whole ticket.

Validate initial and dynamic rendering, absent/hostile notes, scope changes, late responses, private boards and browser desktop/mobile light/dark views.
