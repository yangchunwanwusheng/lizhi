import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';
import { readFile } from 'node:fs/promises';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const p = await browser.newPage({ viewport: { width: 1400, height: 920 } });
p.setDefaultTimeout(12000);
const errors = [];
p.on('pageerror', (e) => errors.push(e.message));
const btn = (name) => p.getByRole('button', { name, exact: true }).first();
const click = (name) => btn(name).click();
const shot = async (name) => {
  await p.waitForTimeout(200);
  assert.equal(await p.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  if (process.env.EVIDENCE_DIR) {
    await p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, name + '.png'), fullPage: true });
  }
};
async function speak(line) {
  const input = p.getByRole('textbox', { name: '你的回答' });
  await input.fill(line);
  const response = p.waitForResponse((r) => r.url().endsWith('/answer'));
  await click('发送');
  const r = await response;
  assert.equal(r.status(), 200);
  await p.waitForFunction(() => !document.querySelector('.lz-input textarea')?.disabled);
  return r.json();
}
try {
  const settings = await (await p.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(settings.jiuwen_configured, false, 'Run against an isolated, offline instance');
  await p.goto(url);
  await click('用示例项目体验');
  await p.locator('.agenda-open').click();
  await p.getByRole('dialog').waitFor();
  const stages = p.locator('[data-stage]');
  const names = await stages.evaluateAll((nodes) => nodes.map((n) => n.getAttribute('data-stage')));
  for (const id of names)
    if (!['intro', 'questions'].includes(id)) {
      await p.locator('[data-stage="' + id + '"] button[aria-label^="移除"]').click();
    }
  await click('保存安排');
  await click('开始面试');
  const original = await speak('我写了去重校验，实际只测了单个进程。');
  assert.equal(original.stage_id, 'intro');
  await click('更多');
  await click('下一环节');
  await click('确认切换');
  await p
    .locator('.lz-room h1')
    .filter({ hasText: /还有|了解|想问/ })
    .waitFor();
  const leave = btn('结束并复盘');
  assert.ok(await leave.isVisible(), '末轮反问允许直接结束，不必把没有问题当作反问发送');
  const answers = [];
  p.on('request', (request) => {
    if (request.url().endsWith('/answer')) answers.push(request.url());
  });
  await p.setViewportSize({ width: 390, height: 710 });
  await shot('closing-mobile');
  await leave.focus();
  await p.keyboard.press('Enter');
  await btn('确认结束').waitFor();
  await click('继续作答');
  assert.equal(answers.length, 0, '取消收尾不创建反问记录');
  await p.setViewportSize({ width: 1400, height: 920 });
  const first = '入职以后第一份代码由谁审查？';
  const second = '线上出问题时，新人会独立值班吗？';
  const question = await speak(first);
  assert.equal(question.stage_id, 'questions');
  assert.equal(question.reply_source, 'unknown');
  await speak(second);
  assert.equal(answers.length, 2);
  await click('结束');
  await click('确认结束');
  const records = p.locator('#view-records');
  const openRecords = async () => {
    await p.getByRole('tab', { name: '证据与记录' }).click();
    await records.waitFor();
  };
  await openRecords();
  assert.match(await records.locator('.recap-meta').innerText(), /1次作答\s*·\s*2次反问/);
  assert.equal(await records.locator('.ask-mark:visible').count(), 2);
  await records.locator('.ask-mark').last().click();
  const detail = p.locator('.lz-detail');
  assert.match(await detail.innerText(), /候选人反问 · 待确认/);
  assert.ok((await detail.innerText()).includes(second));
  assert.equal(await btn('保存重答').count(), 0);
  assert.equal(await btn('用这题加练3分钟').count(), 0);
  assert.equal(await detail.getByText('换个场景试试').count(), 0);
  const exportFile = p.waitForEvent('download');
  await click('导出笔记');
  const text = await readFile(await (await exportFile).path(), 'utf8');
  assert.match(text, /## 待向招聘方确认/);
  for (const q of [first, second]) assert.ok(text.includes('- [ ] ' + q));
  for (const q of [first, second]) assert.ok(text.includes('- 我问：' + q));
  assert.equal(text.match(/^- 回应（[^）]+）：/gm)?.length, 2, '每个反问都带上面试官的回应和出处');
  await shot('questions');
  await p.setViewportSize({ width: 390, height: 844 });
  await shot('questions-mobile');
  const selectionVisible = await p.locator('.turn-list').evaluate((nav) => {
    const item = nav.querySelector('.lz-questions [aria-pressed="true"]').getBoundingClientRect();
    const toolbar = nav.querySelector('.finder').getBoundingClientRect();
    const box = nav.getBoundingClientRect();
    return toolbar.top <= box.top + 2 && item.top >= toolbar.bottom - 1 && item.bottom <= box.bottom + 1;
  });
  assert.ok(selectionVisible, 'selected question must remain visible after a narrow layout change');
  await openRecords();
  assert.ok(
    await records
      .locator('.recap-meta')
      .evaluate((el) => el.offsetHeight > 0 && el.offsetHeight <= parseFloat(getComputedStyle(el).lineHeight) + 1),
  );
  await p.reload();
  await records.waitFor();
  assert.match(await records.locator('.recap-meta').innerText(), /1次作答\s*·\s*2次反问/);
  await p.getByRole('tab', { name: '逐题回看' }).click();
  await p.locator('.lz-questions button').first().click();
  await btn('保存重答').waitFor();
  assert.deepEqual(errors, []);
  console.log(
    'PASS • separate questions, original answers, checklist export, no scoring or practice, mobile and reload',
  );
} catch (e) {
  console.log(errors, (await p.locator('body').innerText()).slice(-500));
  await shot('questions-failure');
  throw e;
} finally {
  await browser.close();
}
