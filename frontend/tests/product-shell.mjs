/**
 * 外壳走查：网址与前进后退、草稿、刷新接着看、撤销删除、出错提示、深色对比度、窄屏点击区、键盘。
 * 在离线实例上跑：PRODUCT_URL=http://127.0.0.1:19360/ node tests/product-shell.mjs
 * ONLY=nav,draft 只跑其中几组；EVIDENCE_DIR=目录 时每页留截图。
 */
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19360/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const out = process.env.EVIDENCE_DIR;
const only = process.env.ONLY ? process.env.ONLY.split(',') : undefined;
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const errors = [];
const failures = [];
const opened = [];

async function fresh(options = {}) {
  const context = await browser.newContext({ viewport: { width: 1366, height: 850 }, ...options });
  opened.push(context);
  const page = await context.newPage();
  watch(page);
  return { context, page };
}
function watch(page) {
  page.setDefaultTimeout(12000);
  page.on('pageerror', (e) => errors.push(e.message));
  // 离线实例没有模型，示例的请听众会回503，页面改放录好的结果。
  page.on('response', (r) => r.status() >= 500 && !(r.status() === 503 && r.url().endsWith('/api/echo')) && errors.push(r.status() + ' ' + r.url()));
}
/** 关掉浏览器再打开：本机存储还在，标签页里的东西没了。 */
async function restart(context, hash = '', options = {}) {
  const storageState = await context.storageState();
  await context.close();
  const next = await fresh({ storageState, ...options });
  await next.page.goto(url + hash);
  return next;
}
const btn = (page, name) => page.getByRole('button', { name, exact: typeof name === 'string' }).first();
const nav = (page, name) => page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name, exact: true }).click();
/** 找错位里的几页：已经在里面就点子标签，否则从顶栏进总览，再点那张卡片上用自己材料的入口。 */
const own = { 脑内代码: '猜我自己的代码', 当场对质: '说我自己的代码', 你走之后: '讲我自己的项目' };
async function find(page, name) {
  const tab = page.getByRole('navigation', { name: '找错位' }).getByRole('button', { name, exact: true });
  if (await tab.count()) return tab.click();
  await nav(page, '找错位');
  await btn(page, own[name]).click();
}
const heading = (page, name) => page.getByRole('heading', { name }).first().waitFor();
const hash = (page) => new URL(page.url()).hash;
const answerBox = (page) => page.getByRole('textbox', { name: '你的回答' });
const until = (page, pattern) => page.waitForFunction((source) => new RegExp(source).test(location.hash), pattern.source);
async function focused(page) {
  await page.waitForFunction(() => /^H[1-3]$/.test(document.activeElement?.tagName || ''), undefined, { timeout: 5000 })
    .catch(() => undefined);
  return page.evaluate(() => (document.activeElement?.tagName || '') + ' ' + (document.activeElement?.textContent || '').trim().slice(0, 30));
}
async function shot(page, name, full = true) {
  if (!out) return;
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(out, name + '.png'), fullPage: full });
}

