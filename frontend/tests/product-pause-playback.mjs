// 本地真实界面和API；麦克风、听写与播报使用受控替身。
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import fs from 'node:fs';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19841/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: 'msedge', args: ['--autoplay-policy=no-user-gesture-required'] });
const page = await browser.newPage();
const button = name => page.getByRole('button', { name, exact: true }).first();
const answers = [], errors = [];
let socket, step = 'entry';
page.setDefaultTimeout(15000);
page.on('pageerror', error => errors.push(error.message));
page.on('request', req => { if (req.url().endsWith('/answer')) answers.push(req.postDataJSON()); });
await page.addInitScript(() => {
  window.__sayCount = 0;
  navigator.mediaDevices.getUserMedia = async () => {
    const ctx = new AudioContext(), dest = ctx.createMediaStreamDestination();
    return dest.stream;
  };
  const original = window.fetch;
  window.fetch = function (url, init) {
    if (!String(url).endsWith('/say')) return original.apply(this, arguments);
    if (/^嗯/.test(JSON.parse(init.body).text)) return Promise.resolve(new Response('', { status: 503 })); // 这里只数题目的播报，不要停顿时的应声
    window.__sayCount++;
    const tone = Int16Array.from({length: 72000}, (_, i) => Math.round(1000 * Math.sin(i / 12)));
    return Promise.resolve(new Response(tone.buffer, {headers:{'content-type':'application/octet-stream'}}));
  };
});
await page.route('**/api/studio/dossiers', async route => {
  const response = await route.fetch(), data = await response.json();
  assert.equal(data.ai, false);
  await route.fulfill({json:{...data, voice:true}});
});
await page.routeWebSocket('**/listen', ws => {
  socket = ws;
  ws.onMessage(msg => { if (typeof msg === 'string' && msg.includes('"consent"')) ws.send(JSON.stringify({type:'ready'})); });
});
try {
  const ready = await (await page.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(ready.llm_configured, false); assert.equal(ready.jiuwen_configured, false);
  await page.goto(url); await button('用示例项目体验').click(); await button('语音').click();
  await page.getByText(/同意将麦克风/).click(); await button('开始面试').click();
  step = 'interrupt-draft';
  await button('打断').waitFor(); await page.waitForTimeout(150); await button('打断').click();
  socket.send(JSON.stringify({type:'final',id:'draft',text:'我负责测试，还有一些内容。'}));
  await button('说完了').waitFor();
  step = 'pause-resume-with-draft';
  await button('暂停').click(); await button('继续面试').waitFor(); await button('继续面试').click();
  await button('说完了').waitFor();
  assert.equal(await page.evaluate(() => window.__sayCount), 1, '有草稿时恢复不应自动重播');
  await button('说完了').click(); await page.getByText(/第2问/).waitFor();
  assert.ok(answers[0].voice_playbacks?.some(trace => trace.outcome !== 'ended' && trace.completed_chars === 0),
    '同题暂停恢复后仍应提交打断记录，不得让后端默认为整题听完');
  assert.ok(!answers[0].voice_playbacks.some(trace => trace.outcome === 'ended' && trace.completed_chars > 0),
    '未听完整的题不应出现完整播放回执');
  step = 'new-question';
  await button('重听').waitFor();
  socket.send(JSON.stringify({type:'final',id:'second',text:'我核对了输入和输出。'}));
  await button('说完了').click(); await page.getByText(/第3问/).waitFor();
  assert.ok(answers[1].voice_playbacks?.some(trace => trace.outcome === 'ended' && trace.completed_chars > 0), '新题应保留自身完整回执');
  assert.ok(!answers[1].voice_playbacks.some(trace => trace.outcome !== 'ended'), '新题不能继承上一题的打断回执');
  assert.deepEqual(errors, []);
  console.log('PASS • 有草稿打断后暂停恢复保留进度，换题清理');
} catch (error) {
  console.error('FAIL step=' + step, error);
  if (process.env.EVIDENCE_DIR) await page.screenshot({path:process.env.EVIDENCE_DIR + '/pause-failure.png',fullPage:true}).catch(() => {});
  process.exitCode = 1;
} finally {
  if (process.env.EVIDENCE_FILE) fs.writeFileSync(process.env.EVIDENCE_FILE, JSON.stringify({step,answers,errors},null,2));
  await browser.close();
}
