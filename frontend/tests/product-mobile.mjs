import { chromium } from 'playwright';
import path from 'node:path';
import assert from 'node:assert/strict';
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const p = await browser.newPage({
  viewport: { width: 390, height: 844 },
  deviceScaleFactor: 1,
  isMobile: true,
  hasTouch: true,
});
p.setDefaultTimeout(15000);
const errors = [];
p.on('pageerror', (e) => errors.push(e.message));
const btn = (name) => p.getByRole('button', { name, exact: true }).first(),
  click = (name) => btn(name).click();
const shot = async (t) => {
  await p.waitForTimeout(250);
  if (process.env.EVIDENCE_DIR)
    await p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, 'phone-' + t + '.png') });
  assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), t + ' overflow');
};
try {
  assert.equal(new URL(url).hostname, '127.0.0.1');
  const ready = await (await p.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(ready.llm_configured, false);
  await p.goto(url);
  await btn('用示例项目体验').waitFor();
  await shot('home');
  await click('粘贴经历或填写意向岗位');
  await p.getByLabel('目标岗位').fill('产品分析师');
  await p.getByLabel('目标公司').fill('练习团队');
  await p.getByPlaceholder(/项目背景/).fill('在预约系统中核对取消记录。');
  await p.getByPlaceholder('粘贴招聘要求').fill('分析重复预约和使用情况。');
  await p.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  assert.ok(await p.evaluate(() => scrollY > 0));
  await click('准备面试');
  const heading = p.getByRole('heading', { name: '确认面试档案' });
  await heading.waitFor();
  await shot('prepared');
  assert.equal(await p.evaluate(() => scrollY), 0);
  assert.ok(await heading.evaluate((el) => document.activeElement === el));
  await click('返回修改材料');
  await click('用示例项目体验');
  await click('选择练习方式');
  await shot('agenda');
  for (const n of [30, 40, 60, 45]) {
    await click(n + '分钟');
    await p.locator('.agenda-open').click();
    const chosen = await p
      .getByRole('dialog')
      .getByRole('spinbutton')
      .evaluateAll((nodes) => nodes.map((n) => Number(n.value)));
    assert.equal(
      chosen.reduce((a, b) => a + b, 0),
      n,
    );
    if (n === 40) await shot('modules');
    await click('取消调整');
  }
  await p.getByRole('button', { name: /15分钟/ }).click();
  await p.getByLabel('练习轮次').selectOption('hr');
  await p.locator('.agenda-open').click();
  assert.deepEqual(await p.locator('[data-stage]').evaluateAll((nodes) => nodes.map((node) => node.dataset.stage)), [
    'match',
    'questions',
  ]);
  await click('保存安排');
  await click('开始面试');
  await p.locator('.lz-room h1').waitFor();
  await shot('room');
  for (const width of [320, 390]) {
    await p.setViewportSize({ width, height: 568 });
    await shot('room-short-' + width);
    for (const name of ['暂停', '结束', '更多']) {
      const rect = await btn(name).boundingBox();
      assert.ok(rect && rect.y >= 0 && rect.y + rect.height <= 568, width + 'px: ' + name + ' 超出首屏');
    }
  }
  // 题面再长，页脚也留在首屏，中间能滚到回答框。
  await p.setViewportSize({ width: 390, height: 844 });
  await p.locator('.lz-room h1').evaluate((h) => { h.dataset.was = h.style.paddingBottom; h.style.paddingBottom = '700px'; });
  const pause = await btn('暂停').boundingBox();
  assert.ok(pause.y + pause.height <= 844, '题面很长时暂停也在首屏');
  await p.getByRole('textbox', { name: '你的回答' }).scrollIntoViewIfNeeded();
  await p.locator('.lz-room h1').evaluate((h) => { h.style.paddingBottom = h.dataset.was; });
  await p.getByRole('textbox', { name: '你的回答' }).fill('我对应用开发有兴趣，负责校内项目。');
  await click('发送');
  await p.getByText(/第2问/).waitFor();
  await click('结束');
  await click('确认结束');
  await p.locator('.lz-report').waitFor();
  await shot('results');
  await click('实战练习');
  await p.locator('#wb-task').selectOption('agent-python-idempotent-deliveries');
  await shot('catalog');
  await click('开始练习');
  const editor = p.getByRole('textbox', { name: '代码编辑器' });
  await editor.waitFor();
  await shot('editor');
  const code =
    'def process_deliveries(records):\n' +
    Array(58)
      .fill('    # ' + '1234567890'.repeat(9))
      .join('\n') +
    '\n    return [[],[]]\n';
  await editor.fill(code);
  await editor.evaluate((e) => {
    e.scrollLeft = 230;
    e.scrollTop = e.scrollHeight;
  });
  await p.waitForTimeout(200);
  const metrics = await p.evaluate(() => {
    const edit = document.querySelector('#codeEditor'),
      ink = document.querySelector('.code-ink');
    return {
      ink: ink.textContent === edit.value,
      dx: Math.abs(ink.scrollLeft - edit.scrollLeft),
      dy: Math.abs(ink.scrollTop - edit.scrollTop),
    };
  });
  console.log('scroll', metrics);
  assert.ok(metrics.ink && metrics.dx < 2 && metrics.dy < 2);
  await shot('scroll');
  assert.deepEqual(errors, []);
  console.log('PASS • compact intake, four lengths, HR round, review and mobile editor');
} catch (e) {
  console.log((await p.locator('body').innerText()).slice(-353), errors);
  await shot('error');
  throw e;
} finally {
  await browser.close();
}
