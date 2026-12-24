// 在独立的本机离线实例上执行。面试流程走真的，新字段和新接口用固定样例（guide-samples.mjs）顶上。
// 检查提示、答疑、节奏、本子、案卷、补材料、十秒反馈和“下一场会这样面你”，不向任何模型发请求。
import assert from 'node:assert/strict';
import path from 'node:path';
import { chromium } from 'playwright';
import { APPROACHES, CASEFILE, LEARNING, PROGRESS, REPORT_CHECKS, stage } from './guide-samples.mjs';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19345/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const dir = process.env.EVIDENCE_DIR;
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const errors = [];
const SIZES = [['light', 1440, 900, 'light'], ['dark', 1440, 900, 'dark'], ['1024', 1024, 768, 'light'], ['390', 390, 844, 'light']];
const only = process.env.ONLY?.split(',');
const reply = (route, body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
let step = '';
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: 'light' });
  const p = await context.newPage();
  p.setDefaultTimeout(+process.env.WAIT || 20000);
  p.on('pageerror', (e) => errors.push(step + ': ' + e.message));
  let scene = '', learning = 'done', cards = CASEFILE(), rows = [], jobs = [], posted = [], sid = '', mid = '';
  await p.route('**/api/studio/state/*', async (route) => {
    const res = await route.fetch(), body = await res.json();
    return reply(route, res.ok() ? stage(body, scene) : body, res.status());
  });
  // 当场核对：开场的开关、旁边那一小行、复盘里的一节。
  let asked = 0;
  await p.route('**/api/studio/interview-plan/**', async (route) => {
    const res = await route.fetch(), body = await res.json();
    if (body.probes) body.probes.check = { available: true, reason: '', most: 2 };
    return reply(route, body, res.status());
  });
  await p.route('**/api/interview-checks/**', (route) => { asked++; return reply(route, PROGRESS); });
  await p.route(/\/api\/studio\/report\/[0-9a-f]+$/, async (route) => {
    const res = await route.fetch(), body = await res.json();
    if (res.ok()) body.probes = { ...body.probes, [sid]: { revisits: [], checks: REPORT_CHECKS(body.turns?.[0]?.turn_id || body.interview_review?.turns?.[0]?.turn_id || '') } };
    return reply(route, body, res.status());
  });
  const fresh = () => { rows = APPROACHES.map((a) => ({ ...a, session_id: sid })); };
  await p.route('**/api/approaches**', (route) => {
    const at = new URL(route.request().url()).pathname, body = route.request().postDataJSON?.();
    if (at.endsWith('/feedback')) { posted.push(body); return reply(route, { ok: true }); }
    if (at.includes('/sessions/')) return reply(route, LEARNING[learning]);
    if (route.request().method() === 'POST') {
      const row = rows.find((a) => at.endsWith('/' + a.id));
      if (body.action === 'forget') rows = rows.filter((a) => a !== row); else row.state = body.action;
      return reply(route, row);
    }
    return reply(route, { items: rows });
  });
  await p.route('**/api/casefile/**', (route) => {
    const at = new URL(route.request().url()).pathname, body = route.request().postDataJSON?.();
    if (at.endsWith('/choice')) {
      const item = cards.groups.flatMap((g) => g.items).find((i) => i.id === body.item_id);
      item.state = { mute: 'muted', use: 'on', correct: 'on', forget: 'withdrawn' }[body.action];
      if (body.text) item.text = body.text;
      if (body.item_id === 'past') for (const row of cards.groups.find((g) => g.kind === 'past').items.slice(1)) { row.state = item.state; if (row.actions) row.actions = item.state === 'on' ? ['mute', 'correct', 'forget'] : ['use', 'correct', 'forget']; }
      return reply(route, item);
    }
    if (at.endsWith('/notes')) {
      const item = { id: 'n1', title: '你告诉面试官的', text: body.text, source: '你自己写的', state: 'on', at: new Date().toISOString(), editable: true };
      cards.groups.at(-1).items.push(item);
      return reply(route, item);
    }
    return reply(route, cards);
  });
  await p.route('**/api/studio/repositories/**', (route) => {
    const at = new URL(route.request().url()).pathname, body = route.request().postDataJSON?.();
    if (at.endsWith('/prepare')) { jobs = [{ id: 'j1', status: 'running', url: body.urls[0], message: '核对提交、目录和相关文件' }]; return reply(route, jobs); }
    if (at.includes('/snapshot/')) return reply(route, { scan_id: 'a'.repeat(32), audits: [{ evidence: [{ path: 'app/retry.py', line_start: 12, excerpt: 'def send(order, tries=3):\n    for n in range(tries):\n        ...' }] }] });
    if (at.endsWith('/cancel')) jobs = [];
    return reply(route, jobs);
  });

  const button = (name) => p.getByRole('button', { name, exact: true }).first();
  async function shoot(name, check) {
    if (only && !only.some((n) => name.startsWith(n))) return;
    for (const [tag, width, height, theme] of SIZES) {
      await p.setViewportSize({ width, height });
      await p.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await p.waitForTimeout(250);
      const wide = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      assert.ok(wide <= 1, name + ' ' + tag + ' 横向溢出了' + wide);
      await check?.(tag);
      if (dir) await p.screenshot({ path: path.join(dir, name + '-' + tag + '.png'), fullPage: !name.startsWith('room'), timeout: 60000 });
    }
    await p.setViewportSize({ width: 1440, height: 900 });
    await p.emulateMedia({ colorScheme: 'light' });
  }
  async function room(next) {
    scene = next;
    // 从空白页进，不碰“先离开面试间？”那层保护。
    await p.goto('about:blank');
    await p.goto(url + '#/room/' + mid);
    await p.locator('.lz-room h1').waitFor();
  }

  step = 'home';
  await p.goto(url);
  await button('用示例项目体验').waitFor();
  await shoot('home');
  await button('用示例项目体验').click();
  step = 'profile';
  await p.getByRole('heading', { name: '确认面试档案' }).waitFor();
  await p.locator('.how-goes').waitFor();
  await p.locator('.start-interview:enabled').waitFor();
  const checkSwitch = p.getByRole('switch', { name: /在后台真跑一遍/ });
  assert.ok(await checkSwitch.isChecked(), '默认打开');
  await checkSwitch.scrollIntoViewIfNeeded();
  await shoot('profile-check');
  const started = p.waitForResponse((r) => r.url().includes('/interview-session/') && r.request().method() === 'POST');
  await p.locator('.start-interview').click();
  const begun = await (await started).json();
  sid = begun.session_id;
  assert.equal((await started).request().postDataJSON().plan.check, true, '本人留着才带进去');
  await p.locator('.lz-room h1').waitFor();
  mid = p.url().split('/room/')[1].split('/')[0];
  fresh();

  step = 'room';
  assert.equal(await p.locator('.room-where').innerText().then((t) => /第1段/.test(t) && /还剩\d+段/.test(t)), true, '进度一眼看得到');
  await room('opening');
  await p.getByText('这场按你的习惯来').waitFor();
  await shoot('room-opening');
  await room('question');
  await p.getByText('上次聊到').waitFor();
  assert.doesNotMatch(await p.locator('.lz-source').innerText(), /@@/);
  await p.locator('.lz-source .where').filter({ hasText: /^第\d+行附近$/ }).waitFor();
  await shoot('room-question');
  await room('hint');
  assert.match(await p.locator('.lz-person').innerText(), /提示\s*· 先缩小一步/);
  assert.match(await p.locator('.room-origin').first().innerText(), /原题：同一个下单请求/);
  await button('再提示一点').waitFor();
  await shoot('room-hint');
  await room('worked');
  assert.match(await p.locator('.lz-room h1 small').innerText(), /取件码/, '讲解用小字，要答的那句最醒目');
  assert.equal(await p.locator('.room-aside').count(), 0);
  assert.ok(await button('这题讲过了').isDisabled());
  await shoot('room-worked');
  await room('explain');
  assert.match(await p.locator('.room-aside').innerText(), /面试官解释\s*· 关于公司[\s\S]*依据你的材料/);
  assert.match(await p.locator('.lz-room h1').innerText(), /同一个下单请求/, '解释时原题不动');
  assert.doesNotMatch(await p.locator('.room-aside').innerText(), /回到刚才那题/, '原题就在上面，不念第二遍');
  await shoot('room-explain');
  await room('deep');
  assert.equal(await p.locator('.room-shift').innerText(), '这一块你讲得稳，接下来聊深一点。');
  await shoot('room-deep');
  await button('面试官的本子').click();
  await p.locator('.room-book').getByText('记下的原话').waitFor();
  assert.match(await p.locator('.room-book').innerText(), /提示后答出/);
  await shoot('room-book', async (tag) => {
    if (tag !== 'light') return;
    const [a, b] = await Promise.all([p.locator('.lz-input').boundingBox(), p.locator('.room-book').boundingBox()]);
    assert.ok(a.x + a.width <= b.x, '宽屏上本子不挡回答');
  });
  await p.locator('.room-book').getByRole('button', { name: '面试官知道什么' }).click();
  await p.locator('.room-book').getByText('实习：订单中台').waitFor();
  await p.getByRole('switch', { name: '让面试官用这条：实习：订单中台' }).click();
  await p.locator('.room-book [aria-checked=false]').first().waitFor();
  await shoot('room-case');
  await p.keyboard.press('Escape');
  assert.equal(await p.locator('.room-book').count(), 0, 'Esc收起本子');
  const before = asked;
  await room('question');
  await p.getByText('正在核对：“金额是0也会去请求下单接口”').waitFor();
  assert.ok(asked > before);
  await shoot('room-verify');
  await room('told');
  await p.locator('.check-card').getByText('和你说的不一样').waitFor();
  assert.equal(await p.locator('.check-card a').getAttribute('target'), '_blank', '看记录不离开面试');
  assert.equal(await p.locator('.room-verify').count(), 0, '说出来就不再写正在核对');
  await shoot('room-told');
  await room('holds');
  await p.locator('.check-card').getByText('和你说的一致').waitFor();
  assert.match(await p.locator('.lz-room h1 small').innerText(), /确实是这样。$/);
  await shoot('room-holds');
  await room('paused');
  await p.getByText('面试已暂停').waitFor();
  await shoot('room-paused');

  step = 'control';
  scene = 'question';
  await room('question');
  let sent;
  await p.route('**/control', (route) => { sent = route.request().postDataJSON(); return reply(route, { turn_id: 's2', followup_question: '先不管并发。', decision: { help: { level: 1 } } }); });
  for (const [name, action] of [['给点提示', 'hint'], ['简单一点', 'easier'], ['难一点', 'harder']]) {
    const box = p.locator('.room-controls').getByRole('button', { name, exact: true });
    if (!(await box.count())) continue;
    await p.locator('.room-controls .lz-secondary:enabled').first().waitFor();
    await box.click();
    await p.waitForTimeout(150);
    assert.equal(sent.action, action);
  }
  await p.unroute('**/control');

  step = 'case';
  scene = '';
  cards = CASEFILE();
  // 面试进行中直接改网址会先问要不要离开，这里从空白页重新打开。
  await p.goto('about:blank');
  await p.goto(url + '#/case/' + mid);
  await p.getByRole('heading', { name: '面试官知道什么' }).waitFor();
  await p.locator('.case-list li').first().waitFor();
  await p.getByText('这份是示例档案').waitFor();
  await shoot('case-example');
  await p.getByRole('button', { name: '更正：实习：订单中台' }).click();
  await p.getByRole('textbox', { name: '更正：实习：订单中台' }).fill('只负责请求去重。');
  await button('改成这样').click();
  await p.getByText('只负责请求去重。').waitFor();
  await p.getByRole('button', { name: '撤回：技能' }).click();
  await button('确定撤回').click();
  await p.locator('li.withdrawn', { hasText: '技能' }).waitFor();
  assert.match(await p.locator('.case-list').innerText(), /以前的面试聊了\d+段[\s\S]*下一场开始用/);
  assert.equal(await p.getByText('超时以后怎么决定要不要重试？').count(), 0, '总开关关着，往期不摊开');
  await p.getByRole('switch', { name: '把以前的面试带给面试官' }).click();
  await p.locator('.case-part summary', { hasText: '12月22日' }).click();
  await p.getByText('超时以后怎么决定要不要重试？').first().waitFor();
  await shoot('case-past');
  await p.locator('.case-kinds').getByRole('button', { name: /^画像/ }).click();
  assert.equal(await p.locator('.case-list section').count(), 1);

  step = 'finish';
  await p.goto(url + '#/room/' + mid);
  await p.locator('.lz-room h1').waitFor();
  const box = p.getByRole('textbox', { name: '你的回答' });
  await box.fill('我负责订单接口的重复请求处理，用请求号查一遍，处理过就返回旧结果。');
  await button('发送').click();
  await p.waitForResponse((r) => r.url().endsWith('/answer'));
  await p.locator('.room-controls .lz-secondary:enabled').first().waitFor();
  // 面试官已经道别，结束就直接进复盘，不再问一遍。
  await room('goodbye');
  await p.getByText('今天就聊到这里').waitFor();
  await p.locator('footer').getByRole('button', { name: '结束' }).click();
  await p.getByRole('tab', { name: '本场结论' }).waitFor();
  scene = '';
  // 没接模型时先落在逐题回看，有模型时直接看结论。
  await p.getByRole('tab', { name: '本场结论' }).click();
  await p.locator('.next-time, .pulse').first().waitFor();
  const section = p.getByRole('region', { name: '当场核对' });
  assert.equal(await section.locator('article').count(), 3);
  assert.match(await section.innerText(), /原因你说对了[\s\S]*和你说的一致[\s\S]*面试里没来得及说/);
  const whole = section.getByRole('button', { name: '看全结果' });
  assert.equal(await whole.count(), 1, '只有特别长的结果才收起');
  assert.ok((await section.locator('.long-text .short').boundingBox()).height < 60);
  step = 'report';
  await p.getByText('记下了你说的“我更习惯先画图再讲”').waitFor();
  await shoot('report-next');
  await p.getByRole('switch').first().click();
  await p.locator('.habit.off').first().waitFor();
  await p.locator('.pulse').getByRole('button', { name: '有点赶' }).click();
  await p.locator('.pulse').getByRole('button', { name: '多给点' }).click();
  await button('告诉面试官').click();
  await p.getByText('感受记下了').waitFor();
  assert.deepEqual(posted, [{ pace: 'fast', help: 'more' }]);
  for (const state of ['running', 'failed']) {
    learning = state;
    await p.reload();
    await p.locator('.next-time').waitFor();
    await shoot('report-' + state);
  }
  learning = 'done';

  step = 'intake';
  await p.goto(url + '#/prepare');
  await p.reload();
  await p.goto(url);
  await p.evaluate(() => { location.hash = '#/history'; });
  await button('准备新面试').click();
  await button('粘贴经历或填写意向岗位').click();
  await p.getByLabel('目标岗位').fill('后端开发工程师');
  await p.getByLabel('项目经历').fill('订单助手：我负责请求去重和重试。');
  await button('准备面试').click();
  await p.getByRole('heading', { name: '确认面试档案' }).waitFor();
  await p.locator('.profile-actions').getByRole('button', { name: '保存档案' }).click();
  await p.locator('.profile-actions').getByRole('button', { name: '面试官知道什么' }).click();
  await p.getByRole('heading', { name: '面试官知道什么' }).waitFor();
  await p.locator('.case-list li').first().waitFor();
  await shoot('case-page');
  const input = p.getByLabel('贴一个项目链接、招聘网页，或者一段话');
  await input.fill('github.com/someone/order-helper');
  await button('读这个项目').click();
  await p.locator('.intake-steps .now').waitFor();
  await shoot('case-reading');
  jobs = [{ ...jobs[0], status: 'failed', message: '仓库不存在，或者没有公开。' }];
  await p.getByText('没读成。仓库不存在').waitFor();
  await shoot('case-failed');
  await button('再读一次').click();
  await p.locator('.intake-steps .now').waitFor();
  jobs = [{ ...jobs[0], status: 'success', scan_id: 'a'.repeat(32), message: '等你确认项目和版本', read_scope: { scope: '', scanned_files: 18, candidate_files: 40, unread_files: [{ path: 'data/big.bin', reason: '不是文本' }] } }];
  await p.getByText('读好了，看了18个文件').waitFor();
  await shoot('case-read');
  await button('先不用').click();
  await input.fill('我说话慢，别急着打断我');
  await button('交给面试官').click();
  await p.getByText('记下了，面试官看得到了。').waitFor();

  // 仓库读好了还没确认：卡片上一步确认，开始按钮上方也提一句。归属没说清的几条一次认领。
  step = 'prep';
  const link = 'https://github.com/someone/retry-kit';
  jobs = [{ id: 'j2', status: 'success', scan_id: 'a'.repeat(32), url: link, message: '等你确认项目和版本', commit: '0123456789abcdef', read_scope: { scope: '读了18个文件', scanned_files: 18, candidate_files: 40 } }];
  await p.route('**/api/studio/dossiers', async (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const res = await route.fetch(), body = await res.json();
    for (const { profile } of body.items || []) {
      if (profile.example) continue;
      profile.links = [link];
      Object.assign(profile.projects[0], { name: '通用重试组件retry', quote: '通用重试组件，开源在github.com/someone/retry-kit，支持退避和超时。', unstated: '退避时间按次数翻倍；超时单独算一次失败；写了二十多条用例' });
    }
    return reply(route, body, res.status());
  });
  await p.reload();
  await p.getByRole('heading', { name: '面试官知道什么' }).waitFor();
  await p.getByRole('button', { name: '回到面试准备' }).click();
  await p.getByText('代码读好了，还没确认，这场不会问到。').waitFor();
  assert.match(await p.locator('.source-queue').innerText(), /对应：\s*通用重试组件retry，简历里写了同一个链接/);
  await shoot('prep-repo');
  await button('这几条都是我做的').click();
  await p.getByText('这3条算作你做的').waitFor();
  await p.locator('.claimed li', { hasText: '超时单独算' }).getByRole('button', { name: '别人做的' }).click();
  await p.getByText('这2条算作你做的').waitFor();
  await shoot('prep-claimed');
  await p.locator('.unread-code').getByRole('button', { name: '用来提问' }).click();
  await p.locator('.source-queue').getByText('会用来提问').waitFor();
  assert.equal(await p.locator('.unread-code').count(), 0);
  await shoot('prep-used');
  assert.deepEqual(errors, []);
  console.log('ok');
} catch (e) {
  console.error('停在' + step, e);
  const page = browser.contexts()[0]?.pages()[0];
  if (dir && page) await page.screenshot({ path: path.join(dir, 'zz-failed.png') }).catch(() => undefined);
  process.exitCode = 1;
} finally {
  console.log(JSON.stringify(errors));
  await browser.close();
}
