// 拿不准的先问一句：复盘页和开场前各问一次，一次一条，不挡开始，习惯页改得回来。
// 在独立的本机离线实例上执行，面法接口用下面编的样例顶上，不向任何模型发请求。
import assert from 'node:assert/strict';
import path from 'node:path';
import { chromium } from 'playwright';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19345/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const dir = process.env.EVIDENCE_DIR;
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const reply = (route, body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
const DEEP = { id: 'd', knob: 'level', line: '少问基础，直接往深里问', state: 'trying', quotes: [], tryout: { ask: true, notice: '', tries: [], question: { when: '上一场', saw: '你有5问讲得很展开', rank: 1 } },
  trial: { wins: 2, ties: 1, losses: 0, before: '请求号存在哪张表里？', after: '唯一索引挡得住同一个请求号，两个请求号其实是同一笔时，你靠什么认出来？' } };
const PLAIN = { id: 'p', knob: 'form', line: '少用术语，换成平常话问', state: 'trying', quotes: [], tryout: { ask: true, notice: '', tries: [], question: { when: '上一场', saw: '你有2次追问题里的词是什么意思', rank: 0 } }, trial: {} };
const NOTICE = { id: 't', line: '一次只问一句短的', notice: '这一场会试一个新问法：一次只问一句短的。大约一半的问题会这样问，面完你来定留不留。' };
const errors = [];
let rows = [], sent = [], sid = '', deny = false;
try {
  const p = await (await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })).newPage();
  p.setDefaultTimeout(20000);
  p.on('pageerror', (e) => errors.push(e.message));
  await p.route('**/api/studio/interview-plan/**', async (route) => {
    const res = await route.fetch();
    return reply(route, { ...(await res.json()), tryout: NOTICE }, res.status());
  });
  await p.route('**/api/approaches**', (route) => {
    const at = new URL(route.request().url()).pathname, body = route.request().postDataJSON?.();
    if (at.endsWith('/feedback')) return reply(route, { ok: true });
    if (at.includes('/sessions/')) return reply(route, { state: 'done', found: [], kept: [], trying: [], dropped: [], noted: [], reason: '', asking: rows.map(({ id, line }) => ({ id, line })) });
    if (route.request().method() !== 'POST') return reply(route, { items: rows });
    if (deny) { deny = false; return reply(route, { detail: '服务暂时没有回应。' }, 503); }
    sent.push([at.split('/').at(-1), body.action]);
    const row = rows.find((one) => at.endsWith('/' + one.id));
    Object.assign(row, { state: { keep: 'on', drop: 'off' }[body.action] || body.action, tryout: null });
    return reply(route, row);
  });
  const fresh = (...picked) => { rows = structuredClone(picked).map((row) => ({ ...row, session_id: sid })); };
  async function shoot(name, where) {
    for (const [tag, width, height] of [['1440', 1440, 900], ['390', 390, 844]]) {
      await p.setViewportSize({ width, height });
      await p.waitForTimeout(250);
      assert.ok((await p.evaluate(() => document.documentElement.scrollWidth - innerWidth)) <= 1, name + ' ' + tag + ' 横向溢出');
      await where.scrollIntoViewIfNeeded();
      if (dir) await p.screenshot({ path: path.join(dir, name + '-' + tag + '.png') });
    }
    await p.setViewportSize({ width: 1440, height: 900 });
  }

  // 先面一场。第一次来还没有学到什么，不问。
  await p.goto(url);
  await p.getByRole('button', { name: '用示例项目体验', exact: true }).click();
  await p.locator('.how-goes').waitFor();
  assert.equal(await p.locator('.how-goes .asking').count(), 0);
  const started = p.waitForResponse((r) => r.url().includes('/interview-session/') && r.request().method() === 'POST');
  await p.locator('.start-interview:enabled').click();
  sid = (await (await started).json()).session_id;
  await p.locator('.lz-room h1').waitFor();
  const mid = p.url().split('/room/')[1].split('/')[0];
  await p.getByRole('textbox', { name: '你的回答' }).fill('我负责订单接口的重复请求处理，用请求号查一遍，处理过就返回旧结果。');
  await p.getByRole('button', { name: '发送', exact: true }).click();
  await p.waitForResponse((r) => r.url().endsWith('/answer'));
  await p.locator('.room-controls .lz-secondary:enabled').first().waitFor();

  // 复盘页：说的是“这一场”“下一场”，点完那条还在，能改回来。
  fresh(DEEP, PLAIN);
  await p.locator('footer').getByRole('button', { name: '结束' }).click();
  const confirm = p.getByRole('dialog').getByRole('button', { name: /结束/ });
  if (await confirm.first().waitFor({ timeout: 4000 }).then(() => true, () => false)) await confirm.first().click();
  await p.getByRole('tab', { name: '本场结论' }).click();
  const next = p.locator('.next-time');
  await next.locator('.asking').waitFor();
  assert.equal(await next.locator('.asking').count(), 1);
  assert.match(await next.innerText(), /这一场你有2次追问题里的词是什么意思。下一场少用术语，换成平常话问，行吗？/);
  assert.doesNotMatch(await next.innerText(), /试用中|没有看出需要改的地方/);
  fresh(DEEP);
  await p.reload();
  await p.getByRole('tab', { name: '本场结论' }).click();
  await next.locator('.asking dl').waitFor();
  await shoot('after', next);
  await next.getByRole('button', { name: /^行，就这样/ }).click();
  await next.getByText('好，下一场起就这样问。').waitFor();
  await next.getByRole('switch', { name: /少问基础，直接往深里问/ }).waitFor();
  await shoot('after-yes', next);

  // 习惯那一页：没点过的在这里也能答，答完能开能关。
  fresh(DEEP);
  await next.getByRole('button', { name: '看看面试官还知道什么' }).click();
  const page = p.getByRole('region', { name: '怎么面你' });
  await page.locator('.asking').waitFor();
  assert.match(await page.innerText(), /上一场你有5问讲得很展开。以后少问基础，直接往深里问，行吗？/);
  await shoot('habits', page);
  await page.getByRole('button', { name: /^不用，照旧/ }).click();
  await page.getByText('好，照旧。这一条以后不再问你。').waitFor();
  await page.getByRole('switch', { name: /少问基础，直接往深里问/ }).click();
  await p.waitForFunction(() => document.querySelector('.habit:not(.off) [role=switch]'));
  assert.deepEqual(sent.slice(-2), [['d', 'drop'], ['d', 'on']]);

  // 开场之前：要紧的那条先问，只问一条，没有排练结果就不摆前后两句；不点也能开始。
  fresh(DEEP, PLAIN);
  sent = [];
  await p.goto('about:blank');
  await p.goto(url + '#/prepare/' + mid);
  const box = p.locator('.how-goes');
  await box.locator('.asking').waitFor();
  assert.equal(await box.locator('.asking').count(), 1);
  assert.match(await box.innerText(), /上一场你有2次追问题里的词是什么意思。这场少用术语，换成平常话问，行吗？/);
  assert.equal(await box.locator('.asking dl').count(), 0);
  await p.locator('.start-interview:enabled').waitFor();
  // 没记上要说清，按钮还在，不影响开始。
  deny = true;
  await box.getByRole('button', { name: /^不用，照旧/ }).click();
  await box.getByText('没记上，不影响开始。').waitFor();
  assert.ok(await p.locator('.start-interview').isEnabled());
  await box.getByRole('button', { name: /^不用，照旧/ }).click();
  await box.getByText('好，照旧。这一条以后不再问你。').waitFor();
  assert.equal(await box.locator('.asking').count(), 0, '答完不接着问下一条');
  assert.deepEqual(sent, [['p', 'drop']]);

  fresh(DEEP);
  sent = [];
  await p.reload();
  await box.locator('.asking').waitFor();
  assert.match(await box.innerText(), /上一场你有5问讲得很展开。这场少问基础，直接往深里问，行吗？[\s\S]*原来会这样问[\s\S]*改了会这样问/);
  await shoot('before', box);
  await box.getByRole('button', { name: /^行，就这样/ }).click();
  await box.getByText('好，这场就这样问。').waitFor();
  assert.match(await box.innerText(), /这场会按你的习惯来\s*少问基础，直接往深里问/);
  assert.deepEqual(sent, [['d', 'keep']]);
  await shoot('before-yes', box);

  // 不点，直接开始。
  fresh(DEEP);
  sent = [];
  await p.reload();
  await box.locator('.asking').waitFor();
  await p.locator('.start-interview:enabled').click();
  await p.locator('.lz-room h1').waitFor();
  assert.deepEqual(sent, []);
  assert.deepEqual(errors, []);
  console.log(JSON.stringify({ passed: true }));
} finally {
  await browser.close();
}
