// 视频面试进工作台做完题回来：摄像头自己接回来，接不回来才退到语音并说清原因（#114）。
// 摄像头和麦克风用Edge的模拟设备，识别事件是合成的，不向云端发送声音。
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import path from 'node:path';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19340/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || 'msedge',
  args: ['--autoplay-policy=no-user-gesture-required', '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
});
try {
  for (const broken of [false, true]) {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    page.setDefaultTimeout(15000);
    const button = (name) => page.getByRole('button', { name, exact: true });
    const errors = [];
    let socket;
    page.on('pageerror', (e) => errors.push(e.message));
    await page.addInitScript(() => {
      const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      // 画面用模拟摄像头；声音换成静音，免得假设备的提示音一直推迟交卷。
      navigator.mediaDevices.getUserMedia = async (c) => {
        if (window.cameraBusy && c.video) throw new DOMException('busy', 'NotReadableError');
        const tracks = c.video ? (await real({ video: c.video })).getVideoTracks() : [];
        if (c.audio) tracks.push(...new AudioContext().createMediaStreamDestination().stream.getAudioTracks());
        return new MediaStream(tracks);
      };
    });
    await page.route('**/api/studio/dossiers', async (route) => {
      const response = await route.fetch();
      await route.fulfill({ json: { ...(await response.json()), voice: true } });
    });
    // 播报给一小段静音；播报失败的提示会盖掉要检查的那句话。
    await page.route('**/say', (route) => route.fulfill({ body: Buffer.alloc(4800), contentType: 'application/octet-stream' }));
    await page.routeWebSocket('**/listen', (ws) => {
      socket = ws;
      ws.onMessage((msg) => {
        if (typeof msg === 'string' && msg.includes('"consent"')) ws.send(JSON.stringify({ type: 'ready' }));
      });
    });
    const say = async (id, text) => {
      const sent = page.waitForResponse((r) => r.url().endsWith('/answer'));
      socket.send(JSON.stringify({ type: 'final', id, text }));
      const turn = await (await sent).json();
      // 等面试官把这一轮接完再说下一句。他出声前说的话算接着上一答。
      await page.locator('.lz-state').filter({ hasNotText: '面试官正在思考' }).waitFor();
      await page.waitForTimeout(1200);
      return turn;
    };
    const live = () => page.evaluate(() => [...document.querySelectorAll('video')]
      .some((v) => v.srcObject?.getVideoTracks().some((t) => t.readyState === 'live')));
    const snap = async (name) => {
      if (!process.env.EVIDENCE_DIR) return;
      await page.waitForTimeout(400);
      await page.screenshot({ path: path.join(process.env.EVIDENCE_DIR, '114-' + name + '.png') });
    };

    await page.goto(url);
    await button('用示例项目体验').click();
    await page.locator('.agenda-open').click();
    const stages = await page.locator('[data-stage]').evaluateAll((nodes) => nodes.map((n) => n.dataset.stage));
    for (const id of stages)
      if (!['knowledge', 'code', 'questions'].includes(id))
        await page.locator('[data-stage="' + id + '"] button[aria-label^="移除"]').click();
    await button('保存安排').click();
    await button('视频').click();
    await page.getByText(/同意将麦克风/).click();
    await button('开始面试').click();
    await page.locator('.lz-captions').waitFor();
    await page.waitForFunction(() => !!document.querySelector('video')?.srcObject);
    assert.ok(await live(), '开场有画面');

    const heading = page.locator('.lz-room h1');
    const asked = await heading.innerText();
    const again = await say('again', '能不能再描述一下刚才的题目。');
    assert.equal(again.control, true);
    assert.equal(again.followup_question, again.question);
    assert.equal(await heading.innerText(), asked, '请面试官重说不换题');

    // 面试官哪一轮插那句故意说错的话不固定，多答一两轮才轮到实战邀请。
    for (const [id, text] of [['a', '我用重复投递验证幂等边界，同一个请求号最多产生一次副作用。'], ['b', '我想试一下写代码用两个输入来验证。'],
      ['c', '可以，我想写代码验证同一个请求号只生效一次。'], ['d', '我还是想写代码，用两个输入跑一遍看结果。']])
      if ((await say(id, text)).next_action === 'challenge') break;
    await button('进入代码实战').click();
    await page.getByRole('textbox', { name: '代码编辑器' }).waitFor();
    if (broken) await page.evaluate(() => (window.cameraBusy = true));
    await button('提交面试官').click();
    await button('确认提交').click();
    await page.locator('.lz-captions').waitFor();
    await page.waitForTimeout(1500);
    if (broken) {
      assert.equal(await live(), false);
      await page.getByText(/摄像头被别的程序占着/).waitFor();
      await snap('return-failed');
    } else {
      assert.ok(await live(), '回场后画面还在');
      assert.equal(await page.getByText(/再次出镜/).count(), 0);
      await snap('return');
      await page.evaluate(() => (document.documentElement.dataset.theme = 'dark'));
      await snap('return-dark');
      await page.setViewportSize({ width: 390, height: 844 });
      await snap('return-narrow');
    }
    assert.deepEqual(errors, []);
    await page.close();
    console.log('PASS', broken ? '摄像头接不回来时退到语音并说明' : '回场后摄像头接回来');
  }
} finally {
  await browser.close();
}
