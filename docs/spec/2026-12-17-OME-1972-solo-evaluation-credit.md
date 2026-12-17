# Solo-model evaluation credit

Retain the people credited on each community run. The ranked table uses the neutral
heading Credit. A small role label above the existing names says Evaluated by for
candidate_kind=model and Authors for fusion. Unknown/absent kinds retain names
under the neutral Credit heading without a role label.
Only the stored classification drives the label; names and providers are never used
to infer a type. Empty credit stays an em dash. External imported results stay empty.

Use the existing public name/link formatter and compact-name disclosure. The role
is outside that disclosure so it is always readable, including by assistive tools.
Initial server HTML and dynamically loaded revisions use the same presentation.
Sort by credited names as before. No data, rank, chart, API or schema changes.

The submission history table uses Credit instead of Authors. Its response does not
include each run's composition, so it remains neutral rather than mislabelling
historical rows using the newest run's composition. Role-specific history labels
would require separately scoped data support; this implementation does not add it.

The user approved retaining credit with clear evaluation wording on 17 December.
