// 本地录制反例：模拟视频与麦克风，确认录制时不发送预备请求。
import assert from 'node:assert/strict';
import { chromium } from 'playwright';

const base = new URL(process.env.PRODUCT_URL || 'http://127.0.0.1:19851/');
assert.equal(base.hostname, '127.0.0.1');
const browser = await chromium.launch({channel:'msedge',args:['--autoplay-policy=no-user-gesture-required']});
const page = await browser.newPage(), button = name => page.getByRole('button',{name,exact:true}).first();
let socket, prepared = 0;
page.setDefaultTimeout(15000);
await page.addInitScript(() => {
  window.__mediaRequests = [];
  navigator.mediaDevices.getUserMedia = async ({video}) => {
    window.__mediaRequests.push({video:!!video});
    const ctx = new AudioContext(), audio = ctx.createMediaStreamDestination().stream;
    if (!video) return audio;
    const canvas = document.createElement('canvas'); canvas.width = 320; canvas.height = 240;
    const videoStream = canvas.captureStream(10);
    return new MediaStream([...audio.getAudioTracks(), ...videoStream.getVideoTracks()]);
  };
});
await page.route('**/api/studio/dossiers', async route => {
  const response = await route.fetch(), data = await response.json();
  assert.equal(data.ai,false); await route.fulfill({json:{...data,voice:true}});
});
await page.route('**/api/studio/state/*', async route => {
  const response = await route.fetch(), data = await response.json();
  if (data.interview_session?.agenda?.plan) data.interview_session.agenda.plan.live = true;
  await route.fulfill({json:data});
});
await page.route('**/prepare-answer', async route => { prepared++; await route.fulfill({status:202,json:{prepared:true}}); });
await page.route('**/say', async route => {
  const pcm=Int16Array.from({length:12000},(_,i)=>Math.round(1000*Math.sin(i/12)));
  await route.fulfill({body:Buffer.from(pcm.buffer),contentType:'application/octet-stream'});
});
await page.routeWebSocket('**/listen', ws => {
  socket=ws; ws.onMessage(msg => {if(typeof msg==='string' && msg.includes('"consent"')) ws.send(JSON.stringify({type:'ready'}));});
});
// 时序与提前准备是排查用的菜单项，本机开了开关才出现。
await page.addInitScript(() => localStorage.setItem('lz.debug', '1'));
try {
  const ready=await (await page.request.get(new URL('/api/system/ready',base).href)).json();
  assert.equal(ready.llm_configured,false); assert.equal(ready.jiuwen_configured,false);
  await page.goto(base.href); await button('用示例项目体验').click(); await button('视频').click();
  const recordingChoice = page.getByLabel('本页临时录制自己，刷新后清除');
  await recordingChoice.check();
  assert.equal(await recordingChoice.isChecked(),true,'须通过真实设置页明确选择录制');
  await page.getByText(/同意将麦克风/).click(); await button('开始面试').click();
  await button('重听').waitFor();
  assert.ok(await page.locator('.lz-room video').isVisible(),'进入面试后应保留视频预览');
  assert.ok(await page.evaluate(() => window.__mediaRequests.some(request => request.video)), '应请求视频设备');
  await button('更多').click();
  assert.match(await page.locator('.prepare-choice').innerText(),/开启录制时使用普通接话/);
  await page.getByLabel('提前准备追问',{exact:true}).check(); await button('更多').click();
  socket.send(JSON.stringify({type:'final',id:'record',text:'我负责测试记录。'}));
  await button('说完了').waitFor(); await page.waitForTimeout(400);
  assert.equal(prepared,0,'开启录制时不得发预备请求');
  await button('说完了').click();
  console.log('PASS • 录制开启时明确提示并使用普通接话');
} catch (error) {
  console.error('recording failure:', error);
  console.error('room text:', await page.locator('.lz-room').innerText().catch(() => 'unavailable'));
  console.error('media:', await page.evaluate(() => ({requests:window.__mediaRequests,recorder:typeof MediaRecorder})));
  if (process.env.EVIDENCE_DIR) await page.screenshot({path:process.env.EVIDENCE_DIR+'/record-failure.png',fullPage:true}).catch(()=>{});
  process.exitCode=1;
} finally { await browser.close(); }
