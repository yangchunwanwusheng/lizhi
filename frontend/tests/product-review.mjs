import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const live = process.env.ALLOW_SYNTHETIC_CLOUD_TEST === 'yes';
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const p = await browser.newPage({ viewport: { width: 1440, height: 962 } });
const btn = (name) => p.getByRole('button', { name, exact: true }).first();
const click = (name) => btn(name).click(),
  errors = [];
const requests = [];
p.on('request', (r) => {
  if (r.url().endsWith('/answer')) requests.push(r.postDataJSON());
});
p.on('pageerror', (e) => errors.push(e.message));
p.setDefaultTimeout(20000);
async function snap(name) {
  await p.waitForTimeout(280);
  if (process.env.EVIDENCE_DIR)
    await p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, 'review-' + name + '.png'), fullPage: true });
}
async function answer(value) {
  await p.getByRole('textbox', { name: '你的回答' }).fill(value);
  const sent = p.waitForResponse((r) => r.url().endsWith('/answer'));
  await click('发送');
  const event = await sent;
  assert.equal(event.status(), 200);
  await p.waitForFunction(() => !document.querySelector('.lz-input textarea')?.disabled);
  return event.json();
}
// 离线没有讲评。按页面约定的格式补一处缺口，只为验证"看到缺口一下就能重答"。
async function withOneGap(route) {
  const response = await route.fetch();
  const data = await response.json();
  const turn = data.turns.find((t) => t.answer_position);
  const where = { turn_id: turn.turn_id, quote: turn.answer, offset: 0 };
  data.session_feedback = [{
    session_id: turn.session_id, version: 'feedback-v2', failures: [],
    turns: [{ ...where, grade: 'partial', skill: 'rag', note: '缺依据。' }],
    points: [{ ...where, excerpt: turn.answer, kind: 'gap', note: '缺依据。', practice: '今晚跑一次。', know: '', say: '', variant: '' }],
    conclusion: { level: 'close', headline: '有机会过，但有几处会被追住', basis: '能评的1问里：1问缺关键一步。',
      counts: { clear: 0, partial: 1, missing: 0, unsure: 0, void: 0 } },
  }];
  await route.fulfill({ response, json: data });
}
async function finish() {
  await click('结束');
  await click('确认结束');
  await p.getByRole('tab', { name: '本场结论' }).click();
  await p.locator('#verdict-title').waitFor();
  if (live) await p.locator('.verdict[data-level]').waitFor({ timeout: 35000 });
}
try {
  const status = await (await p.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(status.jiuwen_configured, live);
  await p.goto(url);
  await click('用示例项目体验');
  await click('开始面试');
  await answer('我负责超时后的工具重试和去重。');
  const chosen = await answer('当时没有做重放压测，只跑过一次端到端测试。');
  await answer('小组里我提交了索引部分的改动。');
  await finish();
  if (!live) {
    await p.route('**/api/studio/report/*', withOneGap);
    await p.reload();
    await click('重答这一问');
    await p.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === '重答内容');
    const chosenRow = p.locator('.lz-questions [aria-pressed="true"]');
    assert.ok(await chosenRow.isVisible());
    assert.equal(await chosenRow.locator('.ask').innerText(), await p.locator('#review-question').innerText());
    await p.unroute('**/api/studio/report/*', withOneGap);
    await p.reload();
    await p.getByRole('searchbox', { name: '搜索问题和回答' }).waitFor();
  }
  const field = p.getByRole('searchbox', { name: '搜索问题和回答' });
  await field.fill('重放压测');
  const matched = p.locator('.lz-questions button');
  assert.equal(await matched.count(), 1);
  await matched.first().click();
  await p.getByText('当时没有做重放压测，只跑过一次端到端测试。', { exact: true }).first().waitFor();
  await snap('search');
  await click('用这题加练3分钟');
  await p.getByText('原题加练 · 3分钟', { exact: true }).waitFor();
  await btn('开始面试').waitFor();
  await snap('setup');
  await click('开始面试');
  const prompt = p.locator('.lz-center h1');
  await prompt.waitFor();
  assert.equal(await prompt.innerText(), chosen.question.replaceAll('`', ''));
  const updated = await answer('当时我只模拟了一次响应丢失。下一步会并发提交相同请求，再到数据库核对记录数量。');
  assert.notEqual(updated.turn_id, chosen.turn_id);
  assert.notEqual(updated.session_id, chosen.session_id);
  await finish();
  await p.getByText('上次回答', { exact: true }).waitFor();
  const box = await p.locator('.rehearsal-comparison').innerText();
  assert.match(box, /没有做重放压测/);
  assert.match(box, /模拟了一次响应丢失/);
  await snap('compare');
  // 请求被浏览器阻断时依然能在当前页恢复，不把读取故障显示成空场次。
  const cdp = await p.context().newCDPSession(p);
  await cdp.send('Network.enable');
  await cdp.send('Network.setBlockedURLs', { urls: ['*/api/studio/report/*'] });
  await p.reload();
  await btn('重新读取复盘').waitFor();
  assert.doesNotMatch(await p.locator('.lz-board').innerText(), /文件太大|本场还没有已提交的回答/);
  await cdp.send('Network.setBlockedURLs', { urls: [] });
  await click('重新读取复盘');
  await p.getByText('上次回答', { exact: true }).waitFor();
  await cdp.detach();
  await p.reload();
  await p.getByText('上次回答', { exact: true }).waitFor();
  await click('返回原场次');
  assert.match(await p.locator('.lz-detail').innerText(), /没有做重放压测/);
  assert.equal(requests.length, 4);
  assert.deepEqual(errors, []);
  console.log('PASS • search, bind one question to 3 min, independent answers, compare, resume', live);
} catch (e) {
  console.log(errors, (await p.locator('body').innerText()).slice(-406));
  await snap('error');
  throw e;
} finally {
  await browser.close();
}
