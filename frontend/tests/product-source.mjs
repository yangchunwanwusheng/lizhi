// 只在隔离实例向原题提交自造单函数和两个期望。外部推理必须显式开启。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
const live = process.env.ALLOW_SYNTHETIC_CLOUD_TEST === 'yes';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const page = await browser.newPage({ viewport: { width: 1440, height: 980 } });
page.setDefaultTimeout(25000);
const btn = (name) => page.getByRole('button', { name, exact: true }).first();
const click = (name) => btn(name).click();
async function shot(file) {
  await page.waitForTimeout(300);
  if (process.env.EVIDENCE_DIR)
    await page.screenshot({ path: path.join(process.env.EVIDENCE_DIR, 'source-' + file + '.png'), fullPage: true });
}
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
try {
  const readiness = await (await page.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(readiness.jiuwen_configured, live);
  await page.goto(url);
  const file = 'def retry(code):\n    return code < 600\n\nassert retry(599) == True\nassert retry(600) == True\n';
  await page
    .locator('input[type=file]')
    .setInputFiles({ name: 'retry.py', mimeType: 'text/x-python', buffer: Buffer.from(file) });
  await click('粘贴经历或填写意向岗位');
  await page.getByLabel('目标岗位').fill('后端工程师');
  await page.getByPlaceholder(/项目背景/).fill('项目：投递助手。我的工作是为临时失败设计重试规则。');
  await click('准备面试');
  await page.getByRole('button', { name: /3分钟/ }).click();
  await page.getByText(/已识别可独立运行/).waitFor();
  await shot('prepare');
  await click('开始面试');
  await click('用样例核对预测');
  const dialog = page.getByRole('dialog', { name: '核对原函数' });
  await dialog.waitFor();
  assert.ok(await btn('运行并提交预测').isDisabled());
  const radio = dialog.getByLabel('全部通过');
  assert.ok((await radio.boundingBox()).width < 28, 'radio should not compress its label');
  await radio.check();
  await shot('predict');
  const received = page.waitForResponse((r) => r.url().endsWith('/answer'));
  await click('运行并提交预测');
  const result = await (await received).json();
  assert.equal(result.source_check?.matches_prediction, false);
  assert.equal(result.source_check?.passed_count, 1);
  await page
    .getByText(/项目样例2 · 预期 True，实际 False/)
    .first()
    .waitFor();
  assert.equal(await btn('用样例核对预测').count(), 0);
  await shot('observation');
  const explanation = page.waitForResponse((r) => r.url().endsWith('/answer'));
  await page
    .getByRole('textbox', { name: '你的回答' })
    .fill('对第二个样例我判断错了，代码用小于，六百本身不会进入重试。');
  await click('发送');
  const next = await (await explanation).json();
  assert.equal(next.verdict, 'ungraded');
  if (live) assert.deepEqual(next.evidence_ids, ['run']);
  await click('结束');
  await click('确认结束');
  await page.locator('.lz-report').waitFor();
  if (live) await page.locator('.recap-grid').waitFor();
  const comparison = page.locator('.source-comparison');
  await comparison.waitFor();
  assert.equal(await comparison.getAttribute('open'), null, '回执默认折叠');
  await comparison.locator('summary').click();
  const check = result.source_check;
  const difference = check.tests.find((item) => !item.passed && typeof item.expected_preview === 'string' && typeof item.actual_preview === 'string');
  assert.ok(difference, '真实执行应包含失败样例');
  const shown = await comparison.innerText();
  if (live && !shown.includes('你的预测')) {
    // 只有实际绑定到同一题的重点才能省略重复数据。另一个端到端断言核对真正显示的计数。
    const priority = await page.locator('.coach-reading').innerText();
    assert.ok(priority.includes('你预测全部通过'));
    assert.ok(priority.includes('共运行' + check.total_count + '项，通过' + check.passed_count + '项，与预测不同'));
  } else {
    assert.match(shown, /你的预测：全部通过/);
    assert.ok(shown.includes(check.passed_count + '/' + check.total_count + '项通过'));
  }
  assert.ok((await comparison.innerText()).includes(`${difference.name} · 预期 ${difference.expected_preview}，实际 ${difference.actual_preview}`));
  for (const width of [390, 820]) {
    await page.setViewportSize({ width, height: 960 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await comparison.scrollIntoViewIfNeeded();
    await shot(`comparison-${width}`);
  }
  await comparison.getByRole('button', { name: '回看原话' }).click();
  assert.match(await page.locator('.lz-detail').innerText(), /核对|源码|函数/);
  await page.locator('.lz-questions button').first().click();
  await page
    .getByText(/与实测不同/)
    .first()
    .waitFor();
  await shot('report');
  await page.reload();
  await page
    .getByText(/与实测不同/)
    .first()
    .waitFor();
  assert.deepEqual(errors, []);
  console.log('PASS • local file, explicit prediction, same-source execution, followup, history', live);
} catch (e) {
  console.log((await page.locator('body').innerText()).slice(-650), errors);
  await shot('failure');
  throw e;
} finally {
  await browser.close();
}
