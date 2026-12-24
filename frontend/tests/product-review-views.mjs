// 复盘三段视图：先给结论，三个视图互斥，每段最多展开一层，旧场次照样能看。
// 场次由离线面试真实产生，讲评和更多问答是合成的，不请求模型。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';
import { earlyReport, fullReport, helpedReport, id, older, oldReport, sid } from './report-sample.mjs';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge', ignoreDefaultArgs: ['--hide-scrollbars'] });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
const p = await context.newPage();
p.setDefaultTimeout(12000);
const errors = [], asked = [];
p.on('pageerror', (e) => errors.push(e.message));
const btn = (name) => p.getByRole('button', { name, exact: true }).first();
const tab = (name) => p.getByRole('tab', { name });
const place = () => p.evaluate(() => location.hash.split('/')[4] || '');
async function answer(text) {
  await p.getByLabel('你的回答').fill(text);
  const sent = p.waitForResponse((r) => r.url().endsWith('/answer'));
  await btn('发送').click();
  assert.equal((await sent).status(), 200);
  await p.waitForFunction(() => !document.querySelector('.lz-input textarea')?.disabled);
}
/** 只有一个视图露着，而且没有折叠套折叠。 */
async function only(view) {
  await p.locator('#view-' + view).waitFor();
  const seen = await p.locator('main [role=tabpanel]').evaluateAll((all) => all.filter((e) => e.getClientRects().length).map((e) => e.id));
  assert.deepEqual(seen, ['view-' + view]);
  assert.equal(await p.locator('main details details').count(), 0, '折叠里不能再套折叠');
  assert.equal(await p.locator('[role=tab][aria-selected=true]').getAttribute('id'), 'tab-' + view);
  assert.equal(await p.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth), true, '页面不能左右滚');
}
async function snap(name) {
  if (process.env.EVIDENCE_DIR) await p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, 'review-' + name + '.png'), fullPage: true });
}
let shape = (data) => data, online = false;
try {
  await p.goto(url);
  await btn('用示例项目体验').click();
  await btn('开始面试').click();
  await answer('我负责超时后的工具重试和去重。');
  await answer('当时没有做重放压测，只跑过一次端到端测试。');
  await btn('结束').click();
  await btn('确认结束').click();

  // 没连接模型时给不出结论，直接看原话。没有的东西不留空位。
  await only('turns');
  assert.equal(await p.locator('.lz-questions button').count(), 2);
  assert.equal(await p.locator('.stages').count(), 0, '只有一个环节时不用筛');
  await tab('本场结论').click();
  await only('verdict');
  await p.locator('#verdict-title', { hasText: '没有连接模型' }).waitFor();
  assert.equal(await p.locator('.keeps').count(), 0);
  await p.locator('.verdict').getByRole('button', { name: '逐题回看' }).click();
  await only('turns');
  await tab('证据与记录').click();
  await only('records');
  assert.match(await p.locator('.recap-meta').innerText(), /^2次作答/);
  assert.equal(await p.locator('.ask-list, .source-comparison, .boundary-review').count(), 0);
  const mission = await p.evaluate(() => location.hash.split('/')[2]);

  await context.route(/\/api\/studio\/report\/[0-9a-f]+$/, async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: shape(await response.json()) });
  });
  await context.route('**/api/studio/dossiers', async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), ai: online } });
  });
  await context.route('**/api/studio/report/*/sessions/**', (route) => {
    asked.push(new URL(route.request().url()).pathname.split('/').slice(-2).join('/'));
    return route.fulfill({ status: 503, json: { detail: '模型暂时没有返回结果。' } });
  });
  async function openReport(next, where = '') {
    shape = next;
    await p.goto('about:blank');
    await p.goto(url + '#/report/' + mission + (where && '/' + where));
    await p.getByRole('tablist', { name: '复盘内容' }).waitFor();
  }

  // 有结论的场次：先看结论，旧建议和精读都不再出现，同一场只有一套说法。
  online = true;
  await openReport(fullReport);
  await only('verdict');
  assert.equal(await place(), 'verdict');
  assert.match(await p.locator('#verdict-title').innerText(), /有机会过/);
  assert.equal(await p.locator('.fixes > li').count(), 2);
  assert.equal(await p.locator('.session-summary, .reading-view').count(), 0);
  assert.match(await p.locator('.keeps').innerText(), /先查再写/);
  await btn('请他们听这一场').waitFor();
  await snap('verdict-1440');
  // 只有一处带练习题时，几张卡片的“重答这一问”也要在同一条线上。
  await openReport((data) => {
    const full = fullReport(data), points = full.session_feedback.at(-1).points;
    points[0].drill = { id: 'outbox', title: '订单和消息一起落库' };
    return full;
  });
  await only('verdict');
  await p.locator('.fixes').getByRole('button', { name: /练一道题/ }).waitFor();
  const level = await p.locator('.fixes > li').evaluateAll((all) => all.map((li) => [li.getBoundingClientRect().top, li.querySelector('.actions').getBoundingClientRect().top].map(Math.round)));
  assert.equal(new Set(level.map(([top]) => top)).size, 1, '宽屏下几处并排');
  assert.equal(new Set(level.map(([, top]) => top)).size, 1, '按钮行要齐平：' + JSON.stringify(level));
  await snap('verdict-drill');
  await openReport(fullReport);
  await only('verdict');
  // 面试官这场没有故意说错：只在记录里带一句，不在结论里单占一行。
  await openReport((data) => ({ ...fullReport(data), probes: { [sid]: { revisits: [], slip: { asked: false } } } }));
  await only('verdict');
  assert.doesNotMatch(await p.locator('main').innerText(), /故意说错/);
  await tab('证据与记录').click();
  assert.match(await p.locator('.recap-meta').innerText(), /面试官没有故意说错$/);
  await openReport(fullReport);
  await only('verdict');
  assert.doesNotMatch(await p.locator('#view-records .recap-meta').allInnerTexts().then((t) => t.join('')), /故意说错/);

  // 三个视图来回切，标签和下面内容的起点都不动。
  const frame = () => p.evaluate(() => {
    const box = (selector) => { const r = [...document.querySelectorAll(selector)].find((e) => e.getClientRects().length).getBoundingClientRect(); return [r.x, r.y].map(Math.round); };
    scrollTo(0, 0);
    return [box('main h1'), box('[role=tablist]'), box('#tab-records'), box('[role=tabpanel] .lz-card')];
  });
  const first = await frame();
  for (const name of ['逐题回看', '证据与记录', '本场结论', '证据与记录']) {
    await tab(name).click();
    assert.deepEqual(await frame(), first, name + '不能让标签和内容跳动');
  }
  // 只用键盘走一遍：左右键换标签，两头相接，Tab落进内容里。
  await tab('证据与记录').press('ArrowRight');
  await only('verdict');
  await p.keyboard.press('ArrowLeft');
  await only('records');
  await p.keyboard.press('Home');
  await only('verdict');
  assert.equal(await p.evaluate(() => document.activeElement.id), 'tab-verdict');
  assert.equal(await p.locator('[role=tab][tabindex="0"]').count(), 1);
  await p.keyboard.press('Tab');
  assert.ok(await p.evaluate(() => !!document.activeElement.closest('#view-verdict')));

  // 结论里的缺口一下就到那一问的重答框，后退回到结论。
  await p.locator('.fixes > li').first().getByRole('button', { name: '重答这一问' }).click();
  await only('turns');
  await p.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === '重答内容');
  assert.equal(await p.locator('#review-question').innerText(), '消息队列不参加数据库事务，你说的事务管得到它吗？');
  assert.match(await p.locator('.turn-gap').innerText(), /两个系统/);
  assert.equal(await place(), id(3, 'a'));
  await p.goBack();
  await only('verdict');
  await p.goForward();
  await only('turns');
  assert.equal(await place(), id(3, 'a'));

  // 列表上能看出每一问的结果；筛选、搜索能叠着用，也能一步清掉。
  const listed = p.locator('.lz-questions button');
  const pill = (name) => p.locator('.stages').getByRole('button', { name });
  assert.equal(await listed.count(), 7);
  assert.deepEqual(await listed.locator('b').allInnerTexts(), ['讲清了', '缺关键一步', '没答出来', '讲清了', '缺关键一步', '缺关键一步']);
  assert.equal(await pill('系统设计').count(), 0, '没走到的环节不占位');
  await pill('源码推演').click();
  assert.equal(await listed.count(), 2);
  await p.getByLabel('搜索问题和回答').fill('没测过');
  assert.equal(await listed.count(), 1);
  assert.equal(await pill('全部').locator('small').innerText(), '1');
  await p.getByLabel('搜索问题和回答').fill('找不到的词');
  await p.getByText('没有匹配的对话。').waitFor();
  await btn('看全部7条').click();
  assert.equal(await listed.count(), 7);
  // 交过代码的那一问归在独立编程里，右边跟着换过去。
  await pill('独立编程').click();
  assert.equal(await listed.count(), 1);
  assert.match(await p.locator('.receipts').innerText(), /处理作业重复投递与冲突[\s\S]*未通过 · 5\/7/);
  await btn('实际提交的代码').click();
  assert.match(await p.locator('.code-tabs pre').innerText(), /def handle/);
  await btn('应用后你又改了什么').click();
  assert.equal(await p.locator('.code-tabs pre').count(), 1, '代码只展开一段');
  await snap('code-1440');

  // 从记录跳过去，挡着它的筛选自动清掉，选中的一问露在列表里。
  await pill('自我介绍').click();
  await tab('证据与记录').click();
  assert.match(await p.locator('.passage').innerText(), /系统设计\s*没走到/);
  await snap('records-1440');
  await btn('新人入职后前三个月一般做什么？').click();
  await only('turns');
  assert.equal(await pill('全部').getAttribute('aria-pressed'), 'true');
  assert.ok(await p.evaluate(() => {
    const box = document.querySelector('.lz-questions').getBoundingClientRect(), row = document.querySelector('.lz-questions [aria-pressed=true]').getBoundingClientRect();
    return row.top >= box.top && row.bottom <= box.bottom + 1;
  }));

  // 视图写在网址里，刷新还在原处；换一场从那一场的结论看起。
  await tab('证据与记录').click();
  await p.reload();
  await only('records');
  await p.getByLabel('选择场次').selectOption(older);
  await only('verdict');
  assert.match(await p.locator('#verdict-title').innerText(), /只有2问能评/);
  await p.goBack();
  await only('records');
  assert.equal(await p.getByLabel('选择场次').inputValue(), sid);
  assert.deepEqual(asked, [], '已有结论的场次不再请求模型');

  // 低频的导出都收在一个菜单里。
  const menu = p.getByRole('button', { name: '更多操作' });
  await menu.click();
  await btn('导出全部场次的笔记').waitFor();
  assert.equal(await btn('导出本机通话时序').count(), 0, '没有语音的场次不提它');
  await p.keyboard.press('Escape');
  assert.equal(await p.locator('.report .lz-menu').count(), 0);
  assert.ok(await menu.evaluate((b) => b === document.activeElement));

  // 同一道题答了三次：结论里合成一张卡片，先怎么答、给了什么提示、后来怎么答一眼看完。
  asked.length = 0;
  await openReport(helpedReport);
  await only('verdict');
  const card = p.locator('.fixes > li').first();
  assert.deepEqual(await card.locator('.answer-steps b').allInnerTexts(), ['先答', '提示', '后来答', '换个问法', '后来答']);
  assert.match(await card.innerText(), /消息已经发出去了[\s\S]*提示后答出[\s\S]*没测过[\s\S]*会停下来等它吗[\s\S]*再由后台任务去发[\s\S]*还差什么/);
  assert.doesNotMatch(await card.locator('.asked').innerText(), /没关系/, '标题是原题，不带接话');
  assert.match(await p.locator('.verdict').innerText(), /还没核对完，先没列出来：这一处的复核没有返回结果。/);
  assert.doesNotMatch(await p.locator('.verdict').innerText(), /有几问还没讲评|还可以补一句/);
  assert.match(await p.locator('.keeps').innerText(), /还可以补一句：回读到的/, '只轻轻带一句，不进要补的');
  const sizes = async (name) => {
    for (const [tag, width, height, colorScheme] of [['light', 1440, 900, 'light'], ['dark', 1440, 900, 'dark'], ['390', 390, 844, 'light'], ['390-dark', 390, 844, 'dark']]) {
      await p.setViewportSize({ width, height });
      await p.emulateMedia({ colorScheme });
      assert.equal(await p.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth), true, name + tag + '不能左右滚');
      await snap(name + '-' + tag);
    }
    await p.setViewportSize({ width: 1440, height: 900 });
    await p.emulateMedia({ colorScheme: 'light' });
  };
  await sizes('steps-verdict');
  await tab('逐题回看').click();
  assert.deepEqual(await listed.locator('b').allInnerTexts(), ['讲清了', '合起来看', '合起来看', '缺关键一步', '有一处和实测不同', '缺关键一步', '缺关键一步']);
  assert.equal(await listed.filter({ hasText: '提示后答出' }).count(), 2, '第一次是自己答的，不标');
  assert.doesNotMatch(await listed.nth(2).innerText(), /没关系/);
  await listed.nth(2).click();
  assert.match(await p.locator('#review-question').innerText(), /消息已经发出去了/);
  assert.match(await p.locator('.lz-detail').innerText(), /这道题你答了3次[\s\S]*这道题的讲评[\s\S]*还没说到/);
  assert.equal(await p.locator('.answer-steps [aria-current=true]').count(), 1);
  await sizes('steps-turn');
  await p.locator('.answer-steps').getByRole('button', { name: '看第2问' }).click();
  await p.waitForFunction((want) => location.hash.endsWith(want), id(2, 'a'));
  assert.equal(await p.locator('.lz-detail .aided').count(), 0);
  await listed.nth(4).click();
  assert.match(await p.locator('.lz-detail').innerText(), /有一处和跑出来的不一样[\s\S]*还可以补一句：回读到的/);
  assert.doesNotMatch(await p.locator('main').innerText(), /内部核对用/);
  await listed.nth(0).click();
  await p.getByText('对着原话复核后撤下了').waitFor();
  assert.deepEqual(asked, [], '有一处没复核成也不自己再调模型');

  // 旧场次没有结论：生成失败时说明白，当时的建议照样能看、能重答。
  await openReport(oldReport);
  await btn('重新生成').waitFor();
  assert.deepEqual([...new Set(asked)], ['feedback'].map((x) => sid + '/' + x));
  await only('verdict');
  const brief = p.locator('.session-summary');
  assert.match(await brief.innerText(), /这场当时的建议[\s\S]*在提交前暂停一秒/);
  assert.match(await p.locator('.keeps').innerText(), /再回读第一条的结果。/);
  await snap('old-1440');
  await brief.getByRole('button', { name: '从这里开始重答' }).click();
  await p.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === '重答内容');
  assert.equal(await place(), id(2, 'a'));
  // 更早的记录连环节都没有，问答还在。
  await openReport(earlyReport);
  await only('turns');
  assert.equal(await listed.count(), 3);
  assert.match(await p.locator('.lz-detail').innerText(), /验证方法还可以再具体/);
  await tab('本场结论').click();
  await p.getByText('这是早先的记录，没有整场结论').waitFor();

  // 很长的内容和很窄的屏幕。
  const wide = { times: 6, tail: '这里把当时的来龙去脉再讲一遍。https://example.com/' + 'x'.repeat(160) };
  await openReport((data) => fullReport(data, wide));
  for (const width of [390, 1024, 1920]) {
    await p.setViewportSize({ width, height: 844 });
    for (const [name, view] of [['本场结论', 'verdict'], ['逐题回看', 'turns'], ['证据与记录', 'records']]) {
      await tab(name).click();
      await only(view);
      const [title, more] = await p.evaluate(() => ['main h1', '[aria-label=更多操作]'].map((s) => { const r = document.querySelector(s).getBoundingClientRect(); return r.top + r.height / 2; }));
      if (width > 1000) assert.ok(Math.abs(title - more) < 8, width + '宽时页头是一行');
      await snap('long-' + view + '-' + width);
    }
  }
  assert.deepEqual(errors, []);
  console.log('PASS review views: verdict first, one set of comments, one fold level, filters, address, keyboard, old and long sessions');
} catch (e) {
  console.error(errors, asked, await p.evaluate(() => location.hash + ' ' + (document.querySelector('main')?.innerText || '').slice(0, 700)));
  throw e;
} finally {
  await browser.close();
}
