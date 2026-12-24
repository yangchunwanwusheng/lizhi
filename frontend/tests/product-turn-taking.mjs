// 抢话的三种情形：说一段停两秒接着说、交卷后半秒又接着说、开着录像。
// 真实面试页面和本机离线服务。麦克风音量、识别事件和播报都是合成的，不联网。
import assert from 'node:assert/strict';
import path from 'node:path';
import { chromium } from 'playwright';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19330/';
assert.equal(new URL(url).hostname, '127.0.0.1');
// 模型要想一会儿。这段时间里人又开口，正是最容易丢话的时候。
const THINKING = 2500;
const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || 'msedge',
  args: ['--autoplay-policy=no-user-gesture-required'],
});
const failures = [];
const check = (ok, message) => {
  console.log(ok ? '  通过' : '  没过', message);
  if (!ok) failures.push(message);
};

async function room(recording) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const button = (name) => page.getByRole('button', { name, exact: true }).first();
  const errors = [], packets = [], seen = { prepared: 0, turns: [] };
  let socket, sent = 0, serial = 0;
  page.setDefaultTimeout(20000);
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('request', (r) => r.url().endsWith('/prepare-answer') && seen.prepared++);
  page.on('response', async (r) => {
    if (!/\/api\/studio\/state\//.test(r.url())) return;
    const data = await r.json().catch(() => undefined);
    if (data?.counterfactual_turns) seen.turns = data.counterfactual_turns;
  });
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = async ({ video }) => {
      const ctx = new AudioContext(), dest = ctx.createMediaStreamDestination();
      const osc = ctx.createOscillator(), control = ctx.createGain();
      control.gain.value = 0;
      osc.connect(control).connect(dest);
      osc.start();
      window.volume = control.gain;
      if (!video) return dest.stream;
      const canvas = document.createElement('canvas'), draw = canvas.getContext('2d');
      canvas.width = 320;
      canvas.height = 240;
      setInterval(() => { draw.fillStyle = 'hsl(' + (performance.now() / 20) % 360 + ' 40% 60%)'; draw.fillRect(0, 0, 320, 240); }, 100);
      return new MediaStream([...dest.stream.getAudioTracks(), ...canvas.captureStream(10).getVideoTracks()]);
    };
    window.sounds = [];
    const start = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function (when = 0, ...rest) {
      window.sounds.push({ at: performance.now() + Math.max(0, when - this.context.currentTime) * 1000, ack: this.buffer.duration < 0.5 });
      return start.call(this, when, ...rest);
    };
  });
  if (process.env.DIST_DIR) {
    // 拿另一份构建的页面对照，接口仍用同一个服务。
    await page.route((u) => u.origin === new URL(url).origin && !u.pathname.startsWith('/api/'), (route) => {
      const { pathname } = new URL(route.request().url());
      return route.fulfill({ path: path.join(process.env.DIST_DIR, pathname === '/' ? 'index.html' : pathname) });
    });
  }
  await page.route('**/api/studio/dossiers', async (route) => {
    const response = await route.fetch(), data = await response.json();
    assert.equal(data.ai, false);
    await route.fulfill({ json: { ...data, voice: true } });
  });
  await page.route('**/say', (route) => {
    const seconds = /^嗯/.test(route.request().postDataJSON().text) ? 0.3 : 2;
    const tone = Int16Array.from({ length: seconds * 24000 }, (_, i) => Math.round(240 * Math.sin(i / 12)));
    return route.fulfill({ body: Buffer.from(tone.buffer), contentType: 'application/octet-stream' });
  });
  await page.route('**/answer', async (route) => {
    packets.push(route.request().postDataJSON());
    const response = await route.fetch();
    await page.waitForTimeout(THINKING);
    await route.fulfill({ response });
  });
  await page.routeWebSocket('**/listen', (ws) => {
    socket = ws;
    sent = 0;
    ws.onMessage((msg) => {
      if (typeof msg !== 'string') sent += msg.length / 32;
      else if (msg.includes('"consent"')) ws.send(JSON.stringify({ type: 'ready' }));
    });
  });
  const clock = () => page.evaluate(() => performance.now());
  const asr = (type, id, text, begin) => socket.send(JSON.stringify({ type, id, text, begin }));
  const pause = (ms) => page.waitForTimeout(ms);
  return {
    page, button, packets, seen, errors, pause, clock,
    /** 说一段话，返回起止时刻。终稿比末音晚750毫秒，和线上差不多。early是其实早开口了多少毫秒。 */
    async say(text, ms, early = 0) {
      const id = 's' + ++serial, begin = Math.round(sent) - early, from = await clock();
      await page.evaluate(() => (window.volume.value = 0.1));
      await pause(400);
      asr('partial', id, text.slice(0, 6), begin);
      await pause(ms - 400);
      await page.evaluate(() => (window.volume.value = 0));
      setTimeout(() => asr('final', id, text, begin), 750);
      return { from, to: await clock() };
    },
    async submitted(count) {
      for (let i = 0; packets.length < count && i < 400; i++) await pause(20);
      assert.ok(packets.length >= count, '没有等到第' + count + '次交卷');
    },
    spoke: (from, to) => page.evaluate(([a, b]) => window.sounds.filter((s) => s.at > a && s.at < b).map((s) => s.ack ? '应声' : '问题'), [from, to]),
    question: (no) => page.getByText(new RegExp('第' + no + '问')).first().waitFor(),
    heading: () => page.locator('.lz-room h1').innerText(),
    answers: () => seen.turns.filter((t) => !t.retracted).map((t) => t.answer),
    async snap(name) {
      if (process.env.EVIDENCE_DIR) await page.screenshot({ path: path.join(process.env.EVIDENCE_DIR, name + '.png') });
    },
    async open() {
      await page.goto(url);
      await button('用示例项目体验').click();
      await button(recording ? '视频' : '语音').click();
      if (recording) await page.getByLabel('本页临时录制自己，刷新后清除').check();
      await page.getByText(/同意将麦克风/).click();
      await button('开始面试').click();
      await page.waitForFunction(() => window.sounds.some((s) => !s.ack));
      await button('重听').waitFor();
      await pause(300);
    },
  };
}

