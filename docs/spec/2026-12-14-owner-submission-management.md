# Owner submission management

The submitter uses the authenticated scores API to edit or withdraw an individual score. The Run menu in submission history offers a Python edit example for the latest run. The submitter fills in the example and executes it through their authenticated client. Public pages display the saved credit and fusion note.

Owners can edit authors, the paper URL and their metadata objects. Any run can have a variant note, solo or fusion: the E30 model registry moves the old name of a single-call run into it (`docs/spec/2026-12-22-e30-model-registry.md` §9.2). The note is owner-written. A replay of the run never changes or clears it, and a replay needs no verified sign-in on its account. A short note appears beside the ranked submission name. Editing keeps the score, recipe identity, revision and execution evidence intact.

Withdrawal requires explicit confirmation. Keep the original row, evidence and links internally. Exclude withdrawn rows before ranking and aggregation, from history and score detail, and from new public attempts to retrieve them. Retried requests must not republish a withdrawn score. Other runs remain independently eligible.

A withdrawal covers the whole run: the score the owner withdraws, the score it was re-graded from, and every re-grade made from either, linked through `regraded_from`. A re-grade is the same run measured at a later revision, so leaving one ranked would keep the withdrawn run on the board. All of them are withdrawn in one transaction with the same timestamp. A re-grade of a withdrawn score stays refused. Decided by Filip on 2026-12-24, following the withdrawal text of OME-1728 ("remove that submission from public views and rankings").

On a public board the recipe identity does not include the submitter, so a withdrawn row must not keep it. Withdrawal moves the row to its owner-scoped identity. The owner's retry of the same result is still refused with 410. Another submitter's identical result is accepted as a new score with their credit, as OME-1728 says ("Other runs of the same recipe remain eligible"). If the owner already holds that owner-scoped identity on another row, the withdrawn row keeps no identity at all and the owner's legacy check still finds it. A retry key answers 410 only for the caller's own withdrawn score with the same content; any other withdrawn score behind the key is treated as an unknown key.

The HubSpot sync skips withdrawn scores. They are not queued, not counted in a person's submissions or last-active date, and a queued score withdrawn before the sync runs is re-checked and skipped, as a private-board score is.

Reversing migration 0030 refuses while withdrawals or variant notes exist, unless the operator sets an explicit override; the rollback preflight applies the same rule. On SQLite the reverse leaves the nullable columns in place, because dropping a column rebuilds `scores` and cascades deletes to its child tables.
