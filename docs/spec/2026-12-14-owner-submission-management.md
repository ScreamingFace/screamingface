# Owner submission management

The submitter uses the authenticated scores API to edit or withdraw an individual score. The Run menu in submission history offers a Python edit example for the selected run. The submitter fills in the example and executes it through their authenticated client. Public pages display the saved credit and fusion note.

Owners can edit authors, the paper URL and their metadata objects. Only a declared fusion has a variant note. A short note appears beside the ranked submission name. Editing keeps the score, recipe identity, revision and execution evidence intact.

Withdrawal requires explicit confirmation. Keep the original row, evidence and links internally. Exclude withdrawn rows before ranking and aggregation, from history and score detail, and from new public attempts to retrieve them. Retried requests must not republish a withdrawn score. Other runs remain independently eligible.
