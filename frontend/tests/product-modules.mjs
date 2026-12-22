import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import path from 'node:path';
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const p = await browser.newPage({ viewport: { width: 1440, height: 940 } });
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
const errors = [];
const btn = (name) => p.getByRole('button', { name, exact: true });
const shot = async (label) => {
  await p.waitForTimeout(300);
  if (process.env.EVIDENCE_DIR)
    await p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, label + '.png'), fullPage: true });
  assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), label + ' overflow');
};
const click = (name) => btn(name).first().click();
const submit = async (answer) => {
  await p.getByRole('textbox', { name: '你的回答' }).fill(answer);
  const req = p.waitForResponse((r) => r.url().endsWith('/answer'));
  await click('发送');
  const res = await req;
  assert.equal(res.status(), 200);
  return await res.json();
};
p.setDefaultTimeout(16000);
p.on('pageerror', (e) => errors.push(e.message));
try {
  await p.goto(url);
  await click('用示例项目体验');
  await p.locator('.agenda-open').click();
  await p.getByRole('dialog').waitFor();
  await shot('modules');
  const stages = p.locator('[data-stage]');
  assert.ok((await stages.count()) >= 6);
  await click('移除源码推演');
  await click('移除自我介绍');
  await click('添加源码推演');
  await click('上移源码推演');
  await click('恢复推荐');
  const names = await stages.evaluateAll((nodes) => nodes.map((n) => n.getAttribute('data-stage')));
  for (const id of names)
    if (!['knowledge', 'code', 'questions'].includes(id))
      await p.locator('[data-stage="' + id + '"] button[aria-label^="移除"]').click();
  await click('保存安排');
  const created = p.waitForResponse(
    (r) => /interview-session\/[a-f0-9]+$/.test(r.url()) && r.request().method() === 'POST',
  );
  await click('开始面试');
  const s = await (await created).json();
  assert.deepEqual(
    s.agenda.plan.stages.map((x) => x.id),
    ['knowledge', 'code', 'questions'],
  );
  assert.equal(
    s.agenda.plan.stages.reduce((a, s) => a + s.minutes, 0),
    45,
  );
  await submit('我们使用数据库唯一约束，打算通过重复投递验证是否多执行。');
  if (!(await btn('进入代码实战').isVisible())) {
    await p.waitForTimeout(500);
    if (!(await btn('进入代码实战').isVisible())) await submit('我想试一下写代码用两个输入来验证。');
  }
  await click('进入代码实战');
  const editor = p.getByRole('textbox', { name: '代码编辑器' });
  await editor.waitFor();
  assert.match(await editor.inputValue(), /process_deliveries/);
  await editor.press('Escape');
  await p.keyboard.press('Tab');
  assert.equal(await editor.evaluate((el) => el === document.activeElement), false, 'keyboard can leave editor');
  const run = p.getByRole('button', { name: /运行全部样例/ });
  await run.click();
  await p.locator('.verdict-code').waitFor();
  assert.match(await p.locator('#runnerBody').innerText(), /解答错误/);
  await shot('starter-wrong');
  await click('完整试判');
  await p.getByText(/隐藏用例通过/).waitFor();
  assert.match(await p.locator('#runnerBody').innerText(), /完整试判/);
  await click('测试用例');
  const custom = p.getByLabel(/当前输入 · JSON参数数组/);
  const expected = p.getByLabel(/期望输出 · 留空仅运行/);
  await custom.fill('bad');
  await click('调试运行');
  await p.getByText('输入有误', { exact: true }).waitFor();
  assert.equal(await p.locator('.verdict-label').innerText(), '自定义样例');
  assert.equal(await p.locator('.stale-note').count(), 0);
  await click('测试用例');
  await custom.fill('[[]]');
  await expected.fill('');
  await p.reload();
  await editor.waitFor();
  assert.equal(await custom.inputValue(), '[[]]');
  assert.equal(await expected.inputValue(), '');
  await click('调试运行');
  await p.getByText(/不判断对错/).waitFor();
  assert.equal(await p.locator('.verdict-count').count(), 0);
  const source = [
    'def process_deliveries(records):',
    '    seen = {}',
    '    results, effects = [], []',
    '    for task, rid, fp in records:',
    '        key = (task, rid)',
    '        if key in seen:',
    "            results = results + ['replay' if fp == seen[key] else 'conflict']",
    '        else:',
    '            seen[key] = fp',
    "            results = results + ['accept']",
    '            effects = effects + [[task, rid, fp]]',
    '    return [results, effects]',
  ].join('\n');
  await editor.fill(source);
  await p.getByText(/已修改，以下是/).waitFor();
  const full = p.waitForResponse((r) => r.url().endsWith('/run'));
  await click('完整试判');
  const judged = await (await full).json();
  assert.equal(judged.verdict, 'AC');
  await shot('correct-full');
  await click('提交面试官');
  const confirmation = p.getByRole('dialog', { name: /确认提交给面试官/ });
  await confirmation.waitFor();
  assert.ok(await btn('取消').evaluate((el) => document.activeElement === el));
  await p.keyboard.press('Escape');
  await confirmation.waitFor({ state: 'hidden' });
  assert.ok(await btn('提交面试官').evaluate((el) => document.activeElement === el));
  await click('提交面试官');
  await click('确认提交');
  await p.locator('.lz-room h1').waitFor();
  await shot('back-from-code');
  assert.match(await p.locator('.lz-room h1').innerText(), /通过|覆盖/);
  await submit('测试只覆盖单进程顺序输入，还要测持久化和并发。');
  await click('结束');
  await click('确认结束');
  await btn('保存重答').waitFor();
  await shot('final');
  assert.deepEqual(errors, []);
  console.log('PASS • choice, time, 2 branches of judge, stale state, real handback and review', judged.total_count);
} catch (e) {
  console.log('errors', errors);
  console.log((await p.locator('body').innerText()).slice(-560));
  await shot('modules-failure');
  throw e;
} finally {
  await browser.close();
}
