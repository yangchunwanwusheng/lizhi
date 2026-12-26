// 仅访问离线测试实例，记忆读写与清理接口全部在浏览器内模拟。
import assert from 'node:assert/strict'
import path from 'node:path'
import { chromium } from 'playwright'

const root = new URL(process.env.PRODUCT_URL || 'http://127.0.0.1:19131/')
assert.ok(['127.0.0.1', 'localhost'].includes(root.hostname))
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge', headless: true })
const page = await browser.newPage({ viewport: { width: 1366, height: 960 } })
page.setDefaultTimeout(12000)
const errors = []
page.on('pageerror', error => errors.push(error.message))
let mirror = false
let memories = []
let cleanup = []
let retries = 0
const receipt = { id: 'a'.repeat(32), updated_at: '2026-01-01T01:00:00Z', status: 'unconfirmed', reason: 'http_503' }
await page.route('**/*', async route => {
  const req = route.request()
  const url = new URL(req.url())
  if (url.origin !== root.origin) return route.abort()
  if (!url.pathname.startsWith('/api/studio/memory')) return route.continue()
  if (url.pathname === '/api/studio/memory-cleanup') return route.fulfill({ json: { remote_cleanup: cleanup } })
  if (url.pathname.startsWith('/api/studio/memory-cleanup/')) {
    assert.equal(req.method(), 'POST')
    assert.equal(url.pathname, `/api/studio/memory-cleanup/${receipt.id}/retry`)
    retries++
    cleanup[0] = { ...cleanup[0], status: 'accepted', reason: null }
    return route.fulfill({ json: { remote_sync: cleanup[0] } })
  }
  if (req.method() === 'GET') return route.fulfill({ json: { memories, remote_cleanup: cleanup } })
  if (req.method() === 'POST') {
    const mission_id = url.pathname.split('/').at(-1)
    memories = [{
      ...req.postDataJSON(), id: receipt.id, mission_id, backend: 'local-scoped-store',
      remote_sync: mirror ? receipt : { status: 'untracked' },
    }]
    return route.fulfill({ status: 201, json: memories[0] })
  }
  assert.equal(req.method(), 'DELETE')
  if (mirror) cleanup = [{ ...receipt, mission_id: memories[0].mission_id }]
  memories = []
  return route.fulfill({ json: { forgotten: true, id: receipt.id } })
})
const panel = page.getByRole('region', { name: '任务记忆' })
const button = name => panel.getByRole('button', { name, exact: true })
async function save(text) {
  await panel.getByRole('textbox', { name: '补充说明' }).fill(text)
  await button('写入记忆').click()
  await panel.getByText(text, { exact: true }).waitFor()
}

async function checkPanel(name) {
  await panel.scrollIntoViewIfNeeded()
  assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth + 1 && el.getBoundingClientRect().right <= innerWidth + 1))
  if (process.env.EVIDENCE_DIR) await panel.screenshot({ path: path.join(process.env.EVIDENCE_DIR, `${name}.png`) })
}

try {
  await page.goto(new URL('/?classic', root).href)
  await page.getByRole('button', { name: '先用示例体验' }).click()
  await page.getByRole('button', { name: /自适应决策面板/ }).click()
  await save('本地合成说明')
  assert.doesNotMatch(await panel.innerText(), /远端|重试清理/)
  await button('遗忘').click()
  await panel.getByText('本地已遗忘这条记忆。').waitFor()
  assert.doesNotMatch(await panel.innerText(), /远端|重试清理/)
  mirror = true
  await save('合成镜像说明')
  await panel.getByText(/远端写入待核对/).waitFor()
  await button('遗忘').click()
  await panel.getByText(/远端清理待核对/).waitFor()
  assert.equal(retries, 0)
  assert.doesNotMatch(await panel.innerText(), /合成镜像说明/)
  await checkPanel('classic-cleanup')
  await page.setViewportSize({ width: 390, height: 844 })
  await checkPanel('classic-cleanup-mobile')
  await button('重试清理').click()
  await button('重试清理').waitFor({ state: 'detached' })
  // 按钮先变成“正在核对”，回执到了才写结论，要等它出现。
  await panel.getByRole('listitem').getByText(/远端已受理清理请求/).waitFor()
  assert.equal(retries, 1)
  assert.doesNotMatch(await panel.innerText(), /已清除/)
  assert.deepEqual(errors, [])
  console.log('PASS classic-memory: local, unconfirmed, accepted, 1366px, 390px')
} finally {
  await browser.close()
}
