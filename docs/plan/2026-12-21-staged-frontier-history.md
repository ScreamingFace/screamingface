# Record earlier frontier inputs

1. Add an indexed table of prior reproduction costs, their effective times and whether the score already had model routes. The score owns these records through a cascading foreign key.
2. On a same-owner enrichment, save the previous inputs and advance the score’s effective time in the same transaction. Compare costs using the same spend-and-savings rule as the ranked board.
3. Read the prior states with the comparable scores. Replay all states in event order, keep the same best-per-spec and daily Pareto rules, and use model classifications only from the day their routes were available.
4. Exercise models-only, status-only and staged enrichments on SQLite and PostgreSQL. Verify the migration upgrades existing installations with an empty history table.
