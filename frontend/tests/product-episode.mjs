// 在本地Vite入口运行。只使用合成问答并拦截全部API，不向模型或业务库提交数据。
import assert from 'node:assert/strict';
import path from 'node:path';
import { chromium } from 'playwright';

const origin = new URL(process.env.PRODUCT_URL || 'http://127.0.0.1:19132/');
assert.equal(origin.hostname, '127.0.0.1');
const url = new URL('/tests/report-fixture.html', origin);
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const page = await browser.newPage({ viewport: { width: 1366, height: 960 } });
const errors = [], sent = [];
page.on('pageerror', (error) => errors.push(error.message));
page.setDefaultTimeout(8000);
const btn = (name) => page.getByRole('button', { name, exact: true });
const tab = (name) => page.getByRole('tab', { name }).click();
const turns = [
  ['为什么保留关系数据库？', '当时订单量不大，我们想少维护一个服务。', '如何验证写入延迟？'],
  ['怎样处理不同意见？', '队友担心写入变慢，我写了脚本重放请求。', '你看了哪些指标？'],
  ['这次压测是谁做的？', '我负责本地压测，最终决策由组长做。', '你们怎么确定阈值？'],
  ['后来还有什么变化？', '迭代后重新验证了请求时长。', '哪些条件变了？'],
].map(([question, answer, followup_question], i) => ({
  turn_id: 'turn-' + i, session_id: 'main', stage_id: 'project', stage_title: '项目经历',
  question, answer, followup_question, next_action: 'clarify',
}));
turns.push({ ...turns[0], session_id: 'child', turn_id: 'branch-1', answer: '我用脚本在本地重放了请求。',
  followup_question: '脚本中怎样模拟高峰？' });
const notes = {
  session_id: 'main', priority_turn: 'turn-0', strength_turn: 'turn-2',
  reviewed_turns: ['turn-0', 'turn-1', 'turn-2'], related_turns: ['turn-1', 'turn-2'],
  coverage: { complete: false, read: 3, total: 4, omitted_turns: ['turn-3'], partial_turns: ['turn-2'] },
  strength: '你明确区分了个人工作和团队决策。', priority: '后面谈到的重放和前面的选型是同一次讨论吗？',
  next_step: '从自己的动作开始，重讲这次取舍。', example: '我写了压测脚本，再和组长讨论。',
};
let order = 'retry_first', split = false, offline = false;
const context = { mode: 'practice', goal_id: 'g1', version: 1 };
const goal = { kind: 'goal', id: 'g1', version: 1, status: 'active', payload: { lens: 'verification' }, source_refs: ['old'] };
const plan = { live: { kind: 'full' }, stages: [{ id: 'project', title: '项目经历' }], material: {},
  profile: { company: '海星科技', role: '后端开发工程师' } };
const timeline = { session_id: 'main', plan: { ...plan, context_selection: context }, finished_at: '2026-12-18T07:31:10Z' };
const branch = { ...timeline, session_id: 'child', plan: { ...plan, material: {
  rehearsal: { branch: true, turn_id: 'turn-0', session_id: 'main', stage_id: 'project', question: turns[0].question },
} } };
await page.route('**/*', async (route) => {
  const r = route.request(), target = new URL(r.url());
  if (target.origin !== origin.origin) return route.abort();
  if (!target.pathname.startsWith('/api/')) return route.continue();
  if (target.pathname.startsWith('/api/approaches/')) return route.fulfill({ status: 404, json: { detail: '没有这一项。' } }); // 夹具没有面法，这一块不出现
  // 旧场次请求不到新版结论，当时的建议还在。
  if (target.pathname.endsWith('/feedback')) return route.fulfill({ status: 503, json: { detail: '模型暂时没有返回结果。' } });
  if (r.method() !== 'GET') sent.push(r.postDataJSON());
  const body = sent.at(-1);
  if (target.pathname === '/api/studio/report/synthetic') {
    return route.fulfill({ json: {
      turns, interview_review: { turns: [] }, interview_timelines: [timeline, branch],
      session_notes: offline || split ? [] : [notes], retry_notes: [],
      historical_session_notes: split ? [] : [{ ...notes, priority: '仅限旧版：原先的判断。' }],
    } });
  }
  if (target.pathname.endsWith('/items') && r.method() === 'GET') {
    return route.fulfill({ json: { items: [goal, { kind: 'preference', payload: { order }, status: 'active' }] } });
  }
  if (target.pathname.endsWith('/items') && r.method() === 'POST') {
    if (body.kind === 'split') split = true;
    return route.fulfill({ json: { ...body, id: body.request_id, status: 'active', version: 1 } });
  }
  if (target.pathname.endsWith('/items/g1') && r.method() === 'PATCH') {
    return route.fulfill({ json: { ...goal, status: body.status, version: 2 } });
  }
  errors.push(target.pathname);
  return route.abort();
});

