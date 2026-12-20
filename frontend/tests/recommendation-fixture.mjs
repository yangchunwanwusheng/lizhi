import assert from 'node:assert/strict';
import path from 'node:path';
import fs from 'node:fs/promises';
import { chromium } from 'playwright';
const origin = new URL(process.env.PRODUCT_URL || 'http://127.0.0.1:19132/');
assert.equal(origin.hostname, '127.0.0.1');
const out = process.env.EVIDENCE_DIR;
assert.ok(out);
await fs.mkdir(out, { recursive: true });
const browser = await chromium.launch({ channel: 'msedge' }),
  page = await browser.newPage({ viewport: { width: 820, height: 900 } });
const calls = [],
  errors = [];
page.on('pageerror', (e) => errors.push(e.message));
await page.route('**/*', async (route) => {
  const r = route.request(),
    u = new URL(r.url());
  if (u.origin !== origin.origin) return route.abort();
  if (!u.pathname.startsWith('/api/')) return route.continue();
  if (u.pathname !== '/api/studio/interview-plan/fixture') {
    errors.push(u.pathname);
    return route.abort();
  }
  const req = r.postDataJSON();
  calls.push(req.live.practice);
  const oral = {
      id: 'knowledge',
      title: '岗位基础',
      host: '技术面试官',
      weight: 6,
      reason: '讨论岗位',
      opening: '问题',
    },
    code = {
      id: 'code',
      title: '独立编程',
      host: '技术面试官',
      weight: 9,
      reason: '用《示例训练题》验证判断。你也可以选口述。',
      opening: '问题',
      lab_title: '示例训练题',
      lab_id: 'demo',
    };
  return route.fulfill({
    json: {
      options: req.live.practice === 'code' ? [oral, code] : [oral],
      stages:
        req.live.practice === 'code'
          ? [
              { id: 'knowledge', minutes: 30 },
              { id: 'code', minutes: 15 },
            ]
          : [{ id: 'knowledge', minutes: 45 }],
      material: { origin: 'role', claim: '', repository: '', commit: '', previous: null },
      ai_available: false,
    },
  });
});
try {
  await page.goto(new URL('/tests/recommendation-fixture.html', origin).href);
  await page.getByText('推荐安排 · 1个环节').waitFor();
  await page.getByRole('button', { name: /调整环节/ }).click();
  assert.equal(await page.getByRole('button', { name: '添加独立编程' }).count(), 0);
  await page.getByRole('button', { name: '取消调整' }).click();
  await page.getByLabel('实战方式').selectOption('code');
  await page.getByText('本场实战题 · 《示例训练题》').waitFor();
  assert.equal((await page.evaluate(() => window.chosenPlan)).live.practice, 'code');
  await page.getByRole('button', { name: /调整环节/ }).click();
  assert.match(await page.locator('[data-stage="code"]').innerText(), /实战题 · 示例训练题/);
  await page.screenshot({ path: path.join(out, 'explicit-820.png'), fullPage: true });
  await page.getByRole('button', { name: '取消调整' }).click();
  await page.getByLabel('实战方式').selectOption('oral');
  await page.getByText('推荐安排 · 1个环节').waitFor();
  assert.equal(await page.getByText('本场实战题', { exact: false }).count(), 0);
  assert.equal((await page.evaluate(() => window.chosenPlan)).live.practice, 'oral');
  assert.deepEqual(calls, ['auto', 'code', 'oral']);
  assert.deepEqual(errors, []);
  console.log('PASS Edge：自动无题、明确选题可见、切换口述，受控API');
} finally {
  await browser.close();
}