const A1 = '你好，我叫小明，学计算机的，大三开始做后端。', A2 = '最近半年在做一个订单助手，主要写接口和超时重试。';
const B1 = '我负责超时以后的重试和去重，用请求号判断是不是同一次提交。', B2 = '后来又加了状态检查，已经支付的订单不会再走一遍。';
const C1 = '上线以后盯了两周日志，没有再出现重复扣款。', C2 = '另外我还补了对账脚本，每天夜里跑一遍。';
const D1 = '这个脚本读的是前一天的订单和支付流水。', D2 = '两边对不上的会写进一张表，第二天有人看。';
const E1 = '重试次数是压测以后定的，三次以内能恢复九成。', E2 = '再多就会把下游拖慢，所以剩下的直接报错。';
const F1 = '报错以后页面会提示稍后再试，订单状态不变。', F2 = '用户重新点的时候带的还是原来的请求号。';

try {
  for (const recording of [false, true]) {
    const tag = recording ? '录像' : '语音';
    console.log(recording ? '开着录像' : '只开语音');
    const r = await room(recording);
    await r.open();

    console.log(' 说一段，停两秒，接着说');
    const first = await r.say(A1, 3000);
    await r.pause(2000);
    const rest = await r.say(A2, 3000);
    check((await r.spoke(first.from, rest.to)).length === 0, '人还没讲完，面试官没有出声');
    await r.question(2);
    await r.pause(300);
    check(r.answers()[0] === A1 + A2, '自我介绍记全了：' + (r.answers()[0] || '').length + '/' + (A1 + A2).length + '字');
    await r.button('重听').waitFor();
    await r.pause(300);

    console.log(' 交卷后半秒，又接着说');
    const asked = await r.heading(), before = r.packets.length;
    const half = await r.say(B1, 3500);
    await r.submitted(before + 1);
    await r.pause(500);
    const more = r.say(B2, 3500);
    await r.pause(2900);
    check(await r.heading() === asked, '他还在说，题面没有换走');
    await r.snap(tag + '-交卷后接着说');
    const { to } = await more;
    check((await r.spoke(half.from, to)).length === 0, '他还在说，面试官没有出声');
    await r.question(3);
    await r.pause(300);
    check(r.answers()[1] === B1 + B2, '两段并成一答：' + (r.answers()[1] || '').length + '/' + (B1 + B2).length + '字');
    check(r.answers().length === 2, '只算答了两问');
    if (recording) check(new Set(r.packets.slice(before).map((p) => p.client_submission_id)).size === 1, '录像跟着同一答');
    await r.button('重听').waitFor();
    await r.snap(tag + '-并成一答后的下一问');
    await r.pause(300);

    // 停下来就先交卷，好提前想下一问。等的是面试官开口，后面的话仍算这一答。
    console.log(' 这个人常停两秒，面试官就晚点开口');
    const third = r.packets.length;
    const head = await r.say(C1, 3000);
    await r.pause(2000);
    const tail = await r.say(C2, 3000);
    check((await r.spoke(head.from, tail.to)).length === 0, '停两秒，面试官没有抢着开口');
    await r.question(4);
    await r.pause(300);
    check(r.answers().length === 3, '没有多算一答');
    if (recording) check(new Set(r.packets.slice(third).map((p) => p.client_submission_id)).size === 1, '录像还跟着这一答');
    check(r.answers()[2] === C1 + C2, '第三问记全了');
    if (!recording) {
      await r.button('重听').waitFor();
      await r.pause(300);

      console.log(' 面试官刚开口，其实本人先接着说了');
      const same = await r.heading(), sounds = await r.spoke(0, 1e9);
      await r.say(D1, 3000);
      await r.page.waitForFunction((n) => window.sounds.filter((s) => !s.ack && s.at <= performance.now()).length > n, sounds.filter((s) => s === '问题').length);
      const cut = r.say(D2, 3000, 400);
      await r.pause(1500);
      check(await r.heading() === same, '面试官停下，题面回到上一问');
      await cut;
      await r.question(5);
      await r.pause(300);
      check(r.answers()[3] === D1 + D2, '两段并成一答：' + (r.answers()[3] || '').length + '/' + (D1 + D2).length + '字');

      for (const [no, first, rest, name] of [[5, E1, E2, '暂停'], [6, F1, F2, '刷新']]) {
        console.log(' 接着说到一半' + name + '，回来还接得上');
        await r.button('重听').waitFor();
        await r.pause(300);
        const title = await r.heading(), count = r.packets.length;
        await r.say(first, 3000);
        await r.submitted(count + 1);
        await r.pause(500);
        await r.say(rest, 3000);
        await r.pause(900);
        if (name === '暂停') {
          await r.button('暂停').click();
          await r.button('继续面试').click();
          await r.button('说完了').waitFor();
          check(await r.heading() === title, '还是原来那一问');
          await r.button('说完了').click();
        } else {
          await r.page.reload();
          const box = r.page.getByRole('textbox', { name: '你的回答' });
          await box.waitFor();
          check(await box.inputValue() === first + rest, '话都还在');
          check(await r.heading() === title, '还是原来那一问');
          await r.button('发送').click();
        }
        await r.question(no + 1);
        await r.pause(300);
        check(r.answers().length === no && r.answers()[no - 1] === first + rest, '并成一答，没有多算一问');
      }
    }
    if (recording) {
      check(r.seen.prepared === 0, '录像时没有提前送出草稿');
      await r.button('重听').waitFor();
      await r.button('结束').click();
      await r.button('确认结束').click();
      await r.page.locator('.lz-report, .report, main').first().waitFor();
      await r.pause(1500);
      await r.snap('录像-复盘');
    }
    check(r.errors.length === 0, '页面没有报错' + r.errors.join('；'));
    await r.page.close();
  }
  if (failures.length) {
    console.log('没过' + failures.length + '条');
    process.exitCode = 1;
  } else console.log('PASS • 停顿、交卷后接着说、录像时，一个字没丢，面试官没插嘴');
} finally {
  await browser.close();
}
