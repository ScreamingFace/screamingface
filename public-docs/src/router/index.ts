import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: '/',
      name: 'home',
      component: () => import('@/pages/HomePage.vue'),
    },
    {
      path: '/sf-client',
      name: 'sf-client',
      component: () => import('@/pages/sf-client/Index.vue'),
    },
    {
      path: '/sf-client/installation',
      name: 'sf-client-installation',
      component: () => import('@/pages/sf-client/InstallationPage.vue'),
    },
    {
      path: '/sf-client/first-fusion',
      name: 'sf-client-first-fusion',
      component: () => import('@/pages/sf-client/FirstFusionPage.vue'),
    },
    {
      path: '/sf-client/reproduce-draco',
      name: 'sf-client-reproduce-draco',
      component: () => import('@/pages/sf-client/QuickstartPage.vue'),
    },
    {
      path: '/sf-client/guides/clients',
      name: 'sf-client-guides-clients',
      component: () => import('@/pages/sf-client/guides/ClientsPage.vue'),
    },
    {
      path: '/sf-client/guides/connections',
      name: 'sf-client-guides-connections',
      component: () => import('@/pages/sf-client/guides/ConnectionsPage.vue'),
    },
    {
      path: '/sf-client/guides/map-reduce',
      name: 'sf-client-guides-map-reduce',
      component: () => import('@/pages/sf-client/guides/MapReducePage.vue'),
    },
    {
      path: '/sf-client/guides/models',
      name: 'sf-client-guides-models',
      component: () => import('@/pages/sf-client/guides/ModelsPage.vue'),
    },
    {
      path: '/sf-client/guides/fusions',
      name: 'sf-client-guides-fusions',
      component: () => import('@/pages/sf-client/guides/FusionsPage.vue'),
    },
    {
      path: '/sf-client/guides/pipelines',
      name: 'sf-client-guides-pipelines',
      component: () => import('@/pages/sf-client/guides/PipelinesPage.vue'),
    },
    {
      path: '/sf-client/guides/cascades-gates',
      name: 'sf-client-guides-cascades-gates',
      component: () => import('@/pages/sf-client/guides/CascadesGatesPage.vue'),
    },
    {
      path: '/sf-client/guides/budget-capped-recipe',
      name: 'sf-client-guides-budget-capped-recipe',
      component: () => import('@/pages/sf-client/guides/BudgetCappedRecipePage.vue'),
    },
    {
      path: '/sf-client/guides/community-cache',
      name: 'sf-client-guides-community-cache',
      component: () => import('@/pages/sf-client/guides/CommunityCachePage.vue'),
    },
    {
      path: '/sf-client/guides/benchmarks',
      name: 'sf-client-guides-benchmarks',
      component: () => import('@/pages/sf-client/guides/BenchmarksPage.vue'),
    },
    {
      path: '/sf-client/guides/running-an-evaluation',
      name: 'sf-client-guides-evaluation',
      component: () => import('@/pages/sf-client/guides/EvaluationPage.vue'),
    },
    {
      path: '/sf-client/guides/managing-experiments',
      name: 'sf-client-guides-experiments',
      component: () => import('@/pages/sf-client/guides/ExperimentsPage.vue'),
    },
    {
      path: '/sf-client/guides/leaderboards',
      name: 'sf-client-guides-leaderboards',
      component: () => import('@/pages/sf-client/guides/LeaderboardsPage.vue'),
    },
    {
      path: '/sf-client/guides/reproduce-and-share',
      name: 'sf-client-guides-url4',
      component: () => import('@/pages/sf-client/guides/Url4Page.vue'),
    },
    {
      path: '/sf-client/guides/query-a-fusion',
      name: 'sf-client-guides-query-a-fusion',
      component: () => import('@/pages/sf-client/guides/QueryAFusionPage.vue'),
    },
    {
      path: '/sf-client/guides/openai-api',
      name: 'sf-client-guides-openai-api',
      component: () => import('@/pages/sf-client/guides/OpenAiApiPage.vue'),
    },
    {
      path: '/sf-client/guides/routing',
      name: 'sf-client-guides-routing',
      component: () => import('@/pages/sf-client/guides/RoutingPage.vue'),
    },
    {
      path: '/sf-client/guides/classify',
      name: 'sf-client-guides-classify',
      component: () => import('@/pages/sf-client/guides/ClassifyPage.vue'),
    },
    {
      path: '/sf-client/guides/byom-local',
      name: 'sf-client-guides-byom-local',
      component: () => import('@/pages/sf-client/guides/ByomLocalPage.vue'),
    },
    {
      path: '/sf-client/guides/byom-hosted',
      name: 'sf-client-guides-byom-hosted',
      component: () => import('@/pages/sf-client/guides/ByomHostedPage.vue'),
    },
    {
      path: '/sf-client/api/recipes',
      name: 'sf-client-api-recipes',
      component: () => import('@/pages/sf-client/api/RecipesPage.vue'),
    },
    {
      path: '/sf-client/api/models',
      name: 'sf-client-api-models',
      component: () => import('@/pages/sf-client/api/ModelsCatalogPage.vue'),
    },
    {
      path: '/sf-client/api/benchmarks',
      name: 'sf-client-api-benchmarks',
      component: () => import('@/pages/sf-client/api/BenchmarksPage.vue'),
    },
    {
      path: '/sf-client/api/reports',
      name: 'sf-client-api-reports',
      component: () => import('@/pages/sf-client/api/ReportsPage.vue'),
    },
    {
      path: '/sf-client/api/candidate-result',
      name: 'sf-client-api-candidate-result',
      component: () => import('@/pages/sf-client/api/CandidateResultPage.vue'),
    },
    {
      path: '/sf-client/api/usage',
      name: 'sf-client-api-usage',
      component: () => import('@/pages/sf-client/api/UsagePage.vue'),
    },
    {
      path: '/sf-client/api/runs',
      name: 'sf-client-api-runs',
      component: () => import('@/pages/sf-client/api/RunsPage.vue'),
    },
    {
      path: '/sf-client/api/clients',
      name: 'sf-client-api-clients',
      component: () => import('@/pages/sf-client/api/ClientsPage.vue'),
    },
    {
      path: '/sf-client/api/chat',
      name: 'sf-client-api-chat',
      component: () => import('@/pages/sf-client/api/ChatPage.vue'),
    },
    {
      path: '/sf-client/api/fusions',
      name: 'sf-client-api-fusions',
      component: () => import('@/pages/sf-client/api/FusionsPage.vue'),
    },
    {
      path: '/sf-client/api/reducers',
      name: 'sf-client-api-reducers',
      component: () => import('@/pages/sf-client/api/ReducersPage.vue'),
    },
    {
      path: '/sf-client/api/cascades-gates',
      name: 'sf-client-api-cascades-gates',
      component: () => import('@/pages/sf-client/api/CascadesGatesPage.vue'),
    },
    {
      path: '/sf-client/api/routers',
      name: 'sf-client-api-routers',
      component: () => import('@/pages/sf-client/api/RoutersPage.vue'),
    },
    {
      path: '/sf-client/api/classifiers',
      name: 'sf-client-api-classifiers',
      component: () => import('@/pages/sf-client/api/ClassifiersPage.vue'),
    },
    {
      path: '/sf-client/api/byom-config',
      name: 'sf-client-api-byom-config',
      component: () => import('@/pages/sf-client/api/ByomConfigPage.vue'),
    },
    {
      path: '/sf-client/api/capabilities',
      name: 'sf-client-api-capabilities',
      component: () => import('@/pages/sf-client/api/CapabilitiesPage.vue'),
    },
    {
      path: '/sf-client/api/submission-eligibility',
      name: 'sf-client-api-submission-eligibility',
      component: () => import('@/pages/sf-client/api/SubmissionEligibilityPage.vue'),
    },
    {
      path: '/sf-client/api/budgeted-runs',
      name: 'sf-client-api-budgeted-runs',
      component: () => import('@/pages/sf-client/api/BudgetedRunsPage.vue'),
    },
    {
      path: '/sf-client/api/pipelines',
      name: 'sf-client-api-pipelines',
      component: () => import('@/pages/sf-client/api/PipelinesPage.vue'),
    },
    {
      path: '/sf-client/api/url4',
      name: 'sf-client-api-url4',
      component: () => import('@/pages/sf-client/api/Url4Page.vue'),
    },
    {
      path: '/sf-client/api/connections',
      name: 'sf-client-api-connections',
      component: () => import('@/pages/sf-client/api/ConnectionsPage.vue'),
    },
    {
      path: '/sf-client/api/credits',
      name: 'sf-client-api-credits',
      component: () => import('@/pages/sf-client/api/CreditsPage.vue'),
    },
    {
      path: '/sf-client/api/modules',
      name: 'sf-client-api-modules',
      component: () => import('@/pages/sf-client/api/ModulesPage.vue'),
    },
    {
      path: '/sf-client/api/errors',
      name: 'sf-client-api-errors',
      component: () => import('@/pages/sf-client/api/ErrorsPage.vue'),
    },
    {
      path: '/sf-client/api/events',
      name: 'sf-client-api-events',
      component: () => import('@/pages/sf-client/api/EventsPage.vue'),
    },
    {
      path: '/sf-client/api/leaderboards',
      name: 'sf-client-api-leaderboards',
      component: () => import('@/pages/sf-client/api/LeaderboardsPage.vue'),
    },
    {
      path: '/sf-client/api/classify',
      name: 'sf-client-api-classify',
      component: () => import('@/pages/sf-client/api/ClassifyPage.vue'),
    },
    {
      path: '/sf-client/api/cache',
      name: 'sf-client-api-cache',
      component: () => import('@/pages/sf-client/api/CachePage.vue'),
    },
    {
      path: '/sf-client/api/analytics',
      name: 'sf-client-api-analytics',
      component: () => import('@/pages/sf-client/api/AnalyticsPage.vue'),
    },
    {
      path: '/roadmap',
      name: 'roadmap',
      component: () => import('@/pages/RoadmapPage.vue'),
    },
    {
      path: '/learn',
      name: 'learn',
      component: () => import('@/pages/learn/ArchitecturePage.vue'),
    },
    {
      path: '/learn/url4',
      name: 'learn-url4',
      component: () => import('@/pages/learn/Url4Page.vue'),
    },
    {
      path: '/learn/engine',
      name: 'learn-engine',
      component: () => import('@/pages/learn/EnginePage.vue'),
    },
    {
      path: '/learn/url4-sdk',
      name: 'learn-url4-sdk',
      component: () => import('@/pages/learn/Url4SdkPage.vue'),
    },
    {
      path: '/learn/url4-files',
      name: 'learn-url4-files',
      component: () => import('@/pages/learn/Url4FilesPage.vue'),
    },
    {
      path: '/learn/caching',
      name: 'learn-caching',
      component: () => import('@/pages/learn/CachingPage.vue'),
    },
    {
      path: '/learn/ai-gateway',
      name: 'learn-ai-gateway',
      component: () => import('@/pages/learn/GatewayPage.vue'),
    },
    {
      path: '/learn/leaderboard',
      name: 'learn-leaderboard',
      component: () => import('@/pages/learn/LeaderboardPage.vue'),
    },
    {
      path: '/learn/classifiers',
      name: 'learn-classifiers',
      component: () => import('@/pages/learn/ClassifiersPage.vue'),
    },
    {
      path: '/:pathMatch(.*)*',
      name: 'not-found',
      component: () => import('@/pages/NotFoundPage.vue'),
    },
  ],
  scrollBehavior() {
    return { top: 0 }
  },
})

// One canonical per page. index.html can't carry one: every route serves that same file.
router.afterEach((to) => {
  let link = document.querySelector<HTMLLinkElement>('link[rel="canonical"]')
  if (!link) {
    link = document.createElement('link')
    link.rel = 'canonical'
    document.head.appendChild(link)
  }
  link.href = `https://docs.screamingface.ai${to.path}`
})

export default router
