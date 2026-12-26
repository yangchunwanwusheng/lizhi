import { chromium } from 'playwright';
import path from 'node:path';
import assert from 'node:assert/strict';
const env = process.env;
const live = env.ALLOW_SYNTHETIC_CLOUD_TEST === 'yes';
const base = env.PRODUCT_URL || 'http://127.0.0.1:19113/';
const browser = await chromium.launch({ channel: env.BROWSER_CHANNEL || 'msedge', headless: true });
const p = await browser.newPage({ viewport: { width: 1440, height: 975 } });
const problems = [];
p.setDefaultTimeout(18000);
p.on('pageerror', (e) => problems.push(e.message));
p.on('response', (r) => {
  if (r.status() >= 400) problems.push(String(r.status()) + ' ' + new URL(r.url()).pathname);
});
const button = (name) => p.getByRole('button', { name, exact: true }).first();
const shot = async (tag) => {
  await p.waitForTimeout(250);
  if (env.EVIDENCE_DIR) await p.screenshot({ path: path.join(env.EVIDENCE_DIR, tag + '.png'), fullPage: true });
  const overflow = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  assert.ok(overflow < 2, tag + ' overflow ' + overflow);
};
const click = (text) => button(text).click();
const response = async (regex, trigger) => {
  const pending = p.waitForResponse((r) => regex.test(r.url()) && r.request().method() !== 'GET', { timeout: 42000 });
  await trigger();
  const r = await pending;
  assert.ok(r.ok(), r.status() + ' ' + r.url());
  return r.json();
};
const targetMaterials = [
  {
    name: '项目经历.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from(
      '项目：智能订单助手。我的工作是给订单工具的超时重试加上幂等检查。我负责后端接口，检索由同事负责。主要使用Python、Redis和数据库事务。',
    ),
  },
  {
    name: '商品平台岗位要求.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('负责订单系统的幂等与重试。\n熟悉Python和数据库事务。\n优化搜索排序。'),
  },
];
try {
  const state = await p.request.get(base + 'api/system/ready');
  assert.equal((await state.json()).jiuwen_configured, live, 'Mismatch between fixture and cloud authorization');
  await p.goto(base);
  await p.locator('input[type=file]').setInputFiles(targetMaterials);
  assert.equal(await p.getByLabel('商品平台岗位要求.txt 材料类别').inputValue(), 'jd');
  await click('粘贴经历或填写意向岗位');
  await p.getByLabel('目标公司').fill('星海科技（模拟）');
  await p.getByLabel('目标岗位').fill('后端开发');
  if (live) await p.getByText(/使用云模型整理材料/).click();
  await click('准备面试');
  await button('开始面试').waitFor({ timeout: 35000 });
  await p.getByLabel('适用于所有项目的限制').fill('没有负责搜索和排序，只做订单服务。');
  await p.locator('.spec').first().click();
  await shot('intake');
  await response(/dossiers\/[0-9a-f]+$/, () => click('保存档案'));
  await button('复用档案，换个岗位').waitFor();
  const duplicate = await response(/\/copy$/, () => click('复用档案，换个岗位'));
  assert.equal(duplicate.profile.company, '');
  assert.equal(duplicate.profile.jd, '');
  assert.ok(duplicate.profile.projects.length);
  await p.getByLabel('公司', { exact: true }).fill('另一家企业（模拟）');
  await p.getByLabel('招聘要求', { exact: true }).fill('重试和去重，关注消息队列。');
  await p.locator('.spec').first().click();
  await p.getByRole('button', { name: /3分钟/ }).click();
  const session = await response(/interview-session\/[a-f0-9]+$/, () => click('开始面试'));
  assert.equal(session.agenda.plan.profile.company, '另一家企业（模拟）');
  assert.ok(!JSON.stringify(session.agenda.plan).includes('星海科技'));
  const box = p.getByRole('textbox', { name: '你的回答' });
  await box.fill('订单工具重试时使用的是单独的请求号。');
  const answer = await response(/\/answer$/, () => click('发送'));
  await p.getByText(/第2问/).waitFor();
  await click('面试安排与对话');
  await click('更正这次回答');
  await box.fill('我刚才没说完整，采用的是任务号加请求号的复合唯一键。相同指纹重放直接复用原来的结果。');
  const corrected = await response(/\/answer$/, () => click('发送'));
  assert.equal(corrected.correction_of, answer.turn_id);
  await p.getByText(/第2问/).waitFor();
  await click('结束');
  await click('确认结束');
  await p.getByRole('tablist', { name: '复盘内容' }).waitFor();
  if (live) await p.locator('.verdict[data-level]').waitFor({ timeout: 40000 });
  await shot('summary');
  await p.getByRole('tab', { name: '逐题回看' }).click();
  await button('保存重答').waitFor();
  await p.locator('.lz-questions button').last().click();
  await p
    .getByRole('textbox', { name: '重答内容' })
    .fill('对相同任务中的每次请求保存内容指纹。第一次写入返回成功，重放用原值，内容变化提示冲突。');
  const retry = await response(/\/practice$/, () => click('保存重答'));
  assert.ok(retry.id);
  const retried = p.locator('.comparison .pair p', { hasText: /^重答\s*对相同任务/ });
  await retried.waitFor();
  if (live) {
    const compare = await response(/notes\?retry_id=/, () => click('对比原答与重答'));
    assert.equal(compare.retry_id, retry.id);
    await p.getByText('变化', { exact: true }).waitFor();
  }
  await shot('retry');
  await p.reload();
  await retried.waitFor();
  await p.setViewportSize({ width: 390, height: 844 });
  await shot('phone-review');
  await p.setViewportSize({ width: 1400, height: 940 });
  await p
    .getByRole('button', { name: /独立复测 ·/ })
    .first()
    .click();
  const dialog = p.getByRole('dialog', { name: '独立复测' });
  const editor = dialog.getByRole('textbox', { name: '代码编辑器' });
  await editor.waitFor();
  assert.ok(!/`/.test(await dialog.locator('.task-text').innerText()), '题面里不露出反引号');
  // 行号和代码要在同一行上。通用输入框的外边距曾让代码低了半行多。
  assert.ok(await editor.evaluate((box) => Math.abs(box.getBoundingClientRect().top - box.parentElement.previousElementSibling.getBoundingClientRect().top) < 1), '行号和代码没对齐');
  await editor.click();
  await editor.press('Escape');
  assert.ok(await dialog.isVisible());
  assert.ok(await button('提交本次复测').evaluate((el) => el === document.activeElement));
  await shot('independent');
  const submission = await response(/\/labs\/run$/, () => click('提交本次复测'));
  assert.ok(submission.execution);
  await button('回到原题看对比').waitFor();
  assert.ok(await button('回到原题看对比').evaluate((button) => {
    const rect = button.getBoundingClientRect();
    const panel = button.closest('dialog').getBoundingClientRect();
    return rect.top >= panel.top && rect.bottom <= panel.bottom + 1;
  }), '判题结束后返回入口应在复测对话框可见范围内');
  await click('回到原题看对比');
  await p.locator('.receipts .submission-head').first().waitFor();
  await click('面试复盘');
  await p.locator('.lz-target').first().waitFor();
  assert.equal(await p.locator('.lz-target').count(), 2);
  await shot('targets');
  assert.deepEqual(problems, []);
  console.log(
    'PASS • file categories, application copy, corrections, report, retry, refresh, independent retest, two targets',
    live,
  );
} catch (e) {
  console.log((await p.locator('body').innerText()).slice(-550), problems);
  await shot('continuity-block');
  throw e;
} finally {
  await browser.close();
}
