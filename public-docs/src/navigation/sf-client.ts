import type { NavEntry } from '@/composables/useDocNavigation'

// The screamingface release these pages were built at, shown once in the sidebar footer.
// `__SF_CLIENT_VERSION__` is the newest release tag, injected at build time by
// vite.config.ts, so the label follows each release without an edit here.
export const sfClientVersion = {
  prefix: 'Based on state at',
  label: __SF_CLIENT_VERSION__,
  url: `https://pypi.org/project/screamingface/${__SF_CLIENT_VERSION__}/`,
}

// The "Get started with SF Client" navbar tab: everything but the reference —
// Overview, Tutorials (learn by doing) and How-to guides (solve one goal),
// following the Divio documentation system. The pure API reference is its own
// navbar tab; see `sfClientReferenceNavigation` below. A group labels its
// children and is never clickable; a link points at a page.
export const sfClientNavigation: NavEntry[] = [
  { title: 'Overview', path: '/sf-client' },
  {
    title: 'Tutorials',
    children: [
      { title: 'Installation', path: '/sf-client/installation' },
      { title: 'Your first fusion', path: '/sf-client/first-fusion' },
      { title: "Reproduce OpenRouter's DRACO results", path: '/sf-client/reproduce-draco' },
    ],
  },
  {
    title: 'How-to guides',
    children: [
      { title: 'Connect a provider', path: '/sf-client/guides/connections' },
      {
        title: 'Compose a candidate',
        children: [
          { title: 'Models', path: '/sf-client/guides/models' },
          { title: 'Map-reduce', path: '/sf-client/guides/map-reduce' },
          { title: 'Fanout fusion', path: '/sf-client/guides/fusions' },
          { title: 'Pipelines', path: '/sf-client/guides/pipelines' },
          { title: 'Cascades & gates', path: '/sf-client/guides/cascades-gates' },
          { title: 'Routing', path: '/sf-client/guides/routing' },
          { title: 'Budget capped recipe', path: '/sf-client/guides/budget-capped-recipe' },
        ],
      },
      {
        title: 'Bring your own model',
        children: [
          { title: 'Use a model you run', path: '/sf-client/guides/byom-local' },
          { title: 'Use your own classifier', path: '/sf-client/guides/classify' },
          { title: 'Use it on the hosted engine', path: '/sf-client/guides/byom-hosted' },
        ],
      },
      {
        title: 'Evaluations',
        children: [
          { title: 'Choose a benchmark', path: '/sf-client/guides/benchmarks' },
          { title: 'Run an evaluation', path: '/sf-client/guides/running-an-evaluation' },
          { title: 'Manage experiments', path: '/sf-client/guides/managing-experiments' },
          { title: "Use the community's cache", path: '/sf-client/guides/community-cache' },
          { title: 'Publish to the leaderboard', path: '/sf-client/guides/leaderboards' },
          { title: 'Reproduce & share', path: '/sf-client/guides/reproduce-and-share' },
        ],
      },
      {
        title: 'Chat queries',
        children: [
          { title: 'Query a fusion', path: '/sf-client/guides/query-a-fusion' },
          { title: 'OpenAI-compatible Client (beta)', path: '/sf-client/guides/openai-api' },
        ],
      },
      { title: 'Manage the Client', path: '/sf-client/guides/clients' },
    ],
  },
]

// The "API reference" navbar tab — the pure Divio Reference mode. The `sf`
// namespace (functions + submodules), then classes by role, so every public
// symbol has exactly one home. Pages under /sf-client/api/* consume this tree.
export const sfClientReferenceNavigation: NavEntry[] = [
  { title: 'The sf namespace', path: '/sf-client/api/modules' },
  {
    title: 'Classes',
    children: [
      { title: 'Client & session', path: '/sf-client/api/clients' },
      { title: 'Chat', path: '/sf-client/api/chat' },
      {
        title: 'Candidates',
        children: [
          { title: 'Recipe', path: '/sf-client/api/recipes' },
          { title: 'Model', path: '/sf-client/api/models' },
          { title: 'Fusion', path: '/sf-client/api/fusions' },
          { title: 'Reducers', path: '/sf-client/api/reducers' },
          { title: 'Cascades & gates', path: '/sf-client/api/cascades-gates' },
          { title: 'Routers', path: '/sf-client/api/routers' },
          { title: 'Classifiers', path: '/sf-client/api/classifiers' },
          { title: 'Budgeted runs', path: '/sf-client/api/budgeted-runs' },
          { title: 'Pipeline', path: '/sf-client/api/pipelines' },
          { title: 'Url4', path: '/sf-client/api/url4' },
        ],
      },
      { title: 'Benchmark', path: '/sf-client/api/benchmarks' },
      { title: 'Connections', path: '/sf-client/api/connections' },
      { title: 'Credits', path: '/sf-client/api/credits' },
      {
        title: 'Results & grading',
        children: [
          { title: 'Report', path: '/sf-client/api/reports' },
          { title: 'CandidateResult', path: '/sf-client/api/candidate-result' },
          { title: 'Usage', path: '/sf-client/api/usage' },
          { title: 'Run', path: '/sf-client/api/runs' },
        ],
      },
      { title: 'Leaderboard', path: '/sf-client/api/leaderboards' },
      { title: 'Run events', path: '/sf-client/api/events' },
      { title: 'Errors & warnings', path: '/sf-client/api/errors' },
    ],
  },
  {
    title: 'Platform',
    children: [
      { title: 'Endpoint file', path: '/sf-client/api/byom-config' },
      { title: 'Engine capabilities', path: '/sf-client/api/capabilities' },
      { title: 'Submission eligibility', path: '/sf-client/api/submission-eligibility' },
    ],
  },
  {
    title: 'Modules & types',
    children: [
      { title: 'Cache', path: '/sf-client/api/cache' },
      { title: 'Classify', path: '/sf-client/api/classify' },
      { title: 'Analytics', path: '/sf-client/api/analytics' },
    ],
  },
]
