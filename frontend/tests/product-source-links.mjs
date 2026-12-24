// 只模拟外部网页和仓库读取。档案使用本地服务真实保存、回读。
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/'
assert.equal(new URL(url).hostname, '127.0.0.1')
const bad = 'https://example.invalid/jobs/12345'
const good = 'https://example.org/job'
const repo = 'https://github.com/example/demo'
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' })
try {
  assert.equal((await (await fetch(url + 'api/system/ready')).json()).llm_configured, false)
  for (const [name, links] of [['失败', [bad]], ['混合', [bad, good]], ['仓库', [repo, bad]], ['配额', Array.from({length: 7}, (_, i) => good + i)]]) {
    const page = await browser.newPage()
    page.setDefaultTimeout(10000)
    const click = text => page.getByRole('button', { name: text, exact: true }).first().click()
    let reads = 0
    await page.route('**/dossiers/page', route => {
      reads++
      return route.request().postDataJSON().url === bad
        ? route.fulfill({ status: 422, json: { detail: '网页无法读取。' } })
        : route.fulfill({ json: { kind: 'jd', title: '交付岗位', text: '负责订单交付。' } })
    })
    await page.route('**/api/studio/repositories/**', route => {
      const scan = { scan_id: 'demo-scan', repo_url: repo, repository: 'demo', commit: '12345678',
        audits: [{ evidence: [{ path: 'app.py', line_start: 1, excerpt: 'pass' }] }] }
      if (route.request().url().includes('/snapshot/')) return route.fulfill({ json: scan })
      if (route.request().method() === 'POST') return route.fulfill({ json: {} })
      return route.fulfill({ json: [{ id: 'demo', url: repo, status: 'success', scan_id: scan.scan_id }] })
    })
    await page.goto(url)
    await page.getByLabel('粘贴链接').fill(links.join('\n'))
    await page.locator('.lz-more').click()
    await page.getByLabel('目标岗位').fill('后端工程师')
    await page.getByPlaceholder(/项目背景/).fill('项目：订单工具。个人职责：我负责订单重试。')
    await click('准备面试')
    const note = page.locator('.prep-note')
    await page.locator('.target-sheet').waitFor()
    const warning = await note.allTextContents()
    if (links.includes(bad)) assert.match(warning.join(''), /未能读取.*粘贴/)
    const firstReads = reads
    await click('返回修改材料')
    await click('准备面试')
    await page.locator('.target-sheet').waitFor()
    assert.deepEqual(await note.allTextContents(), warning)
    assert.equal(reads, firstReads)
    const sources = page.locator('details.sources').filter({ hasText: '来源与代码依据' })
    await sources.locator('summary').first().click()
    assert.ok(!(await sources.innerText()).includes(bad))
    if (links.includes(repo)) {
      await page.getByText('代码读好了，还没确认，这场不会问到。').waitFor()
      await page.getByLabel('把仓库关联到项目').selectOption({ index: 1 })
      await click('用来提问')
      await page.getByText('已关联 ·', { exact: false }).first().waitFor()
    }
    const save = async () => {
      const pending = page.waitForResponse(r => r.request().method() === 'PUT' && r.url().includes('/dossiers/'))
      await click('保存档案')
      const response = await pending
      assert.ok(response.ok(), '保存失败 ' + response.status())
      assert.ok(!response.request().postDataJSON().links.includes(bad))
      const headers = { authorization: response.request().headers().authorization }
      const saved = await page.request.get(url + 'api/studio/dossiers', { headers })
      assert.ok(saved.ok())
      await page.getByText(/上次保存/).first().waitFor()
      return (await saved.json()).items[0].profile
    }
    if (name === '配额') {
      const before = await save()
      assert.deepEqual(before.links, links)
      await page.reload()
      await click('返回修改材料')
      await page.getByText('沿用已保存的材料 · ' + (before.links.length + before.sources.length) + '项').waitFor()
      await page.getByLabel('粘贴链接').fill(good + '\n' + bad)
      await click('准备面试')
      await page.locator('.target-sheet').waitFor()
      assert.match(await note.innerText(), /未能读取/)
      assert.deepEqual((await save()).links, [...links, good])
      console.log('保存七条后再加一条成功和一条失败，通过')
      await page.close()
      continue
    }
    if (links.length > 1) {
      const link = sources.locator('a').first()
      assert.equal(await link.getAttribute('target'), '_blank')
      assert.equal(await link.getAttribute('rel'), 'noopener noreferrer')
      assert.equal(await link.getAttribute('href'), links.includes(repo) ? repo : good)
      if (links.includes(good)) assert.deepEqual((await save()).links, [good])
      await sources.getByRole('button', { name: '移除链接' }).click()
      assert.equal(await page.locator('.page-picker, .source-queue, .source-link').count(), 0)
    }
    const saved = await save()
    assert.deepEqual(saved.links, [])
    assert.ok(!saved.scan_id && !saved.projects.some(p => p.repository_scan || p.repository_url))
    assert.ok(!saved.sources.includes('交付岗位'))
    await click('返回修改材料')
    assert.ok(!(await page.getByLabel('粘贴链接').inputValue()).includes(good))
    console.log(name, '通过')
    await page.close()
  }
} finally {
  await browser.close()
}
