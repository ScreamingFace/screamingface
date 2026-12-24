# Owner submission management

The submitter uses the authenticated scores API to edit or withdraw an individual score. The Run menu in submission history offers a Python edit example for the latest run. The submitter fills in the example and executes it through their authenticated client. Public pages display the saved credit and fusion note.

Owners can edit authors, the paper URL and their metadata objects. Only a declared fusion has a variant note. A short note appears beside the ranked submission name. Editing keeps the score, recipe identity, revision and execution evidence intact.

Withdrawal requires explicit confirmation. Keep the original row, evidence and links internally. Exclude withdrawn rows before ranking and aggregation, from history and score detail, and from new public attempts to retrieve them. Retried requests must not republish a withdrawn score. Other runs remain independently eligible.

A withdrawal covers the whole run: the score the owner withdraws, the score it was re-graded from, and every re-grade made from either, linked through `regraded_from`. A re-grade is the same run measured at a later revision, so leaving one ranked would keep the withdrawn run on the board. All of them are withdrawn in one transaction with the same timestamp. A re-grade of a withdrawn score stays refused. Decided by Filip on 2026-12-24, following the withdrawal text of OME-1728 ("remove that submission from public views and rankings").
