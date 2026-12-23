/**
 * 顶栏与找错位走查：四种桌面宽度都不重叠，切页位移为0，窄屏点得到每一项，键盘能走完，读得出现在在哪一项。
 * 在离线实例上跑：PRODUCT_URL=http://127.0.0.1:19350/ node tests/product-nav.mjs
 */
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19350/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const out = process.env.EVIDENCE_DIR;
// 默认参数会把滚动条藏起来，量不出它占的位置。
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge', ignoreDefaultArgs: ['--hide-scrollbars'] });
const errors = [];
async function open(options) {
  const context = await browser.newContext({ storageState, ...options });
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  page.on('pageerror', (e) => errors.push(e.message));
  return page;
}
let storageState;
const btn = (page, name) => page.getByRole('button', { name, exact: typeof name === 'string' }).first();
const bar = (page) => page.getByRole('navigation', { name: '主导航' });
const tabs = (page) => page.getByRole('navigation', { name: '找错位' });
const inBar = (name) => (page) => bar(page).getByRole('button', { name, exact: true });
const inTabs = (name) => (page) => tabs(page).getByRole('button', { name, exact: true });
/** 页面名，怎么进去，顶栏该亮哪一项，子标签该亮哪一项。 */
const stops = [
  ['prepare', inBar('面试准备'), '面试准备'],
  ['find', inBar('找错位'), '找错位'],
  ['mind', (page) => btn(page, '猜我自己的代码'), '找错位', '脑内代码'],
  ['duel', inTabs('当场对质'), '找错位', '当场对质'],
  ['echo', inTabs('你走之后'), '找错位', '你走之后'],
  ['gaps', inTabs('错位清单'), '找错位', '错位清单'],
  ['workbench', inBar('实战练习'), '实战练习'],
  ['history', inBar('面试复盘'), '面试复盘'],
  ['report', (page) => btn(page, '复盘'), '面试复盘'],
];
const arrived = async (page, screen) => {
  await page.waitForFunction((name) => document.querySelector('.lz')?.dataset.screen === name && !document.querySelector('.lz-nav')?.inert, screen);
  await page.locator('.lz main h1, .wb-root h1').first().waitFor();
};
/** 当前这一项，朗读软件念出来的名字。 */
const current = (nav) => nav.locator('[aria-current="page"]').evaluateAll((all) => all.map((el) => el.textContent.replace(/\d+$/, '').trim()));
async function check(page, screen, top, tab) {
  assert.deepEqual(await current(bar(page)), [top], screen + '：顶栏恰好一项是当前页');
  assert.equal(await tabs(page).count(), tab ? 1 : 0, screen + '：子标签只在找错位里面出现');
  if (tab) assert.deepEqual(await current(tabs(page)), [tab], screen + '：子标签恰好一项是当前页');
}
const measure = (page) => page.evaluate(() => {
  const box = (el) => { const r = el.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map((v) => Math.round(v * 100) / 100); };
  const head = document.querySelector('.lz-nav');
  const [brand, nav, tools] = ['.lz-logo', 'nav', '.lz-tools'].map((s) => box(head.querySelector(s)));
  return {
    still: [box(head), brand, nav, ...[...head.querySelectorAll('nav button')].map(box), tools],
    space: [nav[0] - brand[0] - brand[2], tools[0] - nav[0] - nav[2]],
    cut: [...head.querySelectorAll('nav button')].filter((el) => el.scrollWidth > el.clientWidth + 1).length,
    scrolls: document.documentElement.scrollHeight > innerHeight,
    wide: document.documentElement.scrollWidth - document.documentElement.clientWidth,
  };
});
/** 圆角块自己滚动时，滚动条两头要让开圆角。 */
const poking = (page) => page.evaluate(() => [...document.querySelectorAll('.lz *')].filter((el) => {
  const style = getComputedStyle(el);
  if (!/auto|scroll/.test(style.overflowY) || el.scrollHeight <= el.clientHeight + 1) return false;
  const round = parseFloat(style.borderTopRightRadius);
  return round > 6 && !(parseFloat(getComputedStyle(el, '::-webkit-scrollbar-track').marginTop) >= round * .6);
}).map((el) => el.tagName + '.' + el.className));

