// 在独立的本机离线实例上执行。检查现场控制条：按钮不是回答，题面与题号不变，草稿保留，
// 刷新可恢复，重听记为控制事件，复盘不把这些操作当作回答。不向任何模型或语音服务发送请求。
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import path from 'node:path';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || 'msedge',
  args: ['--autoplay-policy=no-user-gesture-required'],
});
const errors = [];
let step = 'launch';
try {
  for (const [name, viewport, mobile] of [
    ['desktop', { width: 1440, height: 900 }, false],
    ['mobile', { width: 390, height: 844 }, true],
  ]) {
    const p = await browser.newPage({ viewport, isMobile: mobile, hasTouch: mobile });
    p.setDefaultTimeout(15000);
    p.on('pageerror', (e) => errors.push(name + ': ' + e.message));
    const button = (label) => p.getByRole('button', { name: label, exact: true }).first();
    const heading = p.locator('.lz-room h1');
    const person = p.locator('.lz-person');
    const reply = p.locator('.room-control-reply');
    const box = p.getByRole('textbox', { name: '你的回答' });
    const bar = p.getByLabel('现场操作');
    const packets = [];
    // 进行中的场次：开始面试的响应带 agenda；其后每次操作后的状态快照带 interview_session。
    let session;
    p.on('request', (r) => { if (r.url().endsWith('/control')) packets.push(r.postDataJSON()); });
    p.on('response', async (r) => {
      const data = await r.json().catch(() => null);
      if (data?.agenda && data.session_id) session = data;
      if (/\/api\/studio\/state\/[^/?]+$/.test(r.url()) && data?.interview_session) session = data.interview_session;
    });
    async function snap(stage) {
      assert.ok(
        await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
        `${name} ${stage} 不应横向溢出`,
      );
      if (process.env.EVIDENCE_DIR)
        await p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, `control-${name}-${stage}.png`) });
    }
    async function control(label) {
      const seen = p.waitForResponse((r) => r.url().endsWith('/control'));
      await button(label).click();
      const res = await seen;
      assert.equal(res.status(), 200, `${label}: ${(await res.text()).slice(0, 200)}`);
      // 请求期间次要按钮全部禁用；恢复可用即表示状态已重新载入。
      await p.locator('.room-controls .lz-secondary:enabled').first().waitFor();
      return res.json();
    }
    const ready = await (await p.request.get(new URL('/api/system/ready', url).href)).json();
    assert.equal(ready.llm_configured, false);
    assert.equal(ready.jiuwen_configured, false);

    step = name + ':enter';
    await p.goto(url);
    await button('用示例项目体验').click();
    // 第二个项目用于“我指的是另一个项目”；名称与分工都是合成的。
    await button('添加项目').click();
    await p.getByLabel('项目名称').nth(1).fill('报表助手');
    // 新增个人项目要撤掉示例证据。明确补上本人的分工，继续验证默认选择第一项。
    const firstDuty = p.locator('textarea[placeholder="仅写你负责的部分，面试官会围绕它提问"]').first();
    assert.equal(await firstDuty.inputValue(), '');
    await p.getByLabel('项目名称').first().fill('订单页面项目');
    await firstDuty.fill('我负责订单提交页面的状态确认。');
    await p.locator('textarea[placeholder="仅写你负责的部分，面试官会围绕它提问"]').nth(1)
      .fill('我负责报表调度，dispatch 之后校验结果文件是否已经生成。');
    await button('开始面试').click();
    await bar.waitFor();
    // 响应体在事件里异步解析，房间出现时可能还没写完。
    for (let i = 0; !session && i < 60; i++) await p.waitForTimeout(100);
    assert.ok(session?.agenda, '开始面试后应拿到本场安排');
    const settled = async (revision) => {
      for (let i = 0; (session?.revision ?? 0) < revision && i < 60; i++) await p.waitForTimeout(100);
      return session?.revision;
    };
    const stageId = session.agenda.plan.stages[session.agenda.index].id;
    const openingId = 'opening:' + stageId;
    const first = await heading.innerText();
    assert.match(await person.innerText(), /第1问/);
    assert.equal(await reply.count(), 0);
    await snap('entry');

    step = name + ':scope';
    const revision = session.revision;
    const draft = '这是一段还没写完的草稿';
    await box.fill(draft);
    await box.fill(draft);
    await button('更多…').click();
    const scoped = await control('指哪个项目？');
    assert.equal(scoped.decision.intent, 'clarify_scope');
    assert.equal(scoped.control, true);
    assert.equal(scoped.answer, '', '按钮没有候选人发言');
    assert.equal(scoped.control_label, '指哪个项目？');
    assert.equal(scoped.question_id, openingId);
    assert.equal(packets.at(-1).question_id, openingId, '请求带当前题号，晚到的旧按钮不会改新题');
    assert.match(scoped.followup_question, /「订单页面项目」/);
    assert.equal(await reply.innerText(), scoped.followup_question);
    assert.equal(await heading.innerText(), first, '澄清范围不换题');
    assert.match(await person.innerText(), /第1问/);
    assert.equal(await box.inputValue(), draft, '同一题的草稿原样保留');
    assert.equal(await settled(revision + 1), revision + 1);
    await snap('scope');

    step = name + ':reload';
    await p.reload();
    await bar.waitFor();
    await p.waitForFunction(() => document.querySelector('.room-control-reply'));
    assert.equal(await heading.innerText(), first);
    assert.equal(await reply.innerText(), scoped.followup_question, '刷新后仍能看到面试官的回应');
    assert.equal(await box.inputValue(), draft, '草稿随新的修订号恢复');
    assert.match(await person.innerText(), /第1问/);

    step = name + ':history';
    await button('面试安排与对话').click();
    const article = p.locator('.live-history article').filter({ hasText: '指哪个项目？' });
    assert.match(await article.innerText(), /现场操作/);
    assert.ok((await article.innerText()).includes(scoped.followup_question));
    assert.equal(await article.getByRole('button', { name: '更正这次回答' }).count(), 0, '按钮触发的轮次不能更正');
    await button('收起').click();

    step = name + ':goal';
    const goal = await control('这题想问什么？');
    assert.match(goal.followup_question, /这题想看/);
    assert.equal(await heading.innerText(), first);
    assert.equal(await box.inputValue(), draft);

    step = name + ':role';
    await button('更多…').click();
    assert.equal(await button('换个说法').count(), 0, '没有接模型时不提供换说法');
    await button('这不是我负责的').click();
    const role = await control('这部分由队友负责');
    assert.equal(role.decision.intent, 'correct_role');
    assert.equal(packets.at(-1).ownership, 'teammate');
    assert.match(role.followup_question, /队友负责/);

    step = name + ':project';
    await button('更多…').click();
    await button('我指的是另一个项目').click();
    const switched = await control('报表助手');
    assert.equal(switched.decision.intent, 'switch_project');
    assert.equal(packets.at(-1).project_index, 1);
    assert.match(switched.followup_question, /「报表助手」/);
    assert.match(await heading.innerText(), /报表助手/, '切换后题卡显示选中的项目');
    assert.match(await person.innerText(), /第1问/);
    assert.equal(await box.inputValue(), draft);
    await p.reload();
    await bar.waitFor();
    await p.waitForFunction(() => document.querySelector('.lz-room h1')?.textContent?.includes('报表助手'));
    assert.match(await person.innerText(), /第1问/);
    assert.equal(await box.inputValue(), draft);
    await snap('project');

    step = name + ':wait';
    await box.fill('');
    const waited = await control('让我想一下');
    assert.equal(waited.next_action, 'wait');
    assert.equal(waited.question_id, openingId);
    assert.match(await person.innerText(), /继续回答原题/);
    assert.equal(await reply.count(), 0, '等待只显示等待提示');
    assert.equal(await button('继续编辑刚才的话').count(), 0, '按钮触发的等待没有可编辑的发言');
    await snap('wait');

    step = name + ':answer';
    await box.fill('我负责超时后的工具重试和去重。');
    const sent = p.waitForResponse((r) => r.url().endsWith('/answer'));
    await button('发送').click();
    assert.equal((await sent).status(), 200);
    await p.locator('.lz-input textarea:enabled').waitFor();
    const second = await heading.innerText();
    assert.notEqual(second, first);
    assert.match(await person.innerText(), /第2问/, '四次按钮不占题号');
    assert.equal(await reply.count(), 0, '作答后回应由新问题替代');

    step = name + ':pivot';
    await box.fill('第二题的草稿');
    await button('更多…').click();
    const pivoted = await control('换个方向');
    assert.equal(pivoted.decision.intent, 'pivot');
    assert.equal(await heading.innerText(), pivoted.followup_question);
    assert.notEqual(await heading.innerText(), second);
    assert.notEqual(pivoted.question_id, openingId, '换题才换题号');
    assert.match(await person.innerText(), /第2问/, '换方向不占题号');
    assert.equal(await box.inputValue(), '', '旧题草稿不带到新题');
    await snap('pivot');

    step = name + ':report';
    await box.fill('报表结果我会核对任务状态。');
    const last = p.waitForResponse((r) => r.url().endsWith('/answer'));
    await button('发送').click();
    assert.equal((await last).status(), 200);
    await button('结束').click();
    await button('确认结束').click();
    await p.locator('.lz-report').waitFor();
    assert.equal(await p.locator('.lz-questions button').count(), 2, '六次控制和两次回答只生成两条有效问答');
    const download = p.waitForEvent('download');
    await button('导出笔记').click();
    const chunks = [];
    for await (const chunk of await (await download).createReadStream()) chunks.push(chunk);
    const exported = Buffer.concat(chunks).toString('utf8');
    const answersInExport = exported.split(/^### 第\d+问/gm).slice(1).map((part) => part.split(/^#{2,3} /m)[0]);
    assert.equal(answersInExport.length, 2, '本场导出只包含两条有效问答');
    assert.ok(answersInExport.some((part) => part.includes('我负责超时后的工具重试和去重。')));
    assert.ok(answersInExport.some((part) => part.includes('报表结果我会核对任务状态。')));
    assert.ok(answersInExport.every((part) => !/指哪个项目？|换个方向/.test(part)), '控制事件不作为有效问答，原始时间线可保留');
    const field = p.getByRole('searchbox', { name: '搜索问题和回答' });
    await field.fill('指哪个项目');
    assert.equal(await p.locator('.lz-questions button').count(), 0, '复盘问答里没有按钮操作');
    await field.fill('换个方向');
    assert.equal(await p.locator('.lz-questions button').count(), 0);
    await field.fill('工具重试');
    assert.equal(await p.locator('.lz-questions button').count(), 1);
    assert.equal(packets.length, 6, '六次按钮各一条控制事件');
    await snap('report');
    await p.close();
  }

  // 语音：重听走控制事件；控制请求失败时仍在本机重读原题。
  {
    const name = 'voice';
    const p = await browser.newPage({ viewport: { width: 390, height: 844 } });
    p.setDefaultTimeout(15000);
    p.on('pageerror', (e) => errors.push(name + ': ' + e.message));
    const button = (label) => p.getByRole('button', { name: label, exact: true }).first();
    const heading = p.locator('.lz-room h1');
    const prompts = [];
    let socket;
    // 首播完整后原题音频会缓存：重听应复用缓存再播一次，不重新请求合成。
    await p.addInitScript(() => {
      window.audioStarts = 0;
      const play = AudioBufferSourceNode.prototype.start;
      AudioBufferSourceNode.prototype.start = function (...args) {
        window.audioStarts++;
        return play.apply(this, args);
      };
      navigator.mediaDevices.getUserMedia = async () => new AudioContext().createMediaStreamDestination().stream;
    });
    const starts = () => p.evaluate(() => window.audioStarts);
    await p.route('**/api/studio/dossiers', async (route) => {
      const r = await route.fetch();
      const data = await r.json();
      assert.equal(data.ai, false);
      await route.fulfill({ response: r, json: { ...data, voice: true } });
    });
    await p.route('**/say', async (route) => {
      const said = route.request().postDataJSON();
      if (!/^嗯/.test(said.text)) prompts.push(said); // 停顿时的应声提前合成好，不算播报题目
      const pcm = Int16Array.from({ length: 4800 }, (_, i) => Math.round(1500 * Math.sin(i / 12)));
      await route.fulfill({ body: Buffer.from(pcm.buffer), contentType: 'application/octet-stream' });
    });
    await p.routeWebSocket('**/listen', (ws) => {
      socket = ws;
      ws.onMessage((msg) => {
        if (typeof msg === 'string' && msg.includes('consent')) ws.send(JSON.stringify({ type: 'ready' }));
      });
    });
    const controls = [];
    p.on('response', async (r) => {
      if (r.url().endsWith('/control')) controls.push({ status: r.status(), body: await r.json().catch(() => null) });
    });
    const answers = [];
    p.on('request', (r) => { if (r.url().endsWith('/answer')) answers.push(r.postDataJSON()); });
    // 可再次点击的重听按钮：请求结束且播报结束后才恢复可用。
    const relistenReady = () => p.locator('.lz-room footer button:enabled', { hasText: '重听' }).waitFor();
    await p.goto(url);
    await button('用示例项目体验').click();
    await button('语音').click();
    await p.getByText(/同意将麦克风/).click();
    await button('开始面试').click();
    await relistenReady();
    const first = await heading.innerText();
    assert.equal(prompts.length, 1);
    assert.deepEqual(
      prompts.map((x) => x.text),
      [first.replaceAll('_', ' ')],
    );
    const played = await starts();
    step = 'voice:relisten';
    const replay = p.waitForResponse((r) => r.url().endsWith('/control'));
    await button('重听').click();
    assert.equal((await replay).status(), 200);
    await relistenReady();
    assert.deepEqual(controls.map((c) => [c.status, c.body?.decision?.intent]), [[200, 'repeat']]);
    assert.equal(controls[0].body.followup_question.replaceAll('`', ''), first);
    assert.equal(await heading.innerText(), first);
    assert.equal(await starts(), played + 1, '重听把原题再播一次');
    assert.equal(prompts.length, 1, '只读原题：没有别的播报，也不重新合成');
    step = 'voice:fallback';
    await p.route('**/control', (route) => route.fulfill({ status: 503, json: { detail: '服务暂不可用' } }));
    await button('重听').click();
    await p.getByText(/这次重听没有记入本场记录/).first().waitFor();
    await relistenReady();
    assert.equal(await heading.innerText(), first);
    assert.equal(await starts(), played + 2, '控制请求失败时仍在本机重读原题');
    assert.equal(prompts.length, 1);
    assert.equal(await p.getByText(/核对进度/).count(), 0, '服务故障不是状态冲突，不误导去核对进度');
    await p.unroute('**/control');
    await button('关闭').click();
    step = 'voice:answer';
    const sent = p.waitForResponse((r) => r.url().endsWith('/answer'));
    socket.send(JSON.stringify({ type: 'final', id: 'one', text: '我负责测试和重试。' }));
    await button('说完了').click();
    assert.equal((await sent).status(), 200);
    assert.ok(answers[0].voice_playbacks?.length, '重听后的播放进度随下一次作答提交');
    if (process.env.EVIDENCE_DIR)
      await p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, 'control-voice-answer.png') });
    await p.close();
  }
  {
    // 有的题（例如故意说错的那句）调不了难易，后端原题照旧，把要求记到下一问。页面照后端的话说，不把同一道题再念一遍。
    // 离线时排到哪一题不固定，这里把回来的题面改回原题，造出这种情形。
    step = 'pace:fixed';
    const later = '记下了，下一问起难一点。这一问先照原样答。';
    const p = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    p.setDefaultTimeout(15000);
    p.on('pageerror', (e) => errors.push('pace: ' + e.message));
    const button = (label) => p.getByRole('button', { name: label, exact: true }).first();
    const heading = p.locator('.lz-room h1');
    const idle = () => p.locator('.room-controls .lz-secondary:enabled').first().waitFor();
    const keep = (value) => {
      if (Array.isArray(value)) return value.forEach(keep);
      if (!value || typeof value !== 'object') return;
      if (value.control === true && value.decision)
        Object.assign(value, { followup_question: value.question, next_action: 'control', next_question_id: null, decision: { ...value.decision, intent: 'harder', reply: later } });
      Object.values(value).forEach(keep);
    };
    await p.goto(url);
    await button('用示例项目体验').click();
    await button('开始面试').click();
    await heading.waitFor();
    for (let i = 0; i < 2; i++) {
      const title = await heading.innerText();
      await p.locator('.room-controls').getByRole('button', { name: /更多/ }).click();
      await button('换到下一环节').click();
      await button('确认切换').click();
      await p.waitForFunction((old) => document.querySelector('.lz-room h1')?.innerText !== old, title);
      await idle();
    }
    const asked = (await heading.innerText()).split('\n').at(-1).trim();
    await p.route('**/api/studio/**', async (route) => {
      const res = await route.fetch(), data = await res.json().catch(() => null);
      if (!data) return route.fulfill({ response: res });
      keep(data);
      return route.fulfill({ response: res, json: data });
    });
    const paced = p.waitForResponse((r) => r.url().endsWith('/control'));
    await button('难一点').click();
    assert.equal((await paced).status(), 200);
    await p.getByText(later).waitFor();
    assert.equal((await p.locator('.lz-center').innerText()).split(asked).length, 2, '同一道题只出现一次');
    await p.unrouteAll({ behavior: 'ignoreErrors' });
    await p.close();
  }
  assert.deepEqual(errors, []);
  console.log('PASS · 现场控制条在桌面与窄屏可用：按钮不作答、不换题、不占题号，草稿与刷新恢复正常，重听记为控制事件，复盘只回看真实回答');
} catch (error) {
  console.error('FAIL step=' + step, error);
  process.exitCode = 1;
} finally {
  await browser.close();
}
