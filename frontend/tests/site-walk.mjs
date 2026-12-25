/**
 * 试看页走查。先构建，再自己起一个静态服务，把产物放在子路径下，从首屏走到两样都看完：
 *   npm run build:site
 *   node tests/site-walk.mjs
 * 要确认的是：除了同源的一条请求都没有，控制台不报错，三种宽度和深浅色都不溢出，只用键盘也能走完。
 * 设EVIDENCE_DIR可以留下截图。
 */
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer as listen } from 'node:http';
import path from 'node:path';
import { gzipSync } from 'node:zlib';
import { chromium } from 'playwright';
import { createServer } from '../src/site/server.ts';

const here = (file) => new URL(file, import.meta.url), json = (file) => JSON.parse(readFileSync(here(file), 'utf8'));
const dist = path.resolve(import.meta.dirname, '../dist-site'), out = process.env.EVIDENCE_DIR, BASE = '/lizhi/';
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.txt': 'text/plain' };
const site = listen((req, res) => {
  const asked = new URL(req.url, 'http://x').pathname, file = path.join(dist, asked.slice(BASE.length) || 'index.html');
  if (!asked.startsWith(BASE) || !file.startsWith(dist) || !existsSync(file)) return res.writeHead(404).end();
  const body = readFileSync(file), type = TYPES[path.extname(file)];
  // GitHub Pages对文字类文件也会压缩，这样量出来的体积才接近真实。
  if (type === 'image/webp') return res.writeHead(200, { 'content-type': type }).end(body);
  res.writeHead(200, { 'content-type': type + '; charset=utf-8', 'content-encoding': 'gzip' }).end(gzipSync(body));
});
await new Promise((done) => site.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + site.address().port, url = origin + BASE;

const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const asked = [], errors = [];
async function open(options) {
  const context = await browser.newContext(options), page = await context.newPage();
  page.setDefaultTimeout(15000);
  context.on('request', (r) => asked.push(r.url()));
  context.on('response', (r) => { if (r.status() >= 400) errors.push(r.status() + ' ' + r.url()); });
  page.on('websocket', (ws) => asked.push(ws.url()));
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => { if (['error', 'warning'].includes(m.type())) errors.push(m.text()); });
  return page;
}
const INSTALL = 'https://github.com/yangchunwanwusheng/lizhi#' + encodeURIComponent('三分钟跑起来');
const samples = json('../src/site/samples.json');
const button = (page, name) => page.getByRole('button', { name, exact: true });
async function look(page, name, fullPage = false) {
  await page.waitForTimeout(250);
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  assert.ok(wide <= 0, name + ' 横向溢出' + wide);
  if (out) await page.screenshot({ path: path.join(out, name + '.png'), fullPage });
}
/** 只按Tab，直到焦点落在要找的东西上。 */
async function tabTo(page, selector, text = '') {
  for (let i = 0; i < 40; i++) {
    await page.keyboard.press('Tab');
    if (await page.evaluate(([s, t]) => document.activeElement.matches(s) && document.activeElement.textContent.includes(t), [selector, text])) return;
  }
  assert.fail('键盘走不到' + selector + text);
}
/** 抱着某一种误解把一段猜完。旁边用同一份引擎陪着走，才知道每一题该选第几个。pick(page, 第几个)负责怎么选、怎么交。 */
async function believe(page, name, family, pick, seen) {
  const deck = json('../src/site/decks/' + name + '.json'), request = createServer(samples, async () => deck);
  const post = (to, body) => request('/api/mind/sessions' + to, { method: 'POST', body: JSON.stringify(body) });
  const wrong = deck.variants.findIndex((v) => v.family === family);
  let now = await post('', { sample: name });
  while (now.state === 'asking') {
    const { scenario, number, options } = now.question, row = deck.scenarios[scenario];
    const want = row.cells.find(([v]) => v === wrong)?.[1] ?? row.base, at = options.findIndex((o) => o.id === want);
    await page.locator('.mind-count', { hasText: '第' + number + '题' }).waitFor();
    assert.equal(await page.locator('.mind-option').count(), options.length + 1);
    if (number === 1) await seen?.('答题');
    await pick(page, at < 0 ? options.length : at);
    now = await post('/' + now.id + '/answers', { choice: at < 0 ? 'none' : want, sure: true });
  }
  await page.locator('.mind-reveal').waitFor();
  return now.verdict;
}
const click = async (page, at) => {
  await page.locator('.mind-option').nth(at).click();
  await button(page, '就是它').click();
};
const press = async (page, at) => {
  await tabTo(page, 'input[type=radio]');
  await page.keyboard.press('Space');
  for (let i = 0; i < at; i++) await page.keyboard.press('ArrowDown');
  await tabTo(page, 'button', '就是它');
  await page.keyboard.press('Enter');
};

