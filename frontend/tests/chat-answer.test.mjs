import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

test('financial replies render formatting and preserve evidence references', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    optimizeDeps: { noDiscovery: true },
  })
  try {
    const { ChatAnswer } = await server.ssrLoadModule('/src/components/ChatAnswer.tsx')
    const render = text => renderToStaticMarkup(createElement(ChatAnswer, { text }))
    const answer = render([
      '**Financial Performance Summary:**', '',
      '*   **FY2022:** Revenue was USD 82,000,000 [6, 7, 8].',
      '*   **FY2023:** Revenue was USD 105,000,000 [1, 2, 3].',
      '', '**Balance Sheet Overview:**',
      '*   **FY2024:** Current assets were USD 42,000,000 [4, 5].',
    ].join('\n'))
    assert.match(answer, /<strong>Financial Performance Summary:<\/strong>/)
    assert.match(answer, /<li><strong>FY2022:<\/strong>/)
    assert.equal(answer.match(/<li>/g)?.length, 3)
    assert.ok(answer.includes('USD 82,000,000 [6, 7, 8]'))
    assert.ok(!answer.includes('**'))
    assert.match(render('Metric | Value\n--- | ---\nDebt | 3.40x'), /<td>3\.40x<\/td>/)
    assert.match(render('**[[1]]** *annual_report.xlsx*'), /<strong>\[\[1\]\]<\/strong>/)
    assert.match(render('1. First\n2. Second'), /<ol>/)
    assert.match(render('Value = 2 * 3'), /2 \* 3/)
    const untrusted = render('<b>example</b> ![image](https://example.org/img) [link](https://example.org)')
    assert.doesNotMatch(untrusted, /<(img|a|b)\b/)
  } finally {
    await server.close()
  }
})
