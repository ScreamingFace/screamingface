---
ticket: unfiled   # set to OME-N when the issue is filed at PR-open
stack: repo
status: in_progress
started: 2026-12-28
finished:
---

# routers-byom-docs — routing, classifier and bring-your-own-model docs

## Intent

Show researchers how to call a fusion, or some of its members, only on the questions that need it,
and how to use models and classifiers they run themselves. Publishes the Routers reference, which was
hidden from the menu.

## Planned changes

- `public-docs`: guides for routing, local models, own classifiers and the hosted engine; reference
  pages for routers, classifiers, the endpoint file, engine capabilities and submission eligibility;
  one Learn page on classifiers; three diagrams; menu, routes and TOML highlighting.

## Test plan

- Docs only: type-check, lint and build of `public-docs`.

## Acceptance

- The site builds and every new page is in the menu.
- The code examples run against a local stack.

## Outcome (fill at the end)

- **Actual files:** as planned.
- **Gates:** `eslint src` and `npm run build` (includes vue-tsc) pass.
- **Open:** the code examples have not been run; `router-v1` on the hosted engine is unconfirmed.
