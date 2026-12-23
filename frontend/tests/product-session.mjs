/**
 * 给一场起标题、删除一场：标题刷新后还在，删除前说清会删掉什么、删不掉什么，删完停在合理的位置，全程可以只用键盘。
 * 在离线实例上跑：PRODUCT_URL=http://127.0.0.1:19350/ node tests/product-session.mjs
 */
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19350/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const out = process.env.EVIDENCE_DIR;
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const context = await browser.newContext({ viewport: { width: 1280, height: 860 }, acceptDownloads: true });
const page = await context.newPage();
page.setDefaultTimeout(15000);
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
// 离开没结束的面试间时浏览器会问一句，这里放行。别的弹窗都算标题里的东西被执行了。
page.on('dialog', (d) => {
  if (d.type() === 'beforeunload') return void d.accept();
  errors.push('弹出了' + d.type());
  void d.dismiss();
});
const btn = (name, on = page) => on.getByRole('button', { name, exact: typeof name === 'string' }).first();
const snap = async (name, on = page) => { if (out) { await on.waitForTimeout(250); await on.screenshot({ path: path.join(out, 'session-' + name + '.png') }); } };
const api = (method, address, body) => page.evaluate(async ([method, address, body]) => {
  const reply = await fetch('/api/' + address, {
    method, body: body && JSON.stringify(body),
    headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + localStorage.getItem('pp_v2_token') },
  });
  if (!reply.ok) throw Error(address + ' ' + reply.status);
  return reply.status === 204 ? undefined : reply.json();
}, [method, address, body]);
const focused = () => page.evaluate(() => document.activeElement?.getAttribute('aria-label') || document.activeElement?.textContent.trim() || document.activeElement?.tagName);
const picker = page.getByRole('combobox', { name: '选择场次' });
const labels = () => picker.locator('option').allInnerTexts();
const current = () => new URL(page.url()).hash.split('/')[3];

