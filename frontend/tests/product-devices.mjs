// 临时生成可控音视频输入。真实网关只试听固定示例，麦克风数据只接入本地测试 WebSocket。
import { chromium } from 'playwright';
import path from 'node:path';
import assert from 'node:assert/strict';
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
const live = process.env.ALLOW_SYNTHETIC_CLOUD_TEST === 'yes';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || 'msedge',
  headless: true,
  args: ['--autoplay-policy=no-user-gesture-required'],
});
const p = await browser.newPage({ viewport: { width: 1440, height: 990 } });
const btn = (name) => p.getByRole('button', { name, exact: true }).first();
const click = (name) => btn(name).click();
const errors = [];
let socket,
  clips = 0,
  attempts = 0;
p.setDefaultTimeout(18000);
p.on('pageerror', (e) => errors.push(e.message));
p.on('request', (req) => {
  if (req.url().includes('/api/studio/live/') && req.url().endsWith('/listen')) attempts++;
});
p.on('response', (res) => {
  if (res.url().includes('/preview?') && res.ok()) clips++;
});
async function snap(name) {
  await p.waitForTimeout(220);
  if (process.env.EVIDENCE_DIR)
    await p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, 'device-' + name + '.png'), fullPage: true });
}
await p.addInitScript(() => {
  window.qaStreams = [];
  window.qaFrames = [];
  const originalURL = URL.createObjectURL.bind(URL);
  URL.createObjectURL = (blob) => {
    window.qaFrames.push(['newUrl', blob.size, blob.type]);
    return originalURL(blob);
  };
  window.finishedClips = [];
  // 保留真实编码，仅延迟第一段的完成通知，复现录制结束晚于下一题开始的情况。
  const Recorder = window.MediaRecorder;
  const nativeStop = Object.getOwnPropertyDescriptor(Recorder.prototype, 'onstop');
  let recorderNumber = 0;
  window.MediaRecorder = class extends Recorder {
    constructor(...args) {
      super(...args);
      this.number = recorderNumber++;
      this.addEventListener('dataavailable', (e) => window.qaFrames.push(['blob', this.number, e.data.size]));
      this.addEventListener('start', () => window.qaFrames.push(['record-start', this.number, performance.now()]));
      this.addEventListener('stop', () => window.qaFrames.push(['record-end', this.number, performance.now()]));
    }
    set onstop(fn) {
      nativeStop.set.call(this, (event) => {
        const deliver = () => {
          window.finishedClips.push(this.number);
          fn.call(this, event);
        };
        if (this.number === 0 && !window.releaseOriginal) window.releaseOriginal = deliver;
        else deliver();
      });
    }
    get onstop() {
      return nativeStop.get.call(this);
    }
  };
  window.deviceDenied = false;
  navigator.mediaDevices.getUserMedia = async (constraints) => {
    if (window.deviceDenied) throw new DOMException('permission denied', 'NotAllowedError');
    const c = new AudioContext();
    await c.resume();
    const dest = c.createMediaStreamDestination(),
      osc = c.createOscillator(),
      gain = c.createGain();
    gain.gain.value = window.qaStreams.length ? 0 : 0.08;
    osc.frequency.value = 302;
    osc.connect(gain).connect(dest);
    osc.start();
    const stream = dest.stream;
    if (constraints.video) {
      const canvas = document.createElement('canvas');
      canvas.width = 640;
      canvas.height = 360;
      const draw = canvas.getContext('2d');
      const grd = draw.createLinearGradient(0, 0, 640, 360);
      grd.addColorStop(0, '#d9e9ff');
      grd.addColorStop(1, '#c5cced');
      draw.fillStyle = grd;
      draw.fillRect(0, 0, 640, 360);
      draw.fillStyle = '#465576';
      draw.textAlign = 'center';
      draw.font = '24px sans-serif';
      draw.fillText('虚拟摄像头', 320, 186);
      const video = canvas.captureStream(12);
      const track = video.getVideoTracks()[0];
      // 持续产帧，避免静止画布只给设备预览产生一次画面。
      const drawTimer = setInterval(() => {
        if (track.readyState === 'ended') {
          clearInterval(drawTimer);
          return;
        }
        draw.fillStyle = grd;
        draw.fillRect(0, 315, 640, 45);
        draw.fillStyle = '#657cba';
        draw.fillRect(120, 326, 40 + (Math.floor(performance.now() / 12) % 340), 4);
      }, 80);
      stream.addTrack(track);
      window.qaCanvas = canvas;
    }
    window.qaStreams.push(stream);
    return stream;
  };
});
if (!live) {
  await p.route('**/api/studio/dossiers', async (route) => {
    const response = await route.fetch(),
      data = await response.json();
    assert.equal(data.ai, false);
    await route.fulfill({ json: { ...data, voice: true } });
  });
}
await p.route('**/say', (route) => route.fulfill({ body: Buffer.alloc(24000) }));
await p.routeWebSocket('**/listen', (ws) => {
  socket = ws;
  attempts++;
  ws.onMessage((x) => {
    if (typeof x === 'string' && JSON.parse(x).consent) ws.send(JSON.stringify({ type: 'ready' }));
  });
});
const released = () =>
  p.evaluate(() => window.qaStreams.every((stream) => stream.getTracks().every((t) => t.readyState === 'ended')));
