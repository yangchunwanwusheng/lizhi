// 写了没存的字：材料页和档案刷新还在，存好就不再冒出来；登录过期、两个标签页都说清下一步。
// 真实页面和本机离线服务，不请求模型。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const errors = [];
async function fresh() {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
  const p = await open(context);
  return { context, p };
}
async function open(context) {
  const p = await context.newPage();
  p.setDefaultTimeout(12000);
  p.on('pageerror', (e) => errors.push(e.message));
  return p;
}
const btn = (p, name) => p.getByRole('button', { name, exact: true }).first();
const snap = (p, name) => process.env.EVIDENCE_DIR && p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, name + '.png'), fullPage: true });
const limit = (p) => p.getByLabel('适用于所有项目的限制');
const box = (p) => p.getByRole('textbox', { name: '你的回答' });
try {
  const { context, p } = await fresh();
  await p.goto(url);
  await btn(p, '粘贴经历或填写意向岗位').click();
  await p.getByLabel('目标岗位').fill('后端开发');
  await p.getByLabel('项目经历').fill('我负责订单服务的幂等处理。');
  await p.reload();
  await btn(p, '准备面试').waitFor();
  assert.equal(await p.getByLabel('目标岗位').inputValue(), '后端开发', '材料页打了一半，刷新还在');
  assert.equal(await p.getByLabel('项目经历').inputValue(), '我负责订单服务的幂等处理。');
  assert.ok(await p.getByLabel('项目经历').isVisible(), '有内容就直接展开给人看');
  await snap(p, '材料页刷新');

  await btn(p, '准备面试').click();
  await limit(p).fill('队友负责检索。');
  await p.reload();
  await limit(p).waitFor();
  assert.equal(await limit(p).inputValue(), '队友负责检索。', '还没保存的档案，刷新还在确认页');
  await btn(p, '保存档案').click();
  await p.getByText(/上次保存/).waitFor();
  await limit(p).fill('队友负责检索和重排。');
  await p.getByText('有未保存的修改').waitFor();
  await p.reload();
  await limit(p).waitFor();
  assert.equal(await limit(p).inputValue(), '队友负责检索和重排。', '存过一版以后再改的也在');
  await p.getByText('有未保存的修改').waitFor();
  await snap(p, '档案刷新');
  await btn(p, '保存档案').click();
  await p.getByText(/上次保存/).waitFor();
  assert.deepEqual(await p.evaluate(() => Object.keys(localStorage).filter((k) => k.startsWith('lz.prep.'))), [], '存好就不留');
  await context.close();

  // 同一场开两个标签页：别页答过了，这页写的不丢，提示说清楚下一步。
  const pair = await fresh(), a = pair.p;
  await a.goto(url);
  await btn(a, '用示例项目体验').click();
  await btn(a, '开始面试').click();
  await box(a).waitFor();
  const b = await open(pair.context);
  await b.goto(a.url());
  await box(b).waitFor();
  await box(a).fill('我负责超时后的重试和去重。');
  await btn(a, '发送').click();
  await a.getByText('第2问').first().waitFor();
  await box(b).fill('第二页写的。');
  await btn(b, '发送').click();
  const alert = b.getByRole('alert').first();
  await alert.waitFor();
  assert.match(await alert.innerText(), /你写的还在，点“核对进度”/);
  assert.doesNotMatch(await alert.innerText(), /直接再发一次/, '再发一次也不会成，不能这么说');
  assert.equal(await box(b).inputValue(), '第二页写的。');
  await snap(b, '两个标签页');
  await btn(b, '核对进度').click();
  await b.getByText('第2问').first().waitFor();

  // 登录过期：页面重新打开时说一声，没发出去的话留着。
  await box(a).fill('还没发出去的半句');
  await a.route('**/answer', (route) => route.fulfill({ status: 401, json: { detail: '登录已过期' } }));
  await btn(a, '发送').click();
  await a.getByText(/登录过期了。重新登录后/).waitFor();
  assert.ok(await a.evaluate(() => Object.values(localStorage).some((v) => v.includes('还没发出去的半句'))));
  await snap(a, '登录过期');
  await a.reload();
  await btn(a, '用示例项目体验').waitFor();
  assert.equal(await a.getByText(/登录过期了/).count(), 0, '只说一次');
  assert.deepEqual(errors, []);
  console.log('PASS • 材料页和档案刷新不丢 • 存好不留 • 两个标签页 • 登录过期');
} finally {
  await browser.close();
}
