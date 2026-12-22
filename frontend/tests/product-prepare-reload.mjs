// 本地API与真实Edge；麦克风、ASR、TTS和预备接口均由受控替身提供。
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
const base = new URL(process.env.PRODUCT_URL || 'http://127.0.0.1:19851/');
assert.equal(base.hostname, '127.0.0.1');
const browser = await chromium.launch({channel:'msedge',args:['--autoplay-policy=no-user-gesture-required']});
const page = await browser.newPage();
const button = name => page.getByRole('button',{name,exact:true}).first();
const prep = [], answers = [], answerHeaders = [], errors = [];
let socket;
const codeQuestion = '调用额度从小于等于零改成小于零。\n  剩余额度正好为零时发生什么？';
page.setDefaultTimeout(15000);
page.on('pageerror', error => errors.push(error.message));
page.on('request', req => { if (req.url().endsWith('/answer')) { answers.push(req.postDataJSON()); answerHeaders.push({'x-require-prepared':req.headers()['x-require-prepared']}); } });
await page.addInitScript(() => {
  navigator.mediaDevices.getUserMedia = async () => {
    const ctx = new AudioContext(), dest = ctx.createMediaStreamDestination();
    const osc = ctx.createOscillator(), gain = ctx.createGain(); gain.gain.value = 0;
    osc.connect(gain).connect(dest); osc.start(); window.__inputGain = gain.gain;
    return dest.stream;
  };
});
await page.route('**/api/studio/dossiers', async route => {
  const response = await route.fetch(), data = await response.json();
  assert.equal(data.ai, false);
  await route.fulfill({json:{...data,voice:true}});
});
// 开场直接使用创建场次的回执，刷新则使用state，两处采用同一道多行题。
await page.route('**/api/studio/interview-session/*', async route => {
  const response = await route.fetch(), data = await response.json();
  data.agenda.plan.stages[data.agenda.index].opening = codeQuestion;
  await route.fulfill({json:data});
});
await page.route('**/api/studio/state/*', async route => {
  const response = await route.fetch(), data = await response.json();
  if (data.interview_session?.agenda?.plan) {
    const agenda = data.interview_session.agenda;
    agenda.plan.live = true;
    agenda.plan.stages[agenda.index].opening = codeQuestion;
  }
  await route.fulfill({json:data});
});
await page.route('**/prepare-answer', async route => {
  prep.push(route.request().postDataJSON());
  await route.fulfill({status:202,json:{prepared:true}});
});
await page.route('**/prepare-answer/cancel', route => route.fulfill({json:{cancelled:true}}));
await page.route('**/answer', route => route.abort('failed'));
await page.route('**/say', async route => {
  const tone = Int16Array.from({length:12000},(_,i)=>Math.round(1000*Math.sin(i/12)));
  await route.fulfill({body:Buffer.from(tone.buffer),contentType:'application/octet-stream'});
});
await page.routeWebSocket('**/listen', ws => {
  socket = ws;
  ws.onMessage(msg => {if(typeof msg==='string' && msg.includes('"consent"')) ws.send(JSON.stringify({type:'ready'}));});
});
// 时序与提前准备是排查用的菜单项，本机开了开关才出现。
await page.addInitScript(() => localStorage.setItem('lz.debug', '1'));
try {
 const ready=await(await page.request.get(new URL('/api/system/ready',base).href)).json();
 assert.equal(ready.llm_configured,false); assert.equal(ready.jiuwen_configured,false);
 await page.goto(base.href); await button('用示例项目体验').click(); await button('语音').click();
 await page.getByText(/同意将麦克风/).click(); await button('开始面试').click(); await button('重听').waitFor();
 assert.equal(await page.locator('.lz-center h1').innerText(), codeQuestion);
 await button('更多').click(); await page.getByLabel('提前准备追问',{exact:true}).check(); await button('更多').click();

 socket.send(JSON.stringify({type:'final',id:'reload',text:'我核对了测试结果。'}));
 await expectCount(()=>prep.length,1); await page.waitForTimeout(120);
 await button('说完了').click(); await expectCount(()=>answers.length,1); await page.getByRole('alert').waitFor();
 assert.equal(answerHeaders[0]['x-require-prepared'],'1');
 await page.reload();
 const box=page.getByRole('textbox',{name:'你的回答'}); await box.waitFor();
 assert.equal(await box.inputValue(),'我核对了测试结果。');
 assert.equal(await page.locator('.lz-center h1').innerText(), codeQuestion);
 await button('发送').click(); await expectCount(()=>answers.length,2);
 assert.deepEqual(answers[1],answers[0], '刷新后仍需使用原回答、播报回执与提交号');
 assert.equal(answerHeaders[1]['x-require-prepared'],'1');
 await page.getByRole('alert').waitFor();
 await box.fill('我修改了回答，核对的是显示行数。');
 await button('发送').click(); await expectCount(()=>answers.length,3);
 assert.notEqual(answers[2].client_submission_id,answers[0].client_submission_id);
 assert.equal(answerHeaders[2]['x-require-prepared'],undefined);
 assert.deepEqual(errors,[]);
 console.log('PASS · 预备确认断线后刷新保留原提交，修改后独立发送');
} finally { await browser.close(); }
async function expectCount(get,expected){const end=Date.now()+10000;while(get()<expected&&Date.now()<end)await new Promise(r=>setTimeout(r,30));assert.equal(get(),expected)}
