/** 你走之后的浏览器走查。需要接上真实模型的实例，听众说什么每次不同，只断言结构和前后变化。 */
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';

const out = process.env.EVIDENCE_DIR;
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:18963/';
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge', headless: true });
const p = await browser.newPage({ viewport: { width: 1440, height: 940 } });
const errors = [];
p.on('pageerror', (error) => errors.push(error.message));
p.on('response', (res) => { if (res.status() >= 500) errors.push(res.status() + ' ' + res.url()); });
p.setDefaultTimeout(20000);
const btn = (name) => p.getByRole('button', { name, exact: true });
const shot = async (name) => {
  await p.waitForTimeout(350);
  if (out) await p.screenshot({ path: path.join(out, name + '.png'), fullPage: true });
  assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name + ' 横向溢出');
};
const finished = async () => {
  const began = Date.now();
  await p.locator('.echo-notes article:not(.waiting) p').first().waitFor({ timeout: 60000 });
  const first = Date.now() - began;
  await p.locator('.echo-result[data-state="done"]').waitFor({ timeout: 90000 });
  console.log('首段转述', first, 'ms，听完', Date.now() - began, 'ms');
};
const landed = async () => p.locator('.echo-ledger > ol > li[data-stage="landed"]').count();
try {
  await p.goto(url);
  await p.getByRole('button', { name: /听别人怎么转述你/ }).click();
  await p.getByRole('heading', { name: '你走之后，他们会怎么说你' }).waitFor();
  await p.getByRole('region', { name: 'TA是这样讲的' }).waitFor();
  assert.ok(await btn('请他们听').isDisabled(), '没猜之前不能直接看结果');
  await shot('01-入口示例');
  await btn('3件').click();
  await btn('请他们听').click();
  await p.locator('.echo-result').waitFor();
  await shot('02-正在听');
  await finished();
  await shot('03-听完');
  assert.equal(await p.locator('.echo-ledger > ol > li').count(), 3);
  assert.ok((await p.locator('.echo-memory blockquote').innerText()).length > 5);
  const before = await landed();
  await p.locator('.echo-notes article p button').first().click();
  await p.locator('.echo-lines mark').first().waitFor();
  await shot('04-对照出处');
  const lost = p.locator('.echo-ledger li:not([data-stage="landed"]) .echo-keep button').first();
  await lost.click();
  await p.getByText('已记下，明天再讲给新的听众').first().waitFor();
  await p.reload();
  await p.locator('.echo-result[data-state="done"]').waitFor();
  await p.getByText('已记下，明天再讲给新的听众').first().waitFor();

  // 把丢掉的两件事讲出来，再换三位新听众
  await btn('改一句再放').click();
  const last = p.locator('.echo-lines textarea').last();
  await last.fill((await last.inputValue()) + '我专门用200条真实问题测过，答对率从61%提到了78%。另外说清楚，向量库是队友搭的，不是我做的。');
  await shot('05-改一句');
  await btn('换三位新听众，再听一遍').click();
  await p.locator('.echo-result[data-state="running"]').waitFor();
  await finished();
  await p.getByText('上一遍记下的是').waitFor();
  await shot('06-再听一遍');
  const after = await landed();
  console.log('传到', before, '→', after);
  // 听众每次说得不同，传到的件数会有起落。补上的两件事要变好，原来讲清楚的不能算变差
  assert.ok(await p.locator('.echo-hint b[data-change="better"]').count() >= 1, '讲清楚之后，缺的那两件应当变好');
  assert.equal(await p.locator('.echo-hint b[data-change="worse"]').count(), 0);
  await p.setViewportSize({ width: 390, height: 844 });
  await shot('07-窄屏结果');

  // 自己讲一段：没写要点、没猜之前不能开始
  await p.setViewportSize({ width: 1440, height: 940 });
  await btn('换一段话').click();
  await p.getByRole('heading', { name: '错位清单' }).waitFor();
  await p.getByRole('textbox', { name: '第1件事' }).fill('限流模块从设计到上线都是我一个人做的');
  await p.getByRole('textbox', { name: '你讲的话' }).fill('我们组做了一个网关。限流这块用的是令牌桶，压测下来每秒能扛五千个请求，比原来的计数器方案平滑很多。');
  await btn('能传到').click();
  await shot('08-自己讲');
  await btn('请他们听').click();
  await finished();
  await shot('09-自己讲的结果');
  await p.setViewportSize({ width: 390, height: 844 });
  await btn('你走之后').click();
  await p.getByRole('heading', { name: '你走之后，他们会怎么说你' }).waitFor();
  await shot('10-窄屏入口');
  assert.deepEqual(errors, []);
  console.log('PASS • 你走之后');
} catch (e) {
  console.log((await p.locator('body').innerText()).slice(0, 1500));
  if (out) await p.screenshot({ path: path.join(out, 'failed.png'), fullPage: true });
  throw e;
} finally {
  await browser.close();
}
