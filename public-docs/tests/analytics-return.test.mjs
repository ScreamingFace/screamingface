import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'

// WHY: docs owns an inline implementation separate from the leaderboard module. Execute
// the shipped script so its behavior cannot drift while the leaderboard tests stay green.
const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8')
function optOutScript(markup) {
  // This extracts our checked-in inline program, not untrusted HTML for rendering.
  const scripts = [...markup.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script\b[^>]*>/gi)]
    .map((match) => match[1])
    .filter((source) => source.includes('plausible_ignore'))
  assert.equal(scripts.length, 1, 'exactly one docs script must own the opt-out switch')
  return scripts[0]
}
const script = optOutScript(html)

test('the harness accepts script tag case, whitespace, and end-tag attributes', () => {
  for (const ending of ['</SCRIPT>', '</SCRIPT >', '</SCRIPT data-extra="ignored">']) {
    const markup = html.replaceAll('<script', '<SCRIPT').replaceAll('</script>', ending)
    assert.equal(optOutScript(markup), script)
  }
})

function visit(search, { host = 'docs.screamingface.ai', storage = 'available' } = {}) {
  const values = new Map([
    ['plausible_ignore', 'true'],
    ['theme', 'light'],
  ])
  const redirects = []
  const writes = []
  const context = {
    URLSearchParams,
    location: { search, hostname: host, replace: (url) => redirects.push(url) },
  }
  const denied = () => {
    throw new Error('Storage denied')
  }
  if (storage === 'getter-denied') {
    Object.defineProperty(context, 'localStorage', { get: denied })
  } else {
    context.localStorage = {
      setItem(key, value) {
        if (storage === 'methods-denied') denied()
        writes.push(['set', key, value])
        values.set(key, value)
      },
      removeItem(key) {
        if (storage === 'methods-denied') denied()
        writes.push(['remove', key])
        values.delete(key)
      },
    }
  }
  runInNewContext(script, context, { timeout: 1000 })
  assert.equal(values.get('theme'), 'light')
  return { values, redirects, writes }
}

for (const value of ['1', '0']) {
  test(`docs applies ${value} and returns to the fixed destination, ahead of hop/next`, () => {
    const result = visit(`?plausible_ignore=${value}&return=1&hop=1&next=https://other.example/`)
    assert.deepEqual(
      result.writes,
      value === '1' ? [['set', 'plausible_ignore', 'true']] : [['remove', 'plausible_ignore']],
    )
    assert.equal(result.values.has('plausible_ignore'), value === '1')
    assert.deepEqual(result.redirects, [
      `https://tools.openmined.org/exclude/?done=docs.screamingface.ai&v=${value}&ok=1`,
    ])
  })

  for (const storage of ['methods-denied', 'getter-denied']) {
    test(`docs reports failure when ${value} encounters ${storage}`, () => {
      const result = visit(`?plausible_ignore=${value}&return=1`, { storage })
      assert.deepEqual(result.writes, [])
      assert.deepEqual(result.redirects, [
        `https://tools.openmined.org/exclude/?done=docs.screamingface.ai&v=${value}&ok=0`,
      ])
    })
  }

  test(`docs still applies ${value} locally without an explicit return=1`, () => {
    for (const suffix of ['', '&hop=1', '&return=0', '&return=yes']) {
      const result = visit(`?plausible_ignore=${value}${suffix}`)
      assert.equal(result.values.has('plausible_ignore'), value === '1')
      assert.deepEqual(result.redirects, [])
    }
  })

  test(`docs applies ${value} without returning from non-production hosts`, () => {
    for (const host of [
      'localhost',
      'docs.dev.screamingface.ai',
      'preview.example',
      'docs.screamingface.ai.other.example',
      'leaderboard.screamingface.ai',
    ]) {
      const result = visit(`?plausible_ignore=${value}&return=1`, { host })
      assert.equal(result.values.has('plausible_ignore'), value === '1')
      assert.deepEqual(result.redirects, [])
    }
  })
}

test('docs ignores absent or invalid opt-out values without touching storage or navigating', () => {
  for (const search of [
    '',
    '?return=1',
    '?plausible_ignore=&return=1',
    '?plausible_ignore=true&return=1',
    '?plausible_ignore=2&return=1',
  ]) {
    const result = visit(search)
    assert.deepEqual(result.writes, [])
    assert.deepEqual(result.redirects, [])
  }
})