async function demo(page) {
  await page.goto(url);
  await btn(page, '用示例项目体验').click();
  await btn(page, '开始面试').waitFor();
}
async function enterRoom(page) {
  await demo(page);
  await btn(page, /3分钟/).click();
  await btn(page, '开始面试').click();
  await page.locator('.lz-room h1').waitFor();
  await until(page, /#\/room\//);
}
async function answer(page, text) {
  await answerBox(page).fill(text);
  const reply = page.waitForResponse((r) => r.url().endsWith('/answer'));
  await btn(page, '发送').click();
  assert.equal((await reply).status(), 200);
  await page.locator('.lz-input textarea:enabled').waitFor();
}
async function finish(page) {
  await page.locator('.lz-room footer').getByRole('button', { name: '结束' }).click();
  await btn(page, '确认结束').click();
  await until(page, /#\/report\//);
}
async function duelRound(page) {
  await page.goto(url);
  await btn(page, /听面试官说错一句/).click();
  await page.locator('.duel-round blockquote').waitFor({ timeout: 40000 });
}

// ---- 页面审查：对比度和点击区 ----
const contrast = (page) => page.evaluate(() => {
  const canvas = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  canvas.canvas.width = canvas.canvas.height = 1;
  const rgba = (color) => {
    canvas.clearRect(0, 0, 1, 1);
    canvas.fillStyle = color;
    canvas.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = canvas.getImageData(0, 0, 1, 1).data;
    return [r, g, b, a / 255];
  };
  const over = (top, under) => [0, 1, 2].map((i) => top[i] * top[3] + under[i] * (1 - top[3])).concat(1);
  const light = ([r, g, b]) => [r, g, b].map((v) => v / 255).map((v) => (v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4))
    .reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
  const base = document.documentElement.dataset.theme === 'dark' ? [22, 20, 26, 1] : [249, 248, 250, 1];
  function ground(el) {
    const layers = [];
    for (let node = el; node; node = node.parentElement) {
      const style = getComputedStyle(node);
      const fill = rgba(style.backgroundColor);
      // 实色按钮常用渐变叠一层高光，取底色即可；纯渐变的块取第一个色标。
      const stop = !fill[3] && style.backgroundImage.startsWith('linear-gradient') && style.backgroundImage.match(/rgba?\([^)]*\)/);
      const layer = stop ? rgba(stop[0]) : fill;
      if (layer[3]) layers.push(layer);
      if (layer[3] === 1) break;
    }
    return layers.reverse().reduce((under, layer) => over(layer, under), base);
  }
  const found = new Map();
  for (const el of document.querySelectorAll('body *')) {
    if (![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim().length > 1)) continue;
    if (el.closest('[aria-hidden="true"], :disabled, .sr-only, svg, [inert]') || !el.getClientRects().length) continue;
    const style = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    if (style.visibility !== 'visible' || box.width < 2 || box.height < 2 || Number(style.opacity) === 0) continue;
    if (style.webkitTextFillColor === 'rgba(0, 0, 0, 0)') continue;
    let faded = 1;
    for (let node = el; node; node = node.parentElement) faded *= Number(getComputedStyle(node).opacity);
    if (faded < .9) continue;
    const back = ground(el);
    const front = over(rgba(style.color), back);
    const [hi, lo] = [light(front), light(back)].sort((a, b) => b - a);
    const ratio = (hi + .05) / (lo + .05);
    const large = parseFloat(style.fontSize) >= 24 || (parseFloat(style.fontSize) >= 18.6 && Number(style.fontWeight) >= 650);
    if (ratio < (large ? 3 : 4.5)) {
      const key = el.tagName.toLowerCase() + '.' + [...el.classList].join('.') + ' < ' + (el.parentElement?.className || '');
      found.set(key, key + ' ' + ratio.toFixed(2) + ' “' + el.textContent.trim().slice(0, 16) + '”');
    }
  }
  return [...found.values()];
});
const targets = (page) => page.evaluate(() => {
  const found = new Map();
  for (const el of document.querySelectorAll('button, a[href], select, summary, textarea, input:not([type=hidden]):not([type=file])')) {
    if (!el.getClientRects().length || el.closest('[inert], .sr-only')) continue;
    const box = /checkbox|radio/.test(el.type) ? (el.closest('label') || el).getBoundingClientRect() : el.getBoundingClientRect();
    if (getComputedStyle(el).visibility !== 'visible' || !box.width) continue;
    if (box.height < 39.5) {
      const key = el.tagName.toLowerCase() + '.' + [...el.classList].join('.') + ' < ' + (el.parentElement?.className || '');
      found.set(key, key + ' ' + Math.round(box.height) + 'px “' + (el.getAttribute('aria-label') || el.textContent || '').trim().slice(0, 14) + '”');
    }
  }
  return [...found.values()];
});
const overflow = (page) => page.evaluate(() => document.documentElement.scrollWidth - innerWidth);

/** 把每个页面走一遍，在每一页上调用visit。 */
async function tour(page, visit) {
  await page.goto(url);
  await btn(page, '用示例项目体验').waitFor();
  await visit('home');
  await btn(page, '用示例项目体验').click();
  await btn(page, '开始面试').waitFor();
  await visit('prepare');
  await btn(page, /3分钟/).click();
  await btn(page, '开始面试').click();
  await page.locator('.lz-room h1').waitFor();
  await visit('room');
  await answer(page, '我会先确认额度刚好用完时会不会放行，再补一条边界测试。');
  await btn(page, '面试安排与对话').click();
  await visit('room-history');
  await btn(page, '面试安排与对话').click();
  await page.locator('.lz-room footer').getByRole('button', { name: '结束' }).click();
  await btn(page, '确认结束').waitFor();
  await visit('room-confirm');
  await btn(page, '确认结束').click();
  await until(page, /#\/report\//);
  await page.getByText('我会先确认额度').first().waitFor();
  await visit('report');
  await nav(page, '面试复盘');
  await page.locator('.lz-target').first().waitFor();
  await visit('history');
  await nav(page, '找错位');
  await page.locator('.find-way').nth(2).waitFor();
  await visit('find');
  await find(page, '脑内代码');
  await page.locator('.mind-shelf button').first().waitFor();
  await visit('mind');
  await page.locator('.mind-shelf:not(.wide) button').first().click();
  // 示例没见过，先读一遍再盖住。
  await btn(page, '看懂了，盖住开始猜').waitFor();
  await visit('mind-read');
  await btn(page, '看懂了，盖住开始猜').click();
  await page.locator('.mind-count').waitFor();
  await visit('mind-play');
  for (let i = 0; i < 8 && (await page.locator('.mind-play').count()); i++) {
    const before = await page.locator('.mind-count').innerText();
    await page.locator('.mind-option input').first().check();
    await btn(page, '就是它').click();
    await page.waitForFunction((text) => document.querySelector('.mind-reveal') || document.querySelector('.mind-count')?.innerText !== text, before);
  }
  await page.locator('.mind-reveal').waitFor();
  await visit('mind-reveal');
  await find(page, '当场对质');
  await page.locator('.mind-shelf button').first().waitFor();
  await visit('duel');
  await page.locator('.mind-shelf:not(.wide) button').first().click();
  await page.locator('.duel-board').waitFor({ timeout: 40000 });
  await visit('duel-say');
  await btn(page, '面试官说').click();
  await page.locator('.duel-round blockquote').waitFor({ timeout: 40000 });
  await btn(page, '是这样').click();
  await page.locator('.duel-reveal').waitFor();
  await visit('duel-listen');
  await find(page, '你走之后');
  await page.locator('.echo-step').first().waitFor();
  await visit('echo');
  await btn(page, '先听示例').click();
  await btn(page, '3件').click();
  await btn(page, '请他们听').click();
  await page.locator('.echo-result').waitFor();
  await visit('echo-result');
  await find(page, '错位清单');
  await page.locator('.gaps-home h1').waitFor();
  await visit('gaps');
  await nav(page, '实战练习');
  await page.locator('#wb-task').waitFor();
  await visit('practice');
  await btn(page, '开始练习').click();
  await page.locator('.wb-root').waitFor();
  await page.getByLabel('代码编辑器').waitFor();
  await visit('practice-code');
  await page.goto(url + '#/history');
  await page.locator('.lz-target').first().waitFor();
  await focused(page);
  await page.locator('.lz-account > button').click();
  await visit('account-menu');
  await btn(page, '注册并保留练习').click();
  await visit('account-dialog');
}

const groups = {
  async nav() {
    const { context, page } = await fresh();
    await demo(page);
    await btn(page, '保存档案').click();
    await until(page, /^#\/prepare\//);
    const prepare = hash(page);
    const visited = [prepare];
    const stops = [
      ['找错位', /^#\/find$/, nav], ['脑内代码', /^#\/mind$/, find], ['当场对质', /^#\/duel$/, find], ['你走之后', /^#\/echo$/, find],
      ['错位清单', /^#\/gaps$/, find], ['实战练习', /^#\/practice/, nav], ['面试复盘', /^#\/history$/, nav],
    ];
    for (const [name, pattern, go] of stops) {
      await go(page, name);
      await until(page, new RegExp(pattern.source));
      assert.match(await focused(page), /^H1 /, name + '：切换页面后焦点应落在标题上');
      visited.push(hash(page));
    }
    assert.equal(new Set(visited).size, stops.length + 1, '每个页面要有自己的网址');
    for (let i = visited.length - 2; i >= 0; i--) {
      await page.goBack();
      await page.waitForFunction((h) => location.hash === h, visited[i]);
    }
    await btn(page, '开始面试').waitFor();
    for (let i = 1; i < visited.length; i++) await page.goForward();
    await heading(page, '面试复盘');
    // 打开一条具体记录，刷新和新标签页都回到同一处
    await find(page, '脑内代码');
    await page.locator('.mind-shelf:not(.wide) button').first().click();
    await page.locator('.mind-play').waitFor();
    await until(page, /^#\/mind\/[0-9a-f]{32}$/);
    const play = hash(page);
    const title = await page.locator('.mind-play h1').innerText();
    await page.reload();
    await page.locator('.mind-play').waitFor();
    assert.equal(await page.locator('.mind-play h1').innerText(), title);
    const other = await context.newPage();
    watch(other);
    await other.goto(url + play);
    await other.locator('.mind-play').waitFor();
    assert.equal(await other.locator('.mind-play h1').innerText(), title);
    // 直接打开深层网址，后退仍在应用里
    await other.goBack();
    await heading(other, '你以为的代码，和它真正做的事');
    await other.close();
    await page.goBack();
    await heading(page, '你以为的代码，和它真正做的事');
    await page.goto(url + prepare);
    await btn(page, '开始面试').waitFor();
    await page.goto(url + '#/report/' + '0'.repeat(32));
    await page.getByRole('alert').filter({ hasText: '已经删除' }).waitFor();
    await context.close();
  },

  async leave() {
    const { context, page } = await fresh();
    await enterRoom(page);
    const room = hash(page);
    await answerBox(page).fill('说到一半的回答');
    await page.goBack();
    const ask = page.getByRole('dialog', { name: '先离开面试间？' });
    await ask.waitFor();
    await shot(page, 'leave-ask', false);
    assert.equal(hash(page), room);
    await btn(page, '继续面试').click();
    assert.equal(await answerBox(page).inputValue(), '说到一半的回答');
    await page.goBack();
    await ask.waitFor();
    await page.keyboard.press('Escape');
    assert.equal(hash(page), room, '按Esc等于继续面试');
    await page.goBack();
    await btn(page, '离开').click();
    await btn(page, '开始面试').waitFor();
    await page.goForward();
    await page.locator('.lz-room h1').waitFor();
    assert.equal(await answerBox(page).inputValue(), '说到一半的回答');
    await page.reload();
    await page.locator('.lz-room h1').waitFor();
    assert.equal(hash(page), room);
    await answer(page, '说到一半的回答，现在说完了。');
    await finish(page);
    await page.goBack();
    await page.waitForFunction((h) => location.hash !== h, hash(page)).catch(() => undefined);
    assert.equal(await page.getByRole('dialog', { name: '先离开面试间？' }).isVisible(), false, '结束后后退不再拦');
    assert.ok(!hash(page).startsWith('#/room'), '复盘后退不该回到已经结束的面试间');
    await context.close();
  },

  async draft() {
    let { context, page } = await fresh();
    await enterRoom(page);
    const room = hash(page);
    await answerBox(page).fill('关浏览器之前写了一半');
    ({ context, page } = await restart(context, room));
    await page.locator('.lz-room h1').waitFor();
    assert.equal(await answerBox(page).inputValue(), '关浏览器之前写了一半');
    await answer(page, '这次发出去了。');
    ({ context, page } = await restart(context, room));
    await page.locator('.lz-room h1').waitFor();
    assert.equal(await answerBox(page).inputValue(), '', '发出去的草稿要清掉');
    await finish(page);
    // 重答
    const report = hash(page);
    const retry = page.getByRole('textbox', { name: '重答内容' }).first();
    await retry.fill('重答写了一半');
    ({ context, page } = await restart(context, report));
    assert.equal(await page.getByRole('textbox', { name: '重答内容' }).first().inputValue(), '重答写了一半');
    await btn(page, '保存重答').click();
    await page.getByText('本次重答已保留').first().waitFor();
    ({ context, page } = await restart(context, report));
    assert.equal(await page.getByRole('textbox', { name: '重答内容' }).first().inputValue(), '');
    // 你走之后
    await find(page, '你走之后');
    await page.getByRole('textbox', { name: '第1件事' }).fill('重排是我自己写的');
    await page.getByRole('textbox', { name: '你讲的话' }).fill('我们做了一个检索问答，我负责重排这一段。');
    ({ context, page } = await restart(context, '#/echo'));
    assert.equal(await page.getByRole('textbox', { name: '你讲的话' }).inputValue(), '我们做了一个检索问答，我负责重排这一段。');
    assert.equal(await page.getByRole('textbox', { name: '第1件事' }).inputValue(), '重排是我自己写的');
    // 当场对质：贴进去的代码和说到一半的话
    await find(page, '当场对质');
    await page.getByRole('textbox', { name: 'Python代码' }).fill('def pick(rows):\n    if not rows:\n        return None\n    return rows[0]\n');
    await find(page, '脑内代码');
    await find(page, '当场对质');
    assert.match(await page.getByRole('textbox', { name: 'Python代码' }).inputValue(), /def pick/);
    await page.locator('.mind-functions label').first().waitFor();
    await btn(page, '就说它').click();
    await page.locator('.duel-board').waitFor({ timeout: 40000 });
    await until(page, /^#\/duel\/[0-9a-f]{32}/);
    const board = hash(page);
    await page.getByRole('textbox', { name: '你想说的话' }).fill('列表是空的时候返回None');
    ({ context, page } = await restart(context, board));
    assert.equal(await page.getByRole('textbox', { name: '你想说的话' }).inputValue(), '列表是空的时候返回None');
    await btn(page, /换一段代码/).click();
    assert.equal(await page.getByRole('textbox', { name: 'Python代码' }).inputValue(), '', '用过的代码不再留在输入框');
    // 退出账号后，本机不留上一个人的话
    await find(page, '你走之后');
    await page.locator('.lz-account > button').click();
    await btn(page, '退出账号').click();
    await btn(page, '仍然退出').click();
    await btn(page, '用示例项目体验').waitFor();
    assert.deepEqual(await page.evaluate(() => Object.keys(localStorage).filter((k) => k.startsWith('lz.') && k !== 'lz.theme')), []);
    await context.close();
  },

  async resume() {
    // 后台任务用受控回执模拟：先是进行中，刷新后应当接着显示进度并自动出结果。
    const { context, page } = await fresh();
    const claimId = 'b'.repeat(32);
    let reads = 0, state = 'running';
    const claim = (boardId) => ({
      id: claimId, board_id: boardId, state, text: '超时会重试三次', bet: 'holds', previous: null, why: '', parts: [], kept: [],
      ...(state === 'done' ? { score: { holds: 0, checked: 0 } } : {}),
    });
    await page.goto(url);
    await btn(page, /听面试官说错一句/).click();
    await page.locator('.duel-board').waitFor({ timeout: 40000 });
    await until(page, /^#\/duel\/[0-9a-f]{32}/);
    const boardId = hash(page).split('/')[2];
    await page.route('**/api/duel/boards/' + boardId, async (r) => {
      const board = await (await r.fetch()).json();
      board.duels = [{ id: claimId, text: '超时会重试三次', state, holds: 0, checked: 0, created_at: new Date().toISOString() }];
      await r.fulfill({ json: board });
    });
    await page.route('**/api/duel/claims/' + claimId, (r) => { reads++; return r.fulfill({ json: claim(boardId) }); });
    await page.reload();
    await page.locator('.duel-board').getByText('先听清你说了几件事').waitFor();
    await page.reload();
    await page.locator('.duel-board').getByText('先听清你说了几件事').waitFor();
    assert.equal(hash(page), '#/duel/' + boardId + '/' + claimId);
    const seen = reads;
    state = 'done';
    await page.locator('.duel-board').getByText('先听清你说了几件事').waitFor({ state: 'detached' });
    assert.ok(reads > seen, '回来后要自己接着查进度');
    // 你走之后：正在转述时刷新
    const recorded = await page.evaluate(async () => {
      const auth = { headers: { Authorization: 'Bearer ' + localStorage.getItem('pp_v2_token') } };
      const [sample] = (await (await fetch('/api/echo/samples', auth)).json()).items.filter((s) => s.recorded);
      return (await fetch('/api/echo/samples/' + sample.name + '/recorded', auth)).json();
    });
    const runId = 'd'.repeat(32);
    let heard = 'running';
    await page.route('**/api/echo/' + runId, (r) => r.fulfill({ json: {
      ...recorded, id: runId, recorded: false, state: heard,
      ...(heard === 'running' ? { memory: undefined, rows: undefined, notes: [] } : {}),
    } }));
    await page.goto(url + '#/echo/' + runId);
    await page.getByText('等三位听众说完').waitFor();
    await page.reload();
    await page.getByText('等三位听众说完').waitFor();
    heard = 'done';
    await page.getByText('每件事丢在哪一步').waitFor();
    await context.close();
  },

  async undo() {
    const { context, page } = await fresh();
    await demo(page);
    await btn(page, '保存档案').click();
    await page.getByText(/上次保存/).waitFor();
    await nav(page, '面试复盘');
    const card = page.locator('.lz-target').first();
    await card.waitFor();
    assert.match(await card.innerText(), /(保存于|最近练习).*月.*日/);
    let deletes = 0;
    page.on('request', (r) => r.method() === 'DELETE' && deletes++);
    await card.getByRole('button', { name: /删除投递/ }).click();
    await page.locator('.lz-target').waitFor({ state: 'detached' });
    const bar = await page.locator('.lz-undo').evaluate((el) => ({ position: getComputedStyle(el).position, bottom: el.getBoundingClientRect().bottom <= innerHeight }));
    assert.deepEqual(bar, { position: 'fixed', bottom: true }, '撤销条要浮在视口里，不能掉到页面末尾');
    await shot(page, 'undo-bar', false);
    await btn(page, '撤销').click();
    await card.waitFor();
    await page.waitForTimeout(8000);
    assert.equal(deletes, 0, '撤销后不能发出删除');
    await card.getByRole('button', { name: /删除投递/ }).click();
    await page.reload();
    await heading(page, '面试复盘');
    await page.getByText('还没有保存的面试').waitFor();
    // 错位清单
    await duelRound(page);
    for (let i = 0; i < 6 && !(await page.getByRole('button', { name: '记下来，明天再考我' }).count()); i++) {
      await btn(page, '是这样').click();
      await page.locator('.duel-reveal').waitFor();
      if (!(await page.getByRole('button', { name: '记下来，明天再考我' }).count())) await page.locator('.duel-reveal .lz-primary').click();
    }
    await btn(page, '记下来，明天再考我').click();
    await page.getByText('记下了，明天再考你').waitFor();
    await btn(page, /换一段代码/).click();
    await page.locator('.gap-list li').first().waitFor();
    const count = await page.locator('.gap-list li').count();
    await page.locator('.gap-drop').first().click();
    assert.equal(await page.locator('.gap-list li').count(), count - 1);
    assert.equal(await page.evaluate(() => document.activeElement?.textContent), '撤销', '焦点交给撤销');
    await page.keyboard.press('Enter');
    assert.equal(await page.locator('.gap-list li').count(), count);
    const gone = page.waitForResponse((r) => r.request().method() === 'DELETE' && r.url().includes('/api/gaps/'), { timeout: 12000 });
    await page.locator('.gap-drop').first().click();
    await page.getByRole('heading', { name: '两种玩法' }).click();
    assert.equal((await gone).status(), 204);
    // 听众记录
    await find(page, '你走之后');
    const run = { id: 'c'.repeat(32), state: 'done', title: '项目介绍', total: 1, landed: 0, remember: '他做过一个检索', created_at: new Date().toISOString() };
    await page.route('**/api/echo', (r) => (r.request().method() === 'GET' ? r.fulfill({ json: { items: [run] } }) : r.continue()));
    let removed = false;
    await page.route('**/api/echo/' + run.id, (r) => { removed = r.request().method() === 'DELETE'; return r.fulfill({ status: 204 }); });
    await page.reload();
    await page.getByRole('button', { name: '删除记录：他做过一个检索' }).click();
    assert.equal(await page.getByRole('button', { name: '删除记录：他做过一个检索' }).count(), 0);
    await btn(page, '撤销').click();
    await page.getByRole('button', { name: '删除记录：他做过一个检索' }).waitFor();
    assert.equal(removed, false);
    await context.close();
  },

  async errors() {
    const { context, page } = await fresh();
    await enterRoom(page);
    await answerBox(page).fill('断网时发的回答');
    await context.setOffline(true);
    await btn(page, '发送').click();
    await page.getByRole('alert').filter({ hasText: '网络断开' }).waitFor();
    assert.match(await page.getByRole('alert').filter({ hasText: '网络断开' }).innerText(), /回答还在/);
    assert.doesNotMatch(await page.locator('body').innerText(), /20 ?MB/, '答题时不该提文件大小');
    await shot(page, 'error-offline', false);
    await context.setOffline(false);
    assert.equal(await answerBox(page).inputValue(), '断网时发的回答');
    await page.route('**/answer', (r) => r.abort('connectionrefused'));
    await btn(page, '发送').click();
    await page.getByRole('alert').filter({ hasText: '连不上砺知服务' }).waitFor();
    await page.unroute('**/answer');
    await btn(page, '发送').click();
    await page.getByRole('alert').filter({ hasText: '连不上' }).waitFor({ state: 'detached' });
    await context.close();
  },

  async room() {
    const { context, page } = await fresh();
    await enterRoom(page);
    const footer = page.locator('.lz-room footer');
    const visible = () => footer.evaluate((el) => { const box = el.getBoundingClientRect(); return box.top >= 0 && box.bottom <= innerHeight + 1; });
    assert.ok(await visible(), '1366×850下代码题的控制条要在首屏');
    await shot(page, 'room-code-1366', false);
    await page.locator('.lz-room footer .more-button').click();
    const menu = page.locator('.lz-room footer .lz-menu');
    await menu.waitFor();
    assert.doesNotMatch(await menu.innerText(), /时序|提前准备/, '排查用的菜单项对学生隐藏');
    await page.keyboard.press('Escape');
    // 时间到：一次确认就结束
    await page.evaluate(() => { const real = performance.now.bind(performance); performance.now = () => real() + 3_600_000; });
    const due = page.getByRole('dialog', { name: '本场面试时间已到' });
    await due.waitFor();
    await due.getByRole('button', { name: '结束并查看复盘' }).click();
    await until(page, /#\/report\//);
    assert.equal(await page.getByRole('dialog').filter({ hasText: '结束并查看复盘？' }).count(), 0);
    await context.close();
  },

  async dark() {
    for (const scheme of ['light', 'dark']) {
      const { context, page } = await fresh({ colorScheme: scheme });
      await tour(page, async (name) => {
        await page.waitForTimeout(350);
        assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), scheme);
        const low = await contrast(page);
        if (low.length) failures.push(scheme + ' ' + name + ' 对比度：\n  ' + low.join('\n  '));
        await shot(page, scheme + '-' + name, !name.startsWith('room') && !name.startsWith('account'));
      });
      await context.close();
    }
    // 手动指定盖过系统，重开后仍记得
    let { context, page } = await fresh({ colorScheme: 'light' });
    await page.goto(url);
    await btn(page, '外观').click();
    await shot(page, 'theme-menu', false);
    await btn(page, '深色').click();
    await shot(page, 'theme-menu-dark', false);
    ({ context, page } = await restart(context, '', { colorScheme: 'light' }));
    assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), 'dark');
    await btn(page, '外观').click();
    await btn(page, '跟随系统').click();
    assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), 'light');
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.waitForFunction(() => document.documentElement.dataset.theme === 'dark');
    await context.close();
  },

  async narrow() {
    const { context, page } = await fresh({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
    await tour(page, async (name) => {
      await page.waitForTimeout(350);
      const wide = await overflow(page);
      if (wide > 1) failures.push('390 ' + name + ' 横向溢出' + wide + 'px');
      const small = await targets(page);
      if (small.length) failures.push('390 ' + name + ' 点击区不足40px：\n  ' + small.join('\n  '));
      await shot(page, '390-' + name, !name.startsWith('room') && !name.startsWith('account'));
      if (name === 'practice-code') {
        // 量题面正文在屏幕上真正露出来的高度，和它被几层滚动框裁掉多少。
        const seen = await page.locator('.problem-body').evaluate((el) => {
          let { top, bottom } = el.getBoundingClientRect();
          const full = bottom - top;
          for (let node = el.parentElement; node; node = node.parentElement) {
            if (getComputedStyle(node).overflowY === 'visible') continue;
            const box = node.getBoundingClientRect();
            top = Math.max(top, box.top);
            bottom = Math.min(bottom, box.bottom);
          }
          return { shown: Math.round(bottom - top), full: Math.round(full) };
        });
        if (seen.shown < Math.min(seen.full, 240)) failures.push('390 代码题题面只露出' + seen.shown + 'px');
      }
      if (name === 'home' || name === 'prepare') {
        const size = await page.locator('.lz-nav nav button').first().evaluate((el) => parseFloat(getComputedStyle(el).fontSize));
        if (size < 12) failures.push('顶部导航字号' + size);
      }
    });
    await context.close();
  },

  async keyboard() {
    const { context, page } = await fresh();
    await page.goto(url);
    await btn(page, '用示例项目体验').waitFor();
    const tabTo = async (name) => {
      for (let i = 0; i < 90; i++) {
        await page.keyboard.press('Tab');
        const state = await page.evaluate(() => {
          const el = document.activeElement;
          if (el === document.body) return { text: '', ring: true };
          const ring = (node) => { const s = getComputedStyle(node); return s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0; };
          return { text: (el.getAttribute('aria-label') || el.textContent || '').trim(), ring: ring(el) || (!!el.closest('.lz-input') && ring(el.closest('.lz-input'))) };
        });
        if (!state.ring) failures.push('键盘焦点看不出来：' + state.text.slice(0, 20));
        if (typeof name === 'string' ? state.text === name : name.test(state.text)) return;
      }
      throw new Error('按Tab到不了：' + name);
    };
    await tabTo(/60秒猜一段代码/);
    await page.keyboard.press('Enter');
    await page.locator('.mind-play').waitFor();
    assert.match(await focused(page), /^H1 /);
    await tabTo('看懂了，盖住开始猜');
    await page.keyboard.press('Enter');
    await page.locator('.mind-option input').first().focus();
    await page.keyboard.press('Space');
    await tabTo('就是它');
    const first = await page.locator('.mind-count').innerText();
    await page.keyboard.press('Enter');
    await page.waitForFunction((text) => document.querySelector('.mind-reveal') || document.querySelector('.mind-count')?.innerText !== text, first);
    assert.match(await focused(page), /^H[12] /, '下一题出现后焦点要在新内容上');
    await tabTo('当场对质');
    await page.keyboard.press('Enter');
    await page.locator('.mind-shelf button').first().waitFor();
    assert.match(await focused(page), /^H1 /);
    await tabTo('就说它').catch(() => tabTo(/行$/));
    await page.keyboard.press('Enter');
    await page.locator('.duel-board').waitFor({ timeout: 40000 });
    assert.match(await focused(page), /^(H[123]|MAIN|TEXTAREA) /, '进入新内容后焦点不能掉回页面顶部');
    await tabTo('面试准备');
    await page.keyboard.press('Enter');
    await btn(page, '用示例项目体验').waitFor();
    await tabTo('用示例项目体验');
    await page.keyboard.press('Enter');
    await page.locator('.agenda-open:enabled').waitFor();
    await page.getByRole('button', { name: '开始面试', disabled: false }).waitFor();
    assert.match(await focused(page), /^H1 /);
    await tabTo('开始面试');
    await page.keyboard.press('Enter');
    await page.locator('.lz-room h1').waitFor();
    assert.match(await focused(page), /^(H1|TEXTAREA) /);
    await context.close();
  },

  async practice() {
    const { context, page } = await fresh();
    await demo(page);
    await nav(page, '实战练习');
    const select = page.locator('#wb-task');
    await select.waitFor();
    assert.doesNotMatch((await select.locator('option').allInnerTexts()).join(' '), /Mini-Agent/);
    const value = await select.locator('option').nth(2).getAttribute('value');
    await select.selectOption(value);
    await btn(page, '开始练习').click();
    await page.locator('.wb-root').waitFor();
    await until(page, /^#\/practice\/[^/]+\/[^/]+/);
    const inside = hash(page);
    await page.reload();
    await page.locator('.wb-root').waitFor();
    assert.equal(hash(page), inside);
    await page.goBack();
    await select.waitFor();
    assert.equal(await select.inputValue(), value, '回到目录时停在刚才那题');
    await context.close();
  },

  async classic() {
    const { context, page } = await fresh();
    await demo(page);
    await page.locator('.lz-account > button').click();
    assert.equal(await page.getByRole('link', { name: /旧版/ }).count(), 0, '旧版入口不放在账号菜单里');
    await page.keyboard.press('Escape');
    await nav(page, '面试复盘');
    const link = page.getByRole('link', { name: /打开旧版工作区/ });
    await link.waitFor();
    const old = await context.newPage();
    watch(old);
    await old.goto(url + '?classic=1');
    await old.getByLabel('工作台导航').waitFor();
    await shot(old, 'classic', false);
    const clash = await old.locator('.rail-brand').evaluate((el) => {
      const boxes = [...el.children].map((c) => c.getBoundingClientRect()).filter((b) => b.width);
      return boxes.some((a, i) => boxes.slice(i + 1).some((b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1))
        || boxes.some((b) => b.height > 48 || b.right > el.getBoundingClientRect().right + 1);
    });
    assert.equal(clash, false, '旧版左上角文字重叠');
    await old.getByRole('button', { name: /模拟面试/ }).first().click();
    const back = old.getByRole('button', { name: '返回目录' });
    await back.waitFor();
    await shot(old, 'classic-interview', false);
    await back.click();
    await old.getByLabel('工作台导航').waitFor();
    await context.close();
  },
};

try {
  const ready = await (await fetch(new URL('/api/system/ready', url))).json();
  assert.equal(ready.llm_configured, false, '这份走查只在离线实例上跑');
  for (const [name, run] of Object.entries(groups)) {
    if (only && !only.includes(name)) continue;
    const before = failures.length;
    try {
      await run();
    } catch (e) {
      const page = opened.flatMap((c) => c.pages()).at(-1);
      if (page && out) await page.screenshot({ path: path.join(out, 'failed-' + name + '.png') }).catch(() => undefined);
      failures.push(name + '：' + (page ? page.url() + ' ' : '') + e.message.split('\n').slice(0, 6).join('\n  '));
    }
    for (const context of opened.splice(0)) await context.close().catch(() => undefined);
    console.log((failures.length === before ? 'PASS • ' : 'FAIL • ') + name);
  }
  assert.deepEqual(failures, []);
  assert.deepEqual(errors, []);
} catch (e) {
  console.error(failures.join('\n'), errors);
  process.exitCode = 1;
} finally {
  await browser.close();
}
