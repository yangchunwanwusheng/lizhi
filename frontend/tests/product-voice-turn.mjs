// 使用真实面试界面和本机离线服务。合成麦克风、音频与识别事件，不向云端发送声音。
import assert from 'node:assert/strict';
import { chromium } from 'playwright';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19133/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || 'msedge',
  args: ['--autoplay-policy=no-user-gesture-required'],
});
const page = await browser.newPage();
const button = (name) => page.getByRole('button', { name, exact: true });
const packets = [], errors = [], prompts = [];
let socket, release;
page.setDefaultTimeout(15000);
page.on('pageerror', (error) => errors.push(error.message));
page.on('request', (req) => {
  if (req.url().endsWith('/answer')) packets.push(req.postDataJSON());
});
await page.addInitScript(() => {
  navigator.mediaDevices.getUserMedia = async () => {
    const ctx = new AudioContext(), dest = ctx.createMediaStreamDestination();
    const osc = ctx.createOscillator(), control = ctx.createGain();
    control.gain.value = 0;
    osc.connect(control).connect(dest);
    osc.start();
    window.volume = control.gain;
    return dest.stream;
  };
  const start = AudioBufferSourceNode.prototype.start;
  const connect = AudioBufferSourceNode.prototype.connect;
  AudioBufferSourceNode.prototype.connect = function (target, ...args) {
    window.outputGain = target.gain;
    return connect.call(this, target, ...args);
  };
  // 模拟已进入浏览器解码器、网络取消也无法撤回的旧回调。
  AudioContext.prototype.decodeAudioData = function () {
    return new Promise((resolve) => {
      window.releaseDecode = () => resolve(this.createBuffer(1, 48000, 24000));
    });
  };
  window.playCount = 0;
  AudioBufferSourceNode.prototype.start = function (...args) {
    window.playCount++;
    window.output = this.context;
    return start.apply(this, args);
  };
});
await page.route('**/api/studio/dossiers', async (route) => {
  const response = await route.fetch(), data = await response.json();
  assert.equal(data.ai, false);
  await route.fulfill({ json: { ...data, voice: true } });
});
await page.route('**/say', async (route) => {
  const said = route.request().postDataJSON().text;
  if (/^嗯/.test(said)) return route.fulfill({ status: 503 }); // 这里只数题目的播报，不要停顿时的应声
  prompts.push(said);
  if (prompts.length === 2) await new Promise((resolve) => { release = resolve; });
  if (prompts.length === 4) return route.fulfill({ body: Buffer.alloc(4), contentType: 'audio/mpeg' });
  const seconds = prompts.length === 3 ? 0.7 : 8;
  const tone = Int16Array.from({ length: seconds * 24000 }, (_, i) => Math.round(240 * Math.sin(i / 12)));
  await route.fulfill({ body: Buffer.from(tone.buffer), contentType: 'application/octet-stream' });
});
await page.routeWebSocket('**/listen', (ws) => {
  socket = ws;
  ws.onMessage((msg) => {
    if (typeof msg === 'string' && msg.includes('"consent"')) ws.send(JSON.stringify({ type: 'ready' }));
  });
});
const asr = (type, id, text = '', begin) => socket.send(JSON.stringify({ type, id, text, begin }));
try {
  const state = await (await page.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(state.jiuwen_configured, false);
  await page.goto(url);
  await button('用示例项目体验').click();
  await button('语音').click();
  await page.getByText(/同意将麦克风/).click();
  await button('开始面试').click();
  await page.waitForFunction(() => window.playCount === 1);
  await page.evaluate(() => (window.volume.value = 0.1));
  await page.waitForTimeout(390);
  await page.evaluate(() => (window.volume.value = 0));
  asr('final', 'ack', '嗯。');
  await page.waitForTimeout(160);
  assert.ok(await button('打断').isVisible(), 'a brief vocal response must not stop the interviewer');
  asr('partial', 'false-alarm', '我');
  await page.waitForFunction(() => window.outputGain.value < 0.5);
  asr('final', 'false-alarm', '我在听');
  await page.waitForFunction(() => window.outputGain.value > 0.9);
  assert.ok(await button('打断').isVisible(), 'a revised acknowledgement restores the same audio');
  assert.equal(await page.evaluate(() => window.playCount), 1);
  asr('partial', 'first', '嗯');
  asr('partial', 'first', '嗯，但我还没说完');
  await button('重听').waitFor();
  asr('final', 'first', '嗯，但我还没说完。有两个原因，第一……');
  await page.waitForTimeout(1600);
  assert.equal(packets.length, 0, 'a pause before a second point must not submit');
  asr('start', 'second');
  asr('start', 'third');
  asr('final', 'third', '第二是我改了超时时间。');
  asr('partial', 'third', '过期字幕');
  asr('final', 'third', '重复提交');
  await page.waitForTimeout(1500);
  assert.equal(packets.length, 0, 'a later final cannot skip an unfinished segment');
  asr('final', 'second', '我加了重试。');
  await page.getByText(/第2问/).waitFor();
  await button('打断').waitFor();
  assert.equal(packets[0].answer, '嗯，但我还没说完。有两个原因，第一……我加了重试。第二是我改了超时时间。');
  assert.equal(packets[0].final_segment_chars, [...'第二是我改了超时时间。'].length);
  assert.equal(packets[0].voice_playbacks[0].completed_chars, 0);
  assert.equal(packets[0].voice_playbacks[0].outcome, 'words');
  asr('final', 'second', '旧问题的回答');
  asr('final', 'late', '旧时间戳', 0);
  for (let i = 0; !release && i < 100; ++i) await page.waitForTimeout(20);
  assert.ok(release, 'the second synthesis request must be pending');
  await button('打断').click();
  release();
  await page.waitForTimeout(150);
  assert.equal(await page.evaluate(() => window.playCount), 1, 'late audio must stay cancelled');
  await button('重听').click();
  await page.waitForFunction(() => window.playCount === 2);
  await page.evaluate(() => window.output.suspend());
  await page.waitForTimeout(950);
  assert.ok(await button('打断').isVisible(), 'wall time cannot complete suspended playback');
  await page.evaluate(() => window.output.resume());
  await button('重听').waitFor();
  asr('final', 'answer2', '这是第二问的回答。');
  await button('说完了').click();
  await page.getByText(/第3问/).waitFor();
  assert.equal(packets.length, 2);
  assert.equal(packets[1].answer, '这是第二问的回答。');
  assert.equal(packets[1].session_id, packets[0].session_id);
  assert.ok(packets[1].expected_revision > packets[0].expected_revision);
  assert.deepEqual(packets[1].voice_playbacks.map((t) => [t.outcome, t.completed_chars]),
    [['cancelled', 0], ['ended', [...prompts[2]].length]]);
  const [cancelled, completed] = packets[1].voice_playbacks;
  assert.equal(cancelled.end_ms, 0, 'request latency is not playback');
  assert.ok(completed.end_ms >= 690 && completed.end_ms < 1400, 'a suspended audio clock cannot accumulate progress');
  await page.waitForFunction(() => !!window.releaseDecode);
  await button('打断').click();
  await button('重听').click();
  await page.waitForFunction(() => window.playCount === 3);
  await page.evaluate(() => window.releaseDecode());
  await page.waitForTimeout(200);
  assert.equal(await page.evaluate(() => window.playCount), 3, 'a superseded decoder cannot enqueue audio');
  assert.ok(await button('打断').isVisible(), 'an old completion must not reset the current speaker');
  await button('打断').click();
  await page.route('**/answer', (route) => route.fulfill({ status: 502, json: { detail: '面试官重复了原题' } }), {
    times: 1,
  });
  asr('final', 'outline', '我分两点说。');
  await page.waitForTimeout(2250);
  assert.equal(packets.length, 2, 'an outline can end with an ASR full stop before the answer starts');
  asr('final', 'detail', '第一，用请求号去重。第二，核对请求内容。');
  await button('核对进度').waitFor();
  assert.match(await page.locator('.lz-state').innerText(), /核对/);
  assert.equal(packets[2].answer, '我分两点说。第一，用请求号去重。第二，核对请求内容。');
  await button('核对进度').click();
  await button('核对进度').waitFor({ state: 'hidden' });
  assert.doesNotMatch(await page.locator('.lz-state').innerText(), /等你说完/);
  await button('说完了').click();
  await page.getByText(/第4问/).waitFor();
  assert.equal(packets.length, 4);
  assert.deepEqual(packets[3], packets[2], 'retry keeps the original answer and submission id');
  await button('打断').click();
  // 云端实测的同一片段。终稿误识别时，多留一次短暂停顿，用户仍可核对原文。
  asr('partial', 'revision', '我想');
  asr('final', 'revision', '我现在去了。');
  await page.waitForTimeout(2150);
  assert.equal(packets.length, 4, 'a rewritten short fragment must leave room for the continuation');
  asr('final', 'continued', '原版先提交，改版先入队。');
  await page.getByText(/第5问/).waitFor();
  assert.equal(packets[4].answer, '我现在去了。原版先提交，改版先入队。');
  assert.deepEqual(errors, []);
  console.log('PASS • backchannel, interruption, pause, reordered ASR, late TTS, replay and revision-bound progress');
} finally {
  await browser.close();
}