try {
  const state = await (await p.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(state.jiuwen_configured, live);
  await p.goto(url);
  await click('用示例项目体验');
  await click('视频');
  await p.getByText('设备与声音', { exact: true }).click();
  assert.equal(await p.evaluate(() => window.qaStreams.length), 0);
  assert.equal(attempts, 0);
  await click('本机检查');
  await p
    .getByText(/检测到声音/)
    .first()
    .waitFor();
  await snap('preview');
  await click('结束检查');
  assert.ok(await released());
  assert.equal(attempts, 0);
  if (live) {
    for (const role of ['技术一面', '技术二面', '综合面']) {
      await p.getByLabel('试听角色').selectOption({ label: role });
      await click('试听');
      await btn('停止试听').waitFor();
      await click('停止试听');
    }
    assert.equal(clips, 3);
    assert.equal(attempts, 0);
  } else {
    await p.evaluate(() => (window.deviceDenied = true));
    await click('本机检查');
    await p
      .getByText(/没有获得|请允许/)
      .first()
      .waitFor();
    await p.evaluate(() => (window.deviceDenied = false));
  }
  await p.getByText('设备与声音', { exact: true }).click();
  await p.getByText(/同意将麦克风/).click();
  await p.getByText(/本页临时录制自己/).click();
  await click('开始面试');
  await p.locator('.lz-self video').waitFor();
  await p.getByText(/本机录制中/).waitFor();
  await p.waitForFunction(() => window.qaFrames.some(([name, index]) => name === 'record-start' && index === 0));
  await snap('video');
  socket.send(JSON.stringify({ type: 'final', id: '1', text: '我负责工具调用和重试机制。' }));
  await p.getByText(/第2问/).waitFor();
  await p.getByText(/本机录制中/).waitFor();
  await p.waitForFunction(() => typeof window.releaseOriginal === 'function');
  await p.evaluate(() => window.releaseOriginal());
  const firstFrame = await p.evaluate(() => window.qaFrames.find(([key, index]) => key === 'blob' && index === 0));
  assert.ok(firstFrame?.[2] > 0, 'first recorded clip must have video bytes');
  await click('暂停');
  await btn('继续面试').waitFor();
  assert.ok(await released());
  await click('继续面试');
  await p.locator('.lz-self video').waitFor();
  await click('结束');
  await click('确认结束');
  await p.locator('.lz-report').waitFor();
  console.log(
    'video state',
    await p.evaluate(() => [
      window.qaFrames,
      window.finishedClips,
      document.querySelectorAll('.lz-report video').length,
      JSON.parse(Object.entries(sessionStorage).find(([k]) => k.startsWith('lz.trace.'))?.[1] || '[]').map(
        (e) => e.event,
      ),
    ]),
  );
  await p.locator('.lz-report video').first().waitFor();
  await p.waitForFunction(() => document.querySelector('.lz-report video')?.readyState >= 1);
  assert.equal(await p.locator('.lz-report video').count(), 1);
  assert.ok(await released());
  assert.match(await p.locator('.lz-report video').first().getAttribute('src'), /^blob:/);
  await click('清除本页录像');
  assert.equal(await p.locator('.lz-report video').count(), 0);
  assert.deepEqual(errors, []);
  console.log('PASS • preflight, denial or live fixed prompts, virtual video, pause/release, clip and discard', live);
} catch (e) {
  console.log('issues', errors, (await p.locator('body').innerText()).slice(-490));
  await snap('issue');
  throw e;
} finally {
  await browser.close();
}
