// 用独立的离线SQLite实例，设置PRODUCT_URL或WORKBENCH_TEST_PORT后运行npm run test:workbench。
// 虚拟音频与剪贴板，真实产品路由、挑战、执行、回场和持久化。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
const browser = await chromium.launch({
  channel: process.env.WORKBENCH_BROWSER || 'msedge',
  headless: true,
  args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'],
});
const baseURL = process.env.PRODUCT_URL || 'http://127.0.0.1:' + Number(process.env.WORKBENCH_TEST_PORT || 5175);
const ctx = await browser.newContext({
  baseURL,
  viewport: { width: 1440, height: 900 },
});
const page = await ctx.newPage();
page.setDefaultTimeout(9000);
const errors = [];
page.on('pageerror', (e) => {
  errors.push(e.message);
  console.error(e.message);
});
const q = (s) => page.locator(s),
  btn = (name) => page.getByRole('button', { name, exact: true }),
  click = (name) => btn(name).click();
const wait = (s) => q(s).waitFor();
const editor = q('#codeEditor'),
  input = q('.case-json').first(),
  expected = q('.case-json').last();
const response = (path) =>
  page.waitForResponse((r) => r.url().endsWith('/api/workbench/' + path), { timeout: 24000 });

let mid, headers;
async function login() {
  await page.addInitScript(() => {
    const original = Element.prototype.animate;
    let clipboard = '';
    Object.defineProperty(navigator, 'clipboard', {
      value: {
        writeText: async (v) => {
          clipboard = v;
        },
        readText: async () => clipboard,
      },
    });
    window.motion = [];
    Element.prototype.animate = function (frames, options) {
      window.motion.push([this.className, options.duration]);
      return original.call(this, frames, options);
    };
  });
  const html = await (await page.goto('/')).text();
  const icon = await q('link[rel="icon"]').getAttribute('href');
  assert(icon && html.includes(`<img src="${icon}"`));
  for (const path of [icon, '/mark.svg', '/ranges.svg']) {
    const image = await ctx.request.get(path);
    assert.equal(image.status(), 200);
    assert.match(image.headers()['content-type'], /^image\/svg\+xml/);
  }
  for (const reload of [false, true]) {
    if (reload) await page.reload();
    const logo = q('img.logo').first();
    assert.equal(await logo.getAttribute('src'), icon);
    assert(await logo.evaluate(async img => { await img.decode(); return img.naturalWidth > 0; }));
  }
  const auth = page.waitForResponse((r) => r.url().endsWith('/api/auth/demo'));
  const mission = page.waitForResponse(
    (r) => r.url().endsWith('/api/proofpilot/missions') && r.request().method() === 'POST',
  );
  await click('实战练习');
  headers = { Authorization: 'Bearer ' + (await (await auth).json()).access_token };
  mid = (await (await mission).json()).id;
  await page.getByText('实战工作台', { exact: true }).first().waitFor();
}
async function post(url, data) {
  const r = await ctx.request.post(url, { headers, data });
  if (!r.ok()) throw Error(url + ' ' + r.status());
  return r.json();
}
async function practice() {
  await wait('#wb-task');
  assert.equal(await q('#wb-task option').count(), 7);
  await click('开始练习');
  await editor.waitFor();

  const starter = await editor.inputValue();
  const fn = starter.split('\n')[0] + '\n    ';
  await editor.fill(fn.trimEnd());
  await editor.press('Enter');
  assert.equal(await editor.inputValue(), fn);
  await editor.press('Tab');
  assert.equal(await editor.inputValue(), fn + '    ');
  await editor.press('Shift+Tab');
  assert.equal(await editor.inputValue(), fn);
  await editor.press('Control+a');
  await editor.press('Tab');
  assert.equal(await editor.inputValue(), '    ' + fn + '    ');
  await editor.fill(starter);
  await editor.press('Control+s');
  await wait('.wb-toast.visible');
  await editor.fill('changed');
  await click('恢复上次保存代码');
  assert.equal(await editor.inputValue(), starter);
  await q('.sample-heading-row button').nth(1).click();
  assert.equal(await input.inputValue(), await q('.sample-pre').nth(2).textContent());
  await q('.sample-part button').first().click();
  await wait('.is-copied');
  const selection = await editor.evaluate((e) => [e.selectionStart, e.selectionEnd]);
  await click('夜间模式');
  await wait('.wb-root.dark');
  await page.waitForTimeout(480);

  assert.equal(await q('.wb-root').evaluate((e) => getComputedStyle(e).backgroundColor), 'rgb(22, 28, 39)');
  assert.deepEqual(await editor.evaluate((e) => [e.selectionStart, e.selectionEnd]), selection);
  assert(
    await q('.wb-toast').evaluate(
      (e) => e.getBoundingClientRect().top >= document.querySelector('#rightToolbar').getBoundingClientRect().bottom,
    ),
  );
  console.log('keys, save, sample, theme OK');
  await click('← 返回');
  await click('继续练习');
  await editor.waitFor();
  assert.equal(await editor.inputValue(), starter);
  let calls = 0;
  page.on('request', (r) => {
    if (r.url().endsWith('/workbench/run')) calls++;
  });
  await input.fill('bad');
  await editor.press('Control+Enter');
  await wait('.verdict-code');
  assert.match(await q('#runnerBody').innerText(), /输入样例 JSON 格式有误/);
  assert.equal(calls, 0);
  await q('.sample-heading-row button').first().click();
  async function run(code, exp, label) {
    await click('测试用例');
    await input.fill('[[],{}]');
    await expected.fill(exp);
    await editor.fill(code);
    const r = response('run');
    await editor.press('Control+Enter');
    const res = await r;
    const data = await res.json();
    const sample = res.request().postDataJSON().custom_cases[0];
    assert.equal('expected' in sample, !!exp);
    if (exp === 'null') assert.equal(sample.expected, null);
    await wait('.verdict-code');
    console.log(data.verdict, await q('#runnerBody').innerText());
    assert.equal(await q('.verdict-code').innerText(), label);
    if (!exp) {
      assert.equal(data.verdict, 'OK');
      assert.equal(data.custom_results[0].has_expected, false);
      assert.equal(await q('.verdict-count').count(), 0);
    }
  }
  await run(starter, '[[],[]]', '通过');
  await click('测试用例');
  await input.fill('[]');
  const invalidRun = response('run');
  await editor.press('Control+Enter');
  assert.equal((await invalidRun).status(), 400);
  await page.getByText('第 1 条样例需要 2 个参数，当前提供 0 个。').waitFor();
  await click('查看上次结果');
  assert.equal(await q('.verdict-code').innerText(), '通过');
  await editor.press('Control+Enter');
  await click('填入公开样例');
  assert.equal(JSON.parse(await input.inputValue()).length, 2);
  await click('恢复输入');
  assert.equal(await input.inputValue(), '[]');
  assert.equal(await editor.inputValue(), starter);
  await run(starter, 'null', '解答错误');
  await run(starter, '', '已运行，未判分');
  await run('import os\n' + starter, '1', '语法错误');
  await run(fn + 'return 1 / 0', '1', '执行出错');
  await run(fn + 'return "x" * 33000', '1', '输出超限');
  await run(fn + 'while True:\n        pass', '1', '超出时间限制');
  await click('Vibe Coding');
  await click('Vibe');
  assert(
    await q('#rightTop').evaluate((el) => el.getAnimations().some((a) => a.effect.getTiming().duration === 180)),
  );
  const grip = q('.vibe-resize');
  const box = await grip.boundingBox();
  const height = async () => (await q('.vibe-textarea').boundingBox()).height;
  const initial = await height();
  await page.mouse.move(box.x + 20, box.y + 0.5);
  await page.mouse.down();
  await page.mouse.move(box.x + 20, box.y - 70, { steps: 5 });
  await page.mouse.up();
  assert((await height()) > initial + 55);
  const expanded = await height();
  await grip.press('ArrowDown');
  assert.equal(await height(), expanded - 16);
  assert((await q('.vibe-stream').boundingBox()).height > 0);
  async function ask(text) {
    const r = response('vibe/propose');
    await q('.vibe-textarea').fill(text);
    await q('.vibe-textarea').press('Control+Enter');
    const res = await r;
    const data = await res.json();
    console.log('proposal', data.status, data.provider_status, res.request().postDataJSON().history.length);
    assert(res.request().postDataJSON().last_run_result);
    await q('.thinking').waitFor({ state: 'hidden' });
    return [data, res.request().postDataJSON()];
  }
  await ask('修复代码');
  await wait('.failure');
  const beforeLoss = await page.getByLabel('代码编辑器').inputValue();
  await page.route('**/api/workbench/vibe/propose', (route) =>
    route.fulfill({ json: { status: 'interrupted_unknown', provider_status: 'llm_live' } }), { times: 1 });
  const [, interrupted] = await ask('先核对再生成');
  await page.getByText(/模型服务中断，本次用量待确认/).waitFor();
  assert.equal(await q('.vibe-textarea').inputValue(), interrupted.instruction);
  assert.equal(await page.getByLabel('代码编辑器').inputValue(), beforeLoss);
  await page.getByLabel('离线演示').check();
  const [, retryAfterLoss] = await ask('请按要求实现');
  assert.notEqual(retryAfterLoss.request_id, interrupted.request_id);
  await wait('.vibe-code-box');
  const [prop, payload] = await ask('检查重试');
  assert.equal(payload.history.length, 1);
  assert.equal(await height(), expanded - 16);
  const raised = await grip.boundingBox();
  await page.mouse.move(raised.x + 20, raised.y + 0.5);
  await page.mouse.down();
  await page.mouse.move(raised.x + 20, raised.y + 150, { steps: 5 });
  await page.mouse.up();
  assert.equal(await height(), 60);
  assert.equal(await q('.vibe-code-box').count(), 2);

  const copy = q('.vibe-box .field-label button').last();
  await copy.click();
  await copy.click();
  const text = (await page.evaluate(() => navigator.clipboard.readText())).replaceAll('\r\n', '\n');
  assert.equal(text, prop.source);
  assert.equal(await q('.vibe-code-box').last().textContent(), text);
  assert.equal(await editor.inputValue(), payload.source);
  await q('.vibe-box summary').last().click();
  assert.match(await q('.proposal-diff').last().innerText(), /@@/);
  await click('写码');
  await editor.fill(payload.source + '\n# new edit');
  await click('Vibe');
  assert(await btn('应用到编辑器').last().isDisabled());
  await click('写码');
  await editor.fill(payload.source);
  await click('Vibe');
  await btn('应用到编辑器').last().click();
  await editor.waitFor();
  assert.equal(await editor.inputValue(), text);
  await click('撤销应用');
  assert.equal(await editor.inputValue(), payload.source);
  await click('Vibe');
  await btn('应用到编辑器').last().click();
  await editor.waitFor();
  const motion = await page.evaluate(() => window.motion);
  assert(motion.some(([, ms]) => ms === 380));
  for (const cls of ['seg-bubble', 'tab-bubble']) assert(motion.some(([c, ms]) => c === cls && ms === 430));
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await click('Vibe');
  await click('写码');
  assert.equal(await page.evaluate(() => window.motion.length), motion.length);
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  console.log('motion and reduced motion OK');
  await editor.fill(text + '\n');
  await click('提交');
  assert.equal(await q('.modal-card').evaluate((e) => getComputedStyle(e).animationName), 'wb-pop');
  await click('取消');
  await q('.modal-card').waitFor({ state: 'detached' });
  await click('提交');
  const submit = response('submit');
  await click('确认提交');
  const res = await submit,
    data = await res.json();
  assert.deepEqual(res.request().postDataJSON().accepted_proposal_ids, [prop.proposal_id]);
  assert(data.ai_assisted && data.human_post_edit_diff);
  await wait('.verdict-code');
  assert.equal(await q('.verdict-count').innerText(), '通过 ' + data.passed_count + ' / ' + data.total_count);
  assert(data.passed && data.hidden_summary.total > 0);
  await wait('.wb-toast.good.visible');
  assert.match(await q('.wb-toast').innerText(), /提交成功.*全部通过/);
  assert(await editor.isEditable());
  await click('代码实战');
  await editor.fill(starter);
  await wait('.stale-note');
  await click('提交');
  const second = response('submit');
  await click('确认提交');
  const next = await (await second).json();
  assert(!next.passed && next.record_id !== data.record_id && next.challenge_id === data.challenge_id);
  await wait('.wb-toast.warn.visible');
  await click('Vibe Coding');
  await wait('.vibe-quota');
  assert.match(await q('.vibe-quota').innerText(), /本次练习剩余/);
  await page.route('**/api/workbench/vibe/propose', route => route.fulfill({
    json: { status: 'invalid_proposal', provider_status: 'llm_live' },
  }), { times: 1 });
  await q('.vibe-quick-btn').first().click();
  await page.getByText('模型未返回可用的文字建议。', { exact: true }).waitFor();
  await page.route('**/api/workbench/vibe/propose', route => route.fulfill({
    status: 409, json: { code: 'proofpilot.budget.exceeded', message: '本次模型预算不足' },
  }), { times: 1 });
  await q('.vibe-quick-btn').first().click();
  await q('.vibe-box.failure').filter({ hasText: '本次模型预算不足' }).waitFor();
  assert.equal(await q('.wb-error').count(), 0);
  assert(await q('.vibe-quick-btn').first().isEnabled());
  let attempts = 0;
  const limited = async (route) => {
    attempts++;
    await route.fulfill({ status: 429, json: {
      code: 'vibe_prompt_limit', message: '本次练习 AI 提示次数已用完，可继续写码和提交。',
      vibe_quota: { limit: 5, used: 5, remaining: 0 },
    } });
  };
  await page.route('**/api/workbench/vibe/propose', limited);
  await q('.vibe-textarea').fill('保留这条需求');
  await click('生成代码提案');
  await wait('.vibe-quota.exhausted');
  assert.equal(await q('.vibe-textarea').inputValue(), '保留这条需求');
  assert(await btn('生成代码提案').isDisabled());
  await q('.vibe-textarea').press('Control+Enter');
  await click('代码实战');
  await click('Vibe Coding');
  await wait('.vibe-quota.exhausted');
  assert.equal(attempts, 1);
  await page.unroute('**/api/workbench/vibe/propose', limited);
  await click('写码');
  await editor.fill(text);
  await page.reload();
  await editor.waitFor();
  assert.equal(await editor.inputValue(), text);
  await wait('.stale-note');
  await click('提交');
  const third = response('submit');
  await click('确认提交');
  const final = await (await third).json();
  assert(final.passed && final.ai_assisted && final.record_id !== data.record_id);
  await wait('.wb-toast.good.visible');
  await click('写码');
  await editor.fill('def submit_ticket_with_retry(requests, gateway_outcomes):\n    return 1 / 0\n');
  await wait('.stale-note');
  await click('提交');
  const reSubmit = response('submit');
  await click('确认提交');
  const reData = await (await reSubmit).json();
  assert.equal(reData.verdict, 'RE');
  await wait('.wb-toast.warn.visible');
  assert.match(await q('.verdict-code').innerText(), /执行出错/);
  await click('写码');
  await editor.fill(text);
  await wait('.stale-note');
  let abortedRequestId;
  const abortOnce = async (route) => {
    abortedRequestId = route.request().postDataJSON().request_id;
    await route.abort();
  };
  await page.route('**/api/workbench/submit', abortOnce, { times: 1 });
  await click('提交');
  await click('确认提交');
  await wait('.wb-toast.bad.visible');
  assert(abortedRequestId);
  await page.unroute('**/api/workbench/submit', abortOnce);
  await click('提交');
  const retried = response('submit');
  await click('确认提交');
  const retriedRes = await retried;
  assert.equal(retriedRes.request().postDataJSON().request_id, abortedRequestId);
  const retriedData = await retriedRes.json();
  assert(retriedData.passed);
  await wait('.wb-toast.good.visible');
  await click('写码');
  await page.route('**/api/workbench/run', route => route.fulfill({
    status: 409, json: { detail: '请求编号已用于不同内容' },
  }), { times: 1 });
  await editor.press('Control+Enter');
  await wait('.wb-error');
  assert.match(await q('.wb-error').innerText(), /请求编号已用于不同内容/);
  assert(await editor.isEditable());
  await page.route('**/api/workbench/submit', route => route.fulfill({
    status: 409, json: { code: 'workbench_closed', message: '挑战已结束，请查看已保存结果' },
  }), { times: 1 });
  await click('提交');
  await click('确认提交');
  await wait('.wb-error');
  assert.match(await q('.wb-error').innerText(), /挑战已结束.*无法继续提交/);
  assert.doesNotMatch(await q('.wb-toast').innerText(), /重试|未通过/);
  assert.equal(await editor.inputValue(), text);
  assert.equal(await btn('提交').count(), 0);
  console.log('submit', data.verdict, data.passed_count, data.total_count, 'copy, trace, diff passed');
  await click('← 返回');
}

