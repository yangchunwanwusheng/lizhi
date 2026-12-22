// 真实本地场次，以受控听写与等待响应检查播报和原题回放。只运行在未配置在线模型的本机实例。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';

const base = new URL(process.env.PRODUCT_URL || 'http://127.0.0.1:19113/');
assert.equal(base.hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: 'msedge', args: ['--autoplay-policy=no-user-gesture-required'] });
try {
  for (const [utterance, reply, delayed] of [
    ['让我想一会儿。', '你慢慢想。', false],
    ['Please give me a moment.', 'Take your time.', false],
    ['再给我点时间。', '你慢慢想。', true],
  ]) {
    const gate = Promise.withResolvers();
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    const prompts = [], packets = [], errors = [];
    let socket;
    page.setDefaultTimeout(12000);
    page.on('pageerror', e => errors.push(e.message));
    const ready = await (await page.request.get(new URL('/api/system/ready', base).href)).json();
    assert.equal(ready.jiuwen_configured, false);
    await page.addInitScript(() => {
      window.audioStarts = 0;
      const play = AudioBufferSourceNode.prototype.start;
      AudioBufferSourceNode.prototype.start = function (...args) {
        window.audioStarts++;
        return play.apply(this, args);
      };
      navigator.mediaDevices.getUserMedia = async () => {
        const ctx = new AudioContext();
        return ctx.createMediaStreamDestination().stream;
      };
    });
    await page.route('**/api/studio/dossiers', async route => {
      const r = await route.fetch();
      const data = await r.json();
      assert.equal(data.ai, false);
      await route.fulfill({ response: r, json: { ...data, voice: true } });
    });
    await page.route('**/answer', async route => {
      packets.push(route.request().postDataJSON());
      await route.continue();
    });
    await page.route('**/api/studio/state/*', async route => {
      const res = await route.fetch();
      const data = await res.json();
      if (packets.length === 1 && data.counterfactual_turns.length) {
        Object.assign(data.counterfactual_turns.at(-1), { next_action: 'wait', followup_question: reply });
      }
      await route.fulfill({ response: res, json: data });
    });
    await page.route('**/say', async route => {
      const said = route.request().postDataJSON().text;
      if (!/^嗯/.test(said)) prompts.push(said); // 停顿时的应声提前合成好，不算播报题目
      if (delayed && prompts.length === 2) await gate.promise;
      const pcm = Int16Array.from({ length: 4800 }, (_, i) => Math.round(1500 * Math.sin(i / 12)));
      await route.fulfill({ body: Buffer.from(pcm.buffer), contentType: 'application/octet-stream' });
    });
    await page.routeWebSocket('**/listen', ws => {
      socket = ws;
      ws.onMessage(msg => {
        if (typeof msg === 'string' && msg.includes('consent')) ws.send(JSON.stringify({ type: 'ready' }));
      });
    });
    const button = name => page.getByRole('button', { name, exact: true }).first();
    await page.goto(base.href);
    await button('用示例项目体验').click();
    await button('语音').click();
    await page.getByText(/同意将麦克风/).click();
    await button('开始面试').click();
    await button('重听').waitFor();
    const heading = page.locator('.lz-room h1');
    const question = await heading.innerText();
    const acknowledgement = page.waitForRequest(req => req.url().endsWith('/say') && req.postDataJSON().text === reply);
    socket.send(JSON.stringify({ type:'final', id:'one', text:utterance }));
    await button('说完了').click();
    await acknowledgement;
    if (delayed) await button('打断').waitFor();
    else await button('重听').waitFor();
    assert.equal(await heading.innerText(), question);
    assert.match(await page.locator('.lz-person').innerText(), /继续回答原题/);
    assert.deepEqual(prompts.slice(1), [reply]);
    if (!delayed && process.env.EVIDENCE_DIR) await page.screenshot({path:path.join(process.env.EVIDENCE_DIR, 'wait-' + (reply.startsWith('T') ? 'en' : 'zh') + '.png')});
    await button('继续编辑刚才的话').click();
    const box = page.getByRole('textbox', { name:'你的回答' });
    assert.equal(await box.inputValue(), utterance);
    assert.equal(packets.length, 1);
    await box.fill('我核对了数据库记录。');
    if (delayed) {
      const starts = await page.evaluate(() => window.audioStarts);
      gate.resolve();
      await page.waitForTimeout(500);
      assert.equal(await page.evaluate(() => window.audioStarts), starts, '编辑期间不得播放迟到的等待确认');
      assert.equal(await box.inputValue(), '我核对了数据库记录。');
      assert.equal(packets.length, 1);
    }
    const submit = page.waitForRequest(req => req.url().endsWith('/answer'));
    await button('发送').click();
    const next = (await submit).postDataJSON();
    assert.equal(next.answer, '我核对了数据库记录。');
    assert.ok(!next.voice_playbacks?.length, '等待确认不属于原题播放进度');
    assert.deepEqual(errors, []);
    await page.close();
  }
  console.log('PASS · 两种等待确认各播一次，保留原题，允许恢复发言，确认语不记为题面播放');
} finally {
  await browser.close();
}
