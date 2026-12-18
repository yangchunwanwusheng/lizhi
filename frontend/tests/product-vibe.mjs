// 仅在隔离的本机服务上用虚构样例验证模型提案。显式开启后才执行计费请求。
import assert from 'node:assert/strict';
import path from 'node:path';
import { chromium } from 'playwright';
const host = new URL(process.env.PRODUCT_URL);
assert.equal(host.hostname, '127.0.0.1');
assert.equal(process.env.ALLOW_SYNTHETIC_CLOUD_TEST, 'yes');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const page = await browser.newPage({ viewport: { width: 1440, height: 920 } });
page.setDefaultTimeout(30000);
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
const button = (name) => page.getByRole('button', { name, exact: true });
const click = (name) => button(name).click();
async function shot(file) {
  if (process.env.EVIDENCE_DIR) await page.screenshot({ path: path.join(process.env.EVIDENCE_DIR, file + '.png') });
}
const response = (fragment) =>
  page.waitForResponse((r) => r.url().endsWith('/api/workbench/' + fragment) && r.request().method() === 'POST');
try {
  await page.goto(host.href);
  await click('实战练习');
  await page.locator('#wb-task').selectOption('agent-python-idempotent-deliveries');
  await page.locator('#wb-mode').selectOption('vibe');
  await click('开始练习');
  await page.locator('.vibe-panel').waitFor();
  await page.getByRole('button', { name: /运行全部样例/ }).click();
  await page.getByText('解答错误', { exact: true }).waitFor();
  const pending = response('vibe/propose');
  await page
    .getByLabel('改动需求')
    .fill(
      '修复重复投递场景。相同任务和请求ID下需要区分指纹重放和冲突，跨任务不能相互干扰。尽量只用普通循环和字典，保留原来的函数签名。',
    );
  await click('生成代码提案');
  const request = await pending;
  const prop = await request.json();
  console.log('proposal', prop.status, prop.provider_status, prop.usage?.total_tokens);
  assert.equal(prop.provider_status, 'llm_live');
  assert.equal(prop.status, 'proposed');
  assert.ok(prop.ast_valid && prop.unified_diff);
  assert.ok(request.request().postDataJSON().last_run_result);
  const editor = page.getByLabel('代码编辑器');
  assert.equal(await editor.inputValue(), prop.base_source);
  await page.getByText('查看改动', { exact: true }).click();
  await shot('live-vibe-review');
  await click('应用到编辑器');
  await editor.waitFor();
  assert.equal(await editor.inputValue(), prop.source);
  await editor.fill(prop.source + '\n# 已核对重复输入与跨任务输入\n');
  const r = response('run');
  await click('完整试判');
  const full = await (await r).json();
  console.log('trial', full.verdict, full.passed_count, full.total_count);
  assert.ok(full.total_count > 1 && full.hidden_summary.total > 0);
  await shot('live-vibe-trial');
  await click('提交');
  const sub = response('submit');
  await click('确认提交');
  const receipt = await (await sub).json();
  assert.equal(receipt.provided_proposals, 1);
  assert.equal(receipt.applied_proposals, 1);
  assert.equal(receipt.vibe_trace[0].proposal_id, prop.proposal_id);
  assert.match(receipt.human_post_edit_diff, /已核对重复输入/);
  assert.equal(receipt.ai_assisted, true);
  assert.equal(receipt.verdict, full.verdict);
  await shot('live-vibe-result');
  assert.deepEqual(errors, []);
  console.log('PASS • generated, inspected, applied, edited, judged and attributed');
} catch (e) {
  await shot('live-vibe-failure');
  throw e;
} finally {
  await browser.close();
}