try {
  await page.goto(url);
  const starting = page.waitForRequest((r) => r.postDataJSON?.()?.operation === 'start');
  await btn('用示例项目体验').click();
  await btn('开始面试').click();
  const opened = await starting;
  const mission = opened.url().split('/').at(-1), plan = opened.postDataJSON();
  for (const answer of ['超时之后我按请求号去重，再重试三次。', '失败率没有统计过。']) {
    await page.getByRole('textbox', { name: '你的回答' }).fill(answer);
    const sent = page.waitForResponse((r) => r.url().endsWith('/answer'));
    await btn('发送').click();
    await sent;
    await page.waitForFunction(() => !document.querySelector('.lz-input textarea')?.disabled);
  }
  await btn('结束').click();
  await btn('确认结束').click();
  await page.locator('.report .lz-tabs').waitFor();
  const first = current();
  const state = async () => (await api('GET', 'studio/state/' + mission)).interview_session;
  /** 照第一场的安排再面一场，不经过页面。 */
  async function play(answers, finish = true) {
    let now = await state();
    if (!now || now.status === 'finished') now = await api('POST', 'studio/interview-session/' + mission, { ...plan, expected_revision: now?.revision || 0 });
    for (const answer of answers) {
      await api('POST', 'studio/interview-session/' + mission + '/answer', {
        session_id: now.session_id, expected_revision: now.revision, answer, client_submission_id: crypto.randomUUID().replaceAll('-', ''),
      });
      now = await state();
    }
    if (finish) await api('POST', 'studio/interview-session/' + mission, { operation: 'finish', expected_revision: now.revision });
    return now.session_id;
  }
  const second = await play(['重试超过三次就转人工。']);
  const third = await play(['我把请求号存进数据库，用唯一约束挡住重复。']);

  // ---- 起标题，只用键盘 ----
  await page.goto('about:blank');
  await page.goto(url + '#/report/' + mission + '/' + third);
  await picker.waitFor();
  assert.deepEqual((await labels()).map((l) => l.split(' · ')[0]), ['第3场', '第2场', '第1场']);
  const more = btn('更多操作');
  await more.focus();
  await page.keyboard.press('Enter');
  await page.keyboard.press('Tab');
  assert.equal(await focused(), '起个标题');
  await page.keyboard.press('Enter');
  const naming = page.getByRole('dialog', { name: '给这一场起个标题' });
  const field = naming.getByRole('textbox', { name: '标题' });
  await naming.waitFor();
  assert.ok(await field.evaluate((el) => el === document.activeElement), '打开就能直接打字');
  await page.keyboard.type('一面前测' + '很'.repeat(60));
  assert.equal((await field.inputValue()).length, 40, '最多40个字');
  await field.fill('');
  await page.keyboard.type('一面前测');
  await snap('title');
  await page.keyboard.press('Enter');
  await naming.waitFor({ state: 'hidden' });
  assert.equal(await focused(), '更多操作', '关掉以后焦点回到菜单按钮');
  await page.waitForFunction(() => /一面前测/.test(document.querySelector('.report header select')?.textContent || ''));
  await page.reload();
  await picker.waitFor();
  assert.match((await labels())[0], /^第3场 · 一面前测 · 开始/, '刷新后还在');
  const saving = page.waitForEvent('download');
  await btn('导出笔记').click();
  const note = fs.readFileSync(await (await saving).path(), 'utf8');
  assert.equal(note.split('\n')[0], '# 面试复盘 · 一面前测');

  // 标题只当文字：写标记也不会变成页面里的东西
  await more.click();
  await btn('改标题').click();
  await field.fill('<img src=x onerror=alert(1)>');
  await btn('保存').click();
  await page.waitForFunction(() => /<img src=x/.test(document.querySelector('.report header select')?.textContent || ''));
  assert.equal(await page.locator('.report img').count(), 0);
  await more.click();
  await btn('改标题').click();
  await field.fill('');
  await btn('保存').click();
  await page.waitForFunction(() => !/<img/.test(document.querySelector('.report header select')?.textContent || ''));
  assert.match((await labels())[0], /^第3场 · 面试 · /, '留空就恢复原来的叫法');

  // ---- 删除，先说清楚 ----
  await picker.selectOption(second);
  await page.waitForFunction((sid) => location.hash.includes(sid), second);
  const removing = page.getByRole('dialog', { name: '删除这一场？' });
  const removals = [];
  page.on('request', (r) => r.method() === 'DELETE' && removals.push(r.url()));
  // 没问清楚会带走什么之前不让删
  await page.route('**/removal', (r) => r.fulfill({ status: 503, json: { detail: '服务正忙。' } }));
  await more.click();
  await btn('删除这一场').click();
  await removing.getByRole('alert').waitFor();
  assert.ok(await removing.getByRole('button', { name: '删除这一场' }).isDisabled());
  await page.unroute('**/removal');
  await removing.getByRole('button', { name: '重试' }).click();
  await removing.getByText('会一起删掉，找不回来').waitFor();
  const said = await removing.innerText();
  assert.match(said, /第2场 · 面试/);
  assert.match(said, /1问回答和讲评/);
  assert.match(said, /留着不动\s+同一投递的另外2场、档案和原文件、别处找到的错位/);
  assert.match(said, /删不掉\s+已经导出的文件，和面试时发给模型的内容/);
  assert.doesNotMatch(said, /0(次|条|问)/, '没有的东西不列');
  await snap('remove');
  await page.keyboard.press('Escape');
  await removing.waitFor({ state: 'hidden' });
  assert.equal((await labels()).length, 3);
  assert.deepEqual(removals, [], '没确认就什么都不删');
  assert.equal(await focused(), '更多操作');
  // 全程键盘：菜单按钮，菜单最后一项，默认停在“留着”，再按一次Tab才到删除
  await page.keyboard.press('Enter');
  const inMenu = await page.locator('.report .lz-menu button').count();
  for (let i = 0; i < inMenu; i++) await page.keyboard.press('Tab');
  assert.equal(await focused(), '删除这一场');
  await page.keyboard.press('Enter');
  await removing.getByText('会一起删掉，找不回来').waitFor();
  assert.equal(await focused(), '留着', '默认停在不删的那一边');
  await page.keyboard.press('Tab');
  assert.equal(await focused(), '删除这一场');
  await page.keyboard.press('Enter');
  await page.getByText('已删除这一场').waitFor();
  assert.equal(removals.length, 1);
  assert.equal(current(), first, '停在更早的相邻一场');
  assert.deepEqual((await labels()).map((l) => l.split(' · ')[0]), ['第2场', '第1场']);
  assert.equal(await focused(), '更多操作', '焦点不丢');
  await snap('removed');

  // 删掉的那场留在浏览历史里，回去也不报错
  await page.goBack();
  await page.waitForFunction((sid) => !location.hash.includes(sid), second);
  assert.ok([first, third].includes(current()));

  // ---- 投递列表里也能改标题和删除 ----
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '面试复盘' }).click();
  const past = page.getByRole('region', { name: /的历次复盘$/ });
  await past.waitFor();
  assert.equal(await past.getByRole('listitem').count(), 2);
  await past.getByRole('button', { name: /^改标题：第2场/ }).click();
  await field.fill('系统设计加练');
  await btn('保存').click();
  await past.getByText('系统设计加练').waitFor();
  await snap('list');
  await past.getByRole('button', { name: /^系统设计加练\s*第2场/ }).click();
  await picker.waitFor();
  assert.equal(current(), third, '点哪一场就看哪一场');
  await page.goBack();
  await past.waitFor();
  // 没删成要说出来，再点一次还能删
  await page.route('**/sessions/' + third, (r) => r.request().method() === 'DELETE' ? r.fulfill({ status: 500, json: { detail: '数据库正忙。' } }) : r.continue());
  await past.getByRole('button', { name: /^删除这一场：第2场/ }).click();
  await removing.getByText('会一起删掉，找不回来').waitFor();
  await removing.getByRole('button', { name: '删除这一场' }).click();
  await removing.getByText('没删掉。数据库正忙。').waitFor();
  assert.equal(await past.getByRole('listitem').count(), 2);
  await page.unroute('**/sessions/' + third);
  await removing.getByRole('button', { name: '删除这一场' }).click();
  await past.waitFor({ state: 'hidden' });
  const card = page.locator('.lz-target h2');
  await page.waitForFunction(() => document.activeElement?.matches('.lz-target h2'), null, { timeout: 5000 });
  assert.equal(await card.count(), 1, '投递还在');

  // ---- 最后一场也删掉，回到列表，档案还在 ----
  await btn('复盘').click();
  await page.locator('.report .lz-tabs').waitFor();
  assert.equal(await picker.count(), 0);
  await more.click();
  await btn('删除这一场').click();
  await removing.getByText('会一起删掉，找不回来').waitFor();
  assert.doesNotMatch(await removing.innerText(), /同一投递的另外/);
  await removing.getByRole('button', { name: '删除这一场' }).click();
  await page.waitForFunction(() => location.hash === '#/history');
  await page.waitForFunction(() => document.activeElement?.matches('.lz-target h2'), null, { timeout: 5000 });
  assert.equal(await page.getByRole('button', { name: '复盘', exact: true }).count(), 0);
  await snap('none-left');
  await btn('查看档案').click();
  await page.getByText('智能订单助手').first().waitFor();

  // ---- 误开的一场，直接在列表里结束并删除 ----
  await play(['先查日志，再决定要不要重试。']);
  await play([], false);
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '面试复盘' }).click();
  await past.getByText('还没结束').waitFor();
  await past.getByRole('button', { name: /^删除这一场：第2场/ }).click();
  await removing.getByText('这一场还没结束，删除会先替你结束它。').waitFor();
  await snap('unfinished');
  await removing.getByRole('button', { name: '结束并删除' }).click();
  await past.waitFor({ state: 'hidden' });
  assert.equal(await page.getByRole('button', { name: '继续面试' }).count(), 0);

  // ---- 旧标签页还停在删掉的那场面试间，点“结束”不能结束后来新开的一场 ----
  const mistaken = await play([], false);
  const old = await context.newPage();
  old.setDefaultTimeout(15000);
  await old.goto(url + '#/room/' + mission);
  await old.getByRole('textbox', { name: '你的回答' }).waitFor();
  const before = await state();
  await api('POST', 'studio/interview-session/' + mission, { operation: 'finish', expected_revision: before.revision });
  await api('DELETE', 'studio/report/' + mission + '/sessions/' + mistaken);
  const fresh = await play([], false);
  assert.equal((await state()).revision, before.revision, '新一场的版本号和删掉的那场一样，旧页面只凭版本号分不出来');
  await btn('结束', old).click();
  const answered = old.waitForResponse((r) => r.request().postDataJSON?.()?.operation === 'finish');
  await btn('确认结束', old).click();
  assert.equal((await answered).status(), 409);
  assert.deepEqual([(await state()).session_id, (await state()).status], [fresh, 'running'], '新开的一场还在进行');
  await old.close();

  // ---- 窄屏：每一处都点得到，弹窗不出边 ----
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '面试复盘' }).click();
  await past.waitFor();
  for (const tool of await past.getByRole('button').all()) {
    const box = await tool.boundingBox();
    assert.ok(box.height >= 40 && box.x >= 0 && box.x + box.width <= 390, '手指点得到');
  }
  await past.getByRole('button', { name: /^删除这一场：第1场/ }).click();
  await removing.getByText('会一起删掉，找不回来').waitFor();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await snap('remove-390');
  assert.deepEqual(errors, []);
  console.log('PASS • 标题刷新后还在并进导出；删除先说清楚，键盘走得完，删完停在相邻一场或列表；旧标签页结束不了新开的一场');
} finally {
  await browser.close();
}