try {
  // 先练一场，让每一项里都有真东西
  const seed = await open({ viewport: { width: 1280, height: 800 } });
  await seed.goto(url);
  assert.equal((await (await seed.request.get(new URL('/api/system/ready', url).href)).json()).llm_configured, false, '这份走查只在离线实例上跑');
  // 第一次来：只有一个最显眼的按钮，并且说明先试哪个
  await inBar('找错位')(seed).click();
  await arrived(seed, 'find');
  assert.equal(await seed.locator('main .lz-primary').count(), 1);
  assert.match(await seed.locator('.find-way').first().innerText(), /先试这个/);
  assert.ok(await seed.locator('.find-way').last().evaluate((el) => el.getBoundingClientRect().bottom <= innerHeight), '三种找法要在第一屏里看全');
  await inBar('面试准备')(seed).click();
  await btn(seed, '用示例项目体验').click();
  await btn(seed, /3分钟/).click();
  await btn(seed, '开始面试').click();
  await seed.getByRole('textbox', { name: '你的回答' }).fill('我会先确认额度刚好用完时会不会放行，再补一条边界测试。');
  const sent = seed.waitForResponse((r) => r.url().endsWith('/answer'));
  await btn(seed, '发送').click();
  assert.equal((await sent).status(), 200);
  await seed.locator('.lz-input textarea:enabled').waitFor();
  await seed.locator('.lz-room footer').getByRole('button', { name: '结束' }).click();
  await btn(seed, '确认结束').click();
  await arrived(seed, 'report');
  storageState = await seed.context().storageState();
  await seed.context().close();

  // 桌面：不重叠，位移为0
  for (const [width, height] of [[1024, 768], [1280, 800], [1280, 700], [1440, 900], [1920, 1080]]) {
    const page = await open({ viewport: { width, height } });
    await page.goto(url + '#/prepare');
    await arrived(page, 'prepare');
    const seen = [];
    for (const [screen, go, top, tab] of [...stops, ...stops.slice(0, 1)]) {
      await go(page).click();
      await arrived(page, screen);
      await page.waitForTimeout(300);
      await check(page, screen, top, tab);
      const now = await measure(page);
      const at = width + '×' + height + ' ' + screen;
      assert.ok(now.space.every((gap) => gap >= 12), at + ' 顶栏几块挨得太近：' + now.space);
      assert.equal(now.cut, 0, at + ' 顶栏文字被切掉');
      assert.ok(now.wide <= 0, at + ' 横向溢出' + now.wide);
      assert.deepEqual(await poking(page), [], at + ' 滚动条戳出圆角');
      if (seen.length) assert.deepEqual(now.still, seen[0].still, at + ' 顶栏动了');
      seen.push(now);
      if (out) await page.screenshot({ path: path.join(out, 'nav-' + width + '-' + height + '-' + screen + '.png') });
    }
    assert.ok(seen.some((s) => s.scrolls), width + '：至少有一页要滚动，才量得出滚动条的影响');
    if (height > 760) assert.ok(seen.some((s) => !s.scrolls), width + '：至少有一页不滚动');
    console.log('PASS • ' + width + '×' + height + ' 顶栏高' + seen[0].still[0][3] + '，左边缘' + seen[0].still[0][0] + '，' + seen.length + '次切页位移0');
    await page.context().close();
  }

  // 窄屏：每一项都点得到
  {
    const page = await open({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
    await page.goto(url + '#/prepare');
    await arrived(page, 'prepare');
    let first;
    for (const [screen, go, top, tab] of stops) {
      await go(page).tap();
      await arrived(page, screen);
      await page.waitForTimeout(300);
      await check(page, screen, top, tab);
      const small = await page.evaluate(() => [...document.querySelectorAll('.lz-nav nav button, .find-tabs button')].filter((el) => {
        const box = el.getBoundingClientRect();
        const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        return box.width < 44 || box.height < 44 || box.left < 0 || box.right > innerWidth || !el.contains(hit);
      }).map((el) => el.textContent.trim()));
      assert.deepEqual(small, [], '390 ' + screen + ' 点不准');
      const now = await measure(page);
      assert.ok(now.wide <= 0, '390 ' + screen + ' 横向溢出' + now.wide);
      first ??= now.still;
      assert.deepEqual(now.still, first, '390 ' + screen + ' 顶栏动了');
    }
    console.log('PASS • 390宽每一项都点得到');
    await page.context().close();
  }

  // 键盘走完，焦点落到新页面的标题；减少动态效果时顶栏和卡片都不做位移动画
  {
    const page = await open({ viewport: { width: 1280, height: 800 }, reducedMotion: 'reduce' });
    await page.goto(url + '#/prepare');
    await arrived(page, 'prepare');
    const at = () => page.evaluate(() => (document.activeElement?.tagName || '') + ' ' + (document.activeElement?.textContent || '').trim());
    for (const [screen, go, top, tab] of stops.slice(1)) {
      const target = go(page);
      const name = await target.innerText();
      for (let i = 0; i < 60 && (await at()) !== 'BUTTON ' + name.trim(); i++) await page.keyboard.press('Tab');
      assert.equal(await at(), 'BUTTON ' + name.trim(), screen + '：按Tab能走到');
      await page.keyboard.press('Enter');
      await arrived(page, screen);
      await page.waitForFunction(() => document.activeElement?.tagName === 'H1');
      await check(page, screen, top, tab);
      if (screen === 'find') {
        const moving = await page.evaluate(() => ['.lz-nav nav::before', '.find-pair span'].filter((s) => {
          const [selector, part] = s.split('::');
          return parseFloat(getComputedStyle(document.querySelector(selector), part && '::' + part).transitionDuration) > .01;
        }));
        assert.deepEqual(moving, [], '减少动态效果时不该还有过渡');
      }
      // 从页面开头重新按起，和刚打开页面时一样
      await page.evaluate(() => { document.activeElement?.blur(); getSelection()?.collapse(document.body, 0); });
    }
    console.log('PASS • 键盘走完，焦点落在标题');
    await page.context().close();
  }

  // 有没解决的错位：子标签上有条数，顶栏上有一个点，两处都读得出来
  {
    const page = await open({ viewport: { width: 1280, height: 800 } });
    const gap = (id, kind, over) => ({
      id: id.repeat(32), kind, family: '', thought: '任何异常都会重试三次', actual: '只有超时才重试', state: 'open', step: 0, steps: 3, seen: 1,
      due: false, due_at: new Date(Date.now() + 86400000).toISOString(), history: [], source: { title: 'ask_model', line: 17 }, ...over,
    });
    await page.route('**/api/gaps', (r) => r.fulfill({ json: { due: 1, items: [
      gap('1', 'code', { due: true }), gap('2', 'code'), gap('3', 'retell', { source: { title: '讲一遍项目' } }), gap('4', 'claim', { state: 'held', step: 3, due_at: null }),
    ] } }));
    await page.goto(url + '#/find');
    await arrived(page, 'find');
    await page.locator('.gap-list li').first().waitFor();
    const read = (el) => el.evaluate((node) => (node.getAttribute('aria-describedby') || '').split(' ').filter(Boolean).map((id) => document.getElementById(id)?.textContent).join(' '));
    assert.equal(await read(inBar('找错位')(page)), '今天有1条错位该再验');
    assert.deepEqual(await page.locator('main .lz-primary').allInnerTexts(), ['现在再验'], '今天有该再验的，最显眼的按钮让给它');
    await btn(page, '说我自己的代码').click();
    await arrived(page, 'duel');
    assert.deepEqual(await Promise.all(['脑内代码', '当场对质', '你走之后', '错位清单'].map((name) => read(inTabs(name)(page)))), ['还有2条没解决', '', '还有1条没解决', '还有3条没解决']);
    assert.deepEqual(await tabs(page).locator('i').allInnerTexts(), ['2', '1', '3']);
    await inTabs('错位清单')(page).click();
    await arrived(page, 'gaps');
    assert.deepEqual(await page.locator('.gap-from').evaluateAll((all) => all.map((el) => el.textContent)), ['今天该再验1条', '还没解决2条', '已经解决1条']);
    assert.deepEqual(await page.locator('main :is(h1, h2, h3)').evaluateAll((all) => all.map((el) => el.tagName)), ['H1', 'H2', 'H2', 'H2'], '标题不能跳级');
    console.log('PASS • 没解决的条数看得到也读得出');
    await page.context().close();
  }
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