async function interview() {
  // 只替换麦克风云转写和合成，仍然使用Room和真实工作台。
  await page.route('**/api/studio/dossiers', async (route) => {
    const r = await route.fetch();
    await route.fulfill({ json: { ...(await r.json()), voice: true } });
  });
  await page.route('**/say', (route) => route.fulfill({ body: Buffer.alloc(24000) }));
  let connection,
    warmups = 0;
  await page.routeWebSocket('**/listen', (ws) => {
    connection = ws;
    ws.onMessage((x) => {
      if (x === 'prepare_voice') {
        warmups++;
        return;
      }
      if (typeof x === 'string' && JSON.parse(x).consent) ws.send(JSON.stringify({ type: 'ready' }));
    });
  });
  let count = 0;
  page.on('request', (r) => {
    if (r.url().endsWith('/workbench/submit')) count++;
  });
  await page.clock.install();
  for (const [i, mode] of ['code', 'vibe', 'code', 'vibe'].entries()) {
    if (i === 0) await page.goto('/');
    else {
      await click('面试复盘');
      await click('准备新面试');
    }
    await click('用示例项目体验');
    await page.getByLabel('实战方式').selectOption(mode);
    await page.locator('.agenda-open').click();
    await page.getByRole('dialog').waitFor();
    const modules = await q('[data-stage]').evaluateAll((nodes) => nodes.map((n) => n.getAttribute('data-stage')));
    assert(modules.includes(mode));
    for (const name of modules)
      if (![mode, 'knowledge', 'questions'].includes(name))
        await q('[data-stage="' + name + '"] button[aria-label^="移除"]').click();
    await click('保存安排');
    await click('语音');
    await page
      .getByText(/同意将麦克风/)
      .first()
      .click();
    await click('开始面试');
    await btn('静音').waitFor();
    const launch = btn(mode === 'code' ? '进入代码实战' : '进入Vibe Coding');
    for (let n = 0; n < 3 && !(await launch.isVisible()); n++) {
      const submitted = page.waitForResponse((r) => r.url().endsWith('/answer'));
      connection.send(JSON.stringify({ type: 'final', text: '我想验证相同输入多次投递时的输出。', id: 't' + n }));
      assert.equal((await submitted).status(), 200);
      // 面试官开口后0.8秒内接着说的都算上一答，等他问完、轮到本人了再说下一句。
      await page.locator('.lz-state', { hasText: '请说话' }).or(launch).first().waitFor();
      await page.waitForTimeout(300);
    }
    const opening = page.waitForResponse((r) => r.url().endsWith('/challenge') && r.request().method() === 'POST');
    await launch.click();
    const state = await (await opening).json();
    const session = '/api/studio/interview-session/' + new URL((await opening).url()).pathname.split('/').at(-2);
    const id = state.challenge.id;
    await wait('.call-timer');
    assert.equal(await q('.wb-header').count(), 0);
    assert.match(await q('.call-timer').innerText(), /建议剩余 \d\d:\d\d/);
    assert.equal(await q('.call-actions').locator('> *').first().getAttribute('class'), 'call-timer mono');
    assert.equal(await btn('Vibe').count(), i % 2);
    assert.match(await q('.problem-title-bar').innerText(), mode === 'code' ? /独立编程/ : /Vibe Coding/);
    if (i === 0) {
      connection.send(JSON.stringify({ type: 'final', text: '重复输入不能多做一次。', id: 'work-input' }));
      await q('.caption-line')
        .getByText(/重复输入不能多做/)
        .waitFor();
      assert.match(await q('.caption-line').innerText(), /我的口述/);
      await click('静音');
      await btn('已静音').waitFor();
      assert.match(await q('.caption-line').innerText(), /验证|试一下/);
      await click('收起字幕');
      await page.getByRole('button', { name: /最近几句/ }).click();
      await page.waitForTimeout(400);
      assert.equal((await q('.fold').first().boundingBox())?.height ?? 0, 0);
      assert((await q('.fold').last().boundingBox()).height > 0);
      await click('提交面试官');
      await click('确认提交');
    } else if (i === 1) {
      await click('Vibe');
      await wait('.vibe-textarea');
      await click('回到面试');
      await click('确认回到面试');
    } else if (i === 2) {
      const [mm, ss] = (await q('.call-timer').innerText())
        .match(/(\d+):(\d+)/)
        .slice(1)
        .map(Number);
      await page.clock.fastForward((mm * 60 + ss - 55) * 1000);
      await wait('.call-timer.warn');
      await page.clock.fastForward(45000);
      await wait('.call-timer.urgent');
      await click('回到面试');
      await wait('.modal-card');
      await page.clock.fastForward(16000);
      assert.equal(count, 1);
      assert.equal(await q('.modal-card').count(), 1);
      await click('确认回到面试');
    } else {
      const backing = page.waitForResponse((r) => r.url().includes('/challenges/' + id) && r.status() === 200);
      await post(session, { operation: 'finish', expected_revision: state.revision });
      const submit = response('submit');
      await click('提交面试官');
      await click('确认提交');
      assert.equal((await submit).status(), 409);
      await backing;
      await wait('.wb-error');
      await click('回到面试');
      await q('.wb-root').waitFor({ state: 'detached' });
      break;
    }
    await q('.wb-root').waitFor({ state: 'detached' });
    await wait('.lz-room h1');
    assert.equal(count, 1);
    if (i === 0) {
      assert.ok(warmups > 0, 'prepare the next voice before judging');
      assert.match(await q('.lz-room h1').innerText(), /通过|定位/);
      assert.equal(await page.getByRole('textbox', { name: '你的回答' }).inputValue(), '重复输入不能多做一次。');
    }
    await click('结束');
    await click('确认结束');
    await wait('.report .lz-tabs');
  }
  console.log('PASS • real session, voice bridge, handback, explicit skip, timeout, conflict');
}

try {
  const ready = await (await ctx.request.get('/api/system/ready')).json();
  assert(!ready.llm_configured && ready.database === 'sqlite');
  await login();
  await practice();
  await interview();
  assert.deepEqual(errors, []);
} catch (e) {
  console.error((await page.locator('body').innerText()).slice(-580));
  throw e;
} finally {
  await browser.close();
}