try {
  for (const [width, height] of [[390, 844], [768, 1024], [1440, 900]]) for (const colorScheme of ['light', 'dark']) {
    const page = await open({ viewport: { width, height }, colorScheme, reducedMotion: 'reduce' });
    const shot = (name, full) => look(page, [width, colorScheme === 'dark' ? '深色' : '浅色', name].join('-'), full);
    await page.goto(url);
    // 首屏：是什么、点哪里，不用往下滚。
    for (const name of [/看一场完整的面试/, /猜一段代码/]) {
      const box = await page.getByRole('link', { name }).boundingBox();
      assert.ok(box.y + box.height <= height, name + '不在首屏');
    }
    const home = await page.locator('main').innerText();
    for (const word of ['面试是录下来的', '由AI照要点代答', '不是真人', '提前跑好的', '自己电脑上启动']) assert.ok(home.includes(word), word);
    assert.equal(await page.getByRole('link', { name: '装到自己电脑上' }).first().evaluate((a) => a.href), INSTALL);
    await shot('01-首屏');
    await page.locator('figure img').scrollIntoViewIfNeeded();
    await page.waitForFunction(() => document.querySelector('figure img').naturalWidth > 0);
    await shot('02-首页全长', true);

    await page.getByRole('link', { name: /看一场完整的面试/ }).click();
    await page.getByRole('heading', { level: 1, name: '看一场完整的面试' }).waitFor();
    await shot('03-看面试');
    await page.getByRole('navigation', { name: '这场里值得看的地方' }).getByRole('button', { name: /真跑一遍/ }).click();
    await shot('04-跳到真跑一遍');
    assert.equal(await page.getByRole('button', { name: /我也来面一场/ }).count(), 0);
    // 没有后端，跑不了代码：不摆按钮，只说装到自己电脑上可以。
    assert.equal(await page.getByRole('button', { name: /再跑一遍/ }).count(), 0);
    assert.ok(await page.getByText('装到自己电脑上，可以亲手再跑一遍。').isVisible());
    const end = page.locator('.sample-page footer a');
    assert.equal(await end.evaluate((a) => a.href), INSTALL);
    await end.scrollIntoViewIfNeeded();
    await shot('05-看完之后');

    await button(page, '猜代码').click();
    await page.getByRole('heading', { name: '先挑一段' }).waitFor();
    assert.equal(await page.locator('textarea, input[type=file], .gap-list').count(), 0, '没有后端的功能不出现');
    await shot('06-选题');
    await page.getByRole('button', { name: /超时重试/ }).click();
    await page.getByRole('heading', { name: '先读一遍，觉得看懂了再开始' }).waitFor();
    await shot('07-先读一遍');
    await button(page, '看懂了，盖住开始猜').click();
    const verdict = await believe(page, 'call_with_retry', 'catch', click, (name) => shot('08-' + name, true));
    assert.equal(verdict.kind, 'gap');
    assert.equal(await page.locator('.mind-reveal h1').innerText(), '第' + verdict.line + '行，和你想的不一样');
    assert.match(await page.locator('.mind-lines [data-side="mine"]').innerText(), /except Exception:/);
    assert.equal(await page.getByRole('button', { name: /记错了|代码该改成/ }).count(), 0, '不放存清单和补丁');
    await button(page, '两版一起放').click();
    await page.locator('.line-run').nth(1).waitFor();
    await shot('09-揭晓', true);
    await page.goBack();
    await page.goBack();
    await page.getByRole('heading', { level: 1, name: /AI面试官/ }).waitFor();
    await page.context().close();
  }

  // 只用键盘：从首屏进去，挑一段，读完，一直猜到揭晓。
  const keys = await open({ viewport: { width: 1440, height: 900 } });
  await keys.goto(url);
  await tabTo(keys, 'a', '猜一段代码');
  await keys.keyboard.press('Enter');
  await keys.getByRole('heading', { name: '先挑一段' }).waitFor();
  await tabTo(keys, 'button', '执行工具之前先过权限');
  await keys.keyboard.press('Enter');
  await tabTo(keys, 'button', '看懂了');
  await keys.keyboard.press('Enter');
  assert.equal((await believe(keys, 'dispatch_tool', 'logic', press)).kind, 'gap');
  await tabTo(keys, 'button', '两版一起放');
  await keys.keyboard.press('Enter');
  await keys.locator('.line-run').nth(1).waitFor();
  await tabTo(keys, 'button', '换一个函数');
  await keys.keyboard.press('Enter');

  // 其余几段也都能猜完：一段全猜对，一段一直说不知道。
  await keys.getByRole('button', { name: /超出预算/ }).click();
  await button(keys, '看懂了，盖住开始猜').click();
  assert.equal((await believe(keys, 'trim_history', '', click)).kind, 'aligned');
  await look(keys, '1440-浅色-10-全猜对', true);
  await button(keys, '换一个函数').click();
  await keys.getByRole('button', { name: /只下一次单/ }).click();
  await button(keys, '看懂了，盖住开始猜').click();
  await keys.locator('.mind-ask').waitFor();
  while (!(await keys.locator('.mind-reveal').count())) {
    const count = await keys.locator('.mind-count').innerText();
    await button(keys, '不知道，下一题').click();
    await keys.waitForFunction((old) => document.querySelector('.mind-reveal') || document.querySelector('.mind-count').innerText !== old, count);
  }
  await button(keys, '看着代码再猜一次').click();
  await keys.locator('.mind-code pre', { hasText: 'payments.charge' }).waitFor();
  // 刷新和直接打开网址都认得是哪一页。
  await keys.goto(url + '#/sample');
  await keys.reload();
  await keys.getByRole('heading', { level: 1, name: '看一场完整的面试' }).waitFor();
  await keys.context().close();

  // 第一次打开要下多少：传输的字节数，不含往下滚才需要的动图。
  const cold = await open({ viewport: { width: 390, height: 844 } });
  await cold.goto(url, { waitUntil: 'networkidle' });
  const got = await cold.evaluate(() => performance.getEntriesByType('resource').concat(performance.getEntriesByType('navigation')).map((r) => [r.name.split('/').pop() || 'index.html', r.encodedBodySize]));
  const kb = (rows) => (rows.reduce((n, [, size]) => n + size, 0) / 1024).toFixed(1) + 'KB';
  const film = got.filter(([name]) => name.startsWith('live-check'));
  console.log('首次加载（压缩后）' + kb(got.filter((r) => !film.includes(r))) + '，动图另算' + kb(film) + '：' + got.map(([name, size]) => name + ' ' + size).join('，'));

  const outside = asked.filter((to) => !to.startsWith(url) && !to.startsWith('data:'));
  assert.deepEqual(outside, [], '有同源以外的请求');
  assert.deepEqual(errors, []);
  console.log('试看页走查通过：' + asked.length + '条请求全部同源，控制台没有报错');
} finally {
  await browser.close();
  site.close();
}