async function checkLayout(width, name) {
  await page.setViewportSize({ width, height: 960 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  if (process.env.EVIDENCE_DIR)
    await page.screenshot({ path: path.join(process.env.EVIDENCE_DIR, name + '.png'), fullPage: true });
}
try {
  const linked = {
    kind: 'advance', focus_quote: turns[0].answer, support_turn: turns[1].turn_id,
    support_quote: turns[1].answer, effect: '让听者听见你做了什么验证。',
  };
  notes.insight = linked;
  notes.schema_version = 'episode_review-v5';
  await page.goto(url.href);
  await btn('重新生成').waitFor();
  const prior = page.locator('.prior-advice');
  assert.equal(await prior.getAttribute('open'), null);
  assert.equal(await page.getByText('仅限旧版：原先的判断。').isVisible(), false);
  await prior.locator('summary').click();
  await page.getByText('仅限旧版：原先的判断。').waitFor();
  await prior.getByRole('button', { name: '回到对应的原话' }).click();
  assert.match(await page.locator('.lz-detail').innerText(), /订单量不大/);
  assert.equal(sent.length, 0);
  notes.schema_version = 'episode_review-v6';
  await page.reload();
  const deep = page.locator('.session-summary');
  await deep.waitFor();
  assert.equal(await deep.locator('q').first().innerText(), turns[0].answer);
  assert.equal(await deep.locator('.later q').count(), 0);
  await checkLayout(390, 'insight-retry');
  const primaryAction = btn('从这里开始重答');
  const advice = deep.locator('.practice-line');
  assert.equal(await advice.isVisible(), false, '先自己重答时不预先给出重讲方案');
  await page.setViewportSize({ width: 390, height: 760 });
  await page.evaluate(() => window.scrollTo(0, 0));
  const actionBox = await primaryAction.boundingBox();
  assert.ok(actionBox && actionBox.y + actionBox.height <= 760, '手机首屏应有重答入口');
  await btn('查看重答建议').focus();
  await page.keyboard.press('Enter');
  assert.equal(await advice.innerText(), '下一步' + notes.next_step);
  assert.equal(await btn('收起重答建议').getAttribute('aria-expanded'), 'true');
  await page.keyboard.press('Space');
  assert.equal(await advice.isVisible(), false);
  // 在已定位引文的窄屏模式下，拆开按钮也要留在复盘操作区，不能飘到账号菜单下。
  await tab('逐题回看');
  const detach = btn('拆开第1问和第2问');
  assert.match(await detach.innerText(), /第1问.*第2问/);
  assert.match(await btn('拆开第1问和第3问').innerText(), /第1问.*第3问/);
  assert.ok(await detach.evaluate((button) => {
    const rect = button.getBoundingClientRect();
    const panel = button.closest('.review-coach').getBoundingClientRect();
    return rect.top >= panel.top && rect.bottom <= panel.bottom;
  }));
  await detach.click();
  await btn('取消').click();
  order = 'example_first';
  await page.reload();
  await deep.locator('.later q').waitFor();
  assert.equal(await deep.locator('.later q').innerText(), turns[1].answer);
  assert.ok((await deep.innerText()).includes(linked.effect));
  await checkLayout(1366, 'insight-desktop');
  await checkLayout(360, 'insight-mobile');
  await deep.locator('.later').click();
  assert.match(await page.locator('.lz-detail').innerText(), /队友担心/);
  await tab('本场结论');
  await btn('从这里开始重答').click();
  assert.match(await page.locator('.lz-quote').innerText(), /订单量不大/);
  assert.ok(await page.getByLabel('重答内容').evaluate((el) => el === document.activeElement));
  assert.equal(sent.length, 0);
  const beforeAmend = { ...notes };
  const previous = turns[1].answer;
  turns[1].answer = '更正，选型是小组决定的，我负责重放请求。';
  Object.assign(notes, {
    schema_version: 'episode_review-v11', priority: '后文补充了团队和本人的职责。', example: null,
    related_turns: [turns[1].turn_id], insight: { ...linked, kind: 'amend', support_quote: turns[1].answer },
  });
  await page.reload();
  await deep.getByText('后面的话改了前面的说法').waitFor();
  assert.equal(await deep.locator('.later q').innerText(), turns[1].answer);
  assert.equal(await deep.locator('.later strong').innerText(), turns[1].question);
  await checkLayout(390, 'amend-mobile');
  await deep.locator('.later').click();
  assert.match(await page.locator('.lz-detail').innerText(), /选型是小组决定/);
  Object.assign(notes, beforeAmend);
  turns[1].answer = previous;
  delete notes.insight;
  delete notes.schema_version;
  // 某些本场材料只读了一部分，当前版本也可能没有引文。
  for (const version of ['episode_review-v7', 'episode_review-v8', 'episode_review-v5']) {
    notes.prompt_version = version;
    await page.reload();
    await deep.getByText('先把这一问讲清楚').waitFor();
  }
  order = 'retry_first';
  await page.reload();
  await btn('查看重答建议').waitFor();
  assert.equal(sent.length, 0);
  await page.locator('.coverage summary').click();
  assert.match(await page.locator('.coverage').innerText(), /未读第4问/);
  await checkLayout(1366, 'report-desktop');
  await checkLayout(375, 'report-mobile');
  await tab('逐题回看');
  await btn('是同一次，整理成经历').waitFor();
  assert.equal(await page.locator('.retry-sample p').isVisible(), false);
  await page.locator('.source-line').nth(1).click();
  assert.match(await page.locator('.lz-detail').innerText(), /队友担心/);
  await btn('从这里再面').click();
  assert.deepEqual(await page.evaluate(() => window.rehearsal), {
    turn_id: 'turn-1', session_id: 'main', question: turns[1].question, stage_id: 'project', branch: true,
  });
  await btn('用这题加练3分钟').click();
  assert.equal(await page.evaluate(() => window.rehearsal.branch), undefined);
  const selectedCoach = page.getByRole('region', {name:'保留第2问'});
  await selectedCoach.getByRole('button', {name:'下次练这个'}).click();
  await selectedCoach.locator('select').selectOption('ownership');
  await selectedCoach.getByRole('button', {name:'保存练习目标'}).click();
  await selectedCoach.getByRole('status').waitFor();
  assert.deepEqual(sent.at(-1).source_refs, ['turn-1']);
  await selectedCoach.getByRole('button', {name:'保存为经历'}).click();
  await selectedCoach.getByLabel('经历标题').fill('复核团队意见');
  await selectedCoach.getByLabel('我的说明').fill('只记录我的排查步骤。');
  await selectedCoach.getByRole('button', {name:'确认保存经历'}).click();
  await selectedCoach.getByText('已保存为经历', {exact:true}).waitFor();
  assert.deepEqual(sent.at(-1).source_refs, ['turn-1']);
  await page.locator('.lz-questions button').first().click();
  await btn('下次练这个').click();
  await page.locator('.review-coach select').selectOption('tradeoff');
  await page.getByLabel('给自己的提醒', { exact: false }).fill('先交代决策背景');
  await checkLayout(360, 'report-goal');
  await btn('保存练习目标').click();
  await page.getByText('已保存。下次准备面试时', { exact: false }).waitFor();
  assert.deepEqual(sent.at(-1).source_refs, ['turn-0']);
  assert.equal(sent.at(-1).payload.lens, 'tradeoff');
  await btn('是同一次，整理成经历').click();
  await page.getByLabel('经历标题').fill('订单数据库选型');
  await page.getByLabel('我的说明').fill('我写了重放脚本，组长确定方案。');
  await btn('确认保存经历').click();
  await page.getByText('已保存为经历', {exact:true}).waitFor();
  await tab('本场结论');
  await btn('已讲清，完成目标').click();
  await page.getByText('这项目标已完成', { exact: false }).waitFor();
  assert.deepEqual(sent.at(-2).source_refs, ['turn-0', 'turn-1', 'turn-2']);
  assert.equal(sent.at(-2).payload.note, '我写了重放脚本，组长确定方案。');
  assert.deepEqual(sent.at(-1), { expected_version: 1, status: 'retired' });
  await page.getByLabel('选择场次').selectOption('child');
  await page.locator('.branch-prompts').waitFor();
  assert.match(await page.locator('.branch-prompts').innerText(), /如何验证写入延迟？[\s\S]*脚本中怎样模拟高峰？/);
  await checkLayout(390, 'report-branch');
  await tab('逐题回看');
  await btn('用这题加练3分钟').waitFor();
  assert.equal(await btn('从这里再面').count(), 0);
  assert.equal(await btn('下次练这个').count(), 0);
  order = 'example_first';
  await page.reload();
  await deep.locator('.practice-line').waitFor();
  await tab('逐题回看');
  await btn('拆开第1问和第2问').click();
  await btn('确认拆开').click();
  await page.getByText('已拆开这两段回答', { exact: false }).waitFor();
  assert.deepEqual(sent.at(-1).source_refs, ['turn-0', 'turn-1']);
  assert.equal(await deep.count(), 0);
  assert.equal(await btn('拆开第1问和第2问').count(), 0);
  assert.deepEqual(sent.map((x) => x.kind ?? x.status), ['goal', 'story', 'goal', 'story', 'retired', 'split']);
  offline = true;
  await page.goto(url.href + '?offline');
  await page.getByText('没有连接模型，这场不下结论').waitFor();
  assert.equal(await btn('重新生成').count(), 0);
  await tab('逐题回看');
  await btn('下次练这个').waitFor();
  assert.equal(await btn('从这里再面').count(), 1);
  assert.deepEqual(errors, []);
  console.log('PASS · report references, coverage, saved story and goal, branch, split, retry order, offline, 360–1366px');
} catch (error) {
  console.error(errors, (await page.locator('body').innerText()).slice(-650));
  throw error;
} finally {
  await browser.close();
}
