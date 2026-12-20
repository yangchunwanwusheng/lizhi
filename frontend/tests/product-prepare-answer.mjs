// 本地API与真实Edge；麦克风、ASR、TTS和预备接口均由受控替身提供。
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import fs from 'node:fs';

const base = new URL(process.env.PRODUCT_URL || 'http://127.0.0.1:19851/');
assert.equal(base.hostname, '127.0.0.1');
const browser = await chromium.launch({channel:'msedge',args:['--autoplay-policy=no-user-gesture-required']});
const page = await browser.newPage();
const button = name => page.getByRole('button',{name,exact:true}).first();
const prep = [], cancels = [], answers = [], answerHeaders = [], errors = [], gates = [];
let socket, step = 'entry', failNextAnswer = false, immediatePrepare = false, prepareResult = true;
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
await page.route('**/api/studio/state/*', async route => {
  const response = await route.fetch(), data = await response.json();
  if (data.interview_session?.agenda?.plan) data.interview_session.agenda.plan.live = true;
  await route.fulfill({json:data});
});
await page.route('**/prepare-answer', async route => {
  prep.push(route.request().postDataJSON());
  if (immediatePrepare) return route.fulfill({status:202,json:{prepared:prepareResult}});
  await new Promise(resolve => gates.push(resolve));
  await route.fulfill({status:202,json:{prepared:true}}).catch(() => {});
});
await page.route('**/prepare-answer/cancel', async route => {
  cancels.push(route.request().postDataJSON());
  await route.fulfill({status:200,json:{cancelled:true}});
});
await page.route('**/answer', async route => {
  if (failNextAnswer) {
    failNextAnswer = false;
    await route.abort('failed');
  } else await route.continue();
});
await page.route('**/say', async route => {
  const tone = Int16Array.from({length:12000},(_,i)=>Math.round(1000*Math.sin(i/12)));
  await route.fulfill({body:Buffer.from(tone.buffer),contentType:'application/octet-stream'});
});
await page.routeWebSocket('**/listen', ws => {
  socket = ws;
  ws.onMessage(msg => {if(typeof msg==='string' && msg.includes('"consent"')) ws.send(JSON.stringify({type:'ready'}));});
});
try {
  const ready = await (await page.request.get(new URL('/api/system/ready',base).href)).json();
  assert.equal(ready.llm_configured,false); assert.equal(ready.jiuwen_configured,false);
  await page.goto(base.href); await button('用示例项目体验').click(); await button('语音').click();
  await page.getByText(/同意将麦克风/).click(); await button('开始面试').click(); await button('重听').waitFor();
  step = 'default-off';
  await button('更多').click(); const choice=page.getByLabel('提前准备追问',{exact:true});
  assert.equal(await choice.isChecked(),false);
  await button('更多').click();
  socket.send(JSON.stringify({type:'final',id:'off',text:'我负责验证输入。'}));
  await button('说完了').waitFor(); await page.waitForTimeout(350);
  assert.equal(prep.length,0,'本场未授权不得预备');
  await button('说完了').click(); await page.getByText(/第2问/).waitFor(); await button('重听').waitFor();
  step = 'consent-and-cancel';
  await button('更多').click(); await choice.check(); assert.equal(await choice.isChecked(),true);
  if (process.env.EVIDENCE_DIR) await page.screenshot({path:process.env.EVIDENCE_DIR+'/prepare-consent.png'});
  await button('更多').click();
  socket.send(JSON.stringify({type:'final',id:'first',text:'我先核对请求编号。'}));
  await page.waitForFunction(() => document.body.textContent.includes('我先核对请求编号。'));
  await expectCount(() => prep.length,1);
  // 新音量信号先于ASR事件到达，也必须立即取消。
  await page.evaluate(() => {window.__inputGain.value = 0.4;});
  await expectCount(() => cancels.length,1);
  await page.evaluate(() => {window.__inputGain.value = 0;});
  assert.equal(cancels[0].client_submission_id,prep[0].client_submission_id);
  await page.waitForTimeout(280);
  assert.equal(prep.length,1,'仅恢复静音不能重新预备旧终稿');
  socket.send(JSON.stringify({type:'start',id:'second'}));
  socket.send(JSON.stringify({type:'final',id:'second',text:'然后检查失败记录。'}));
  await expectCount(() => prep.length,2);
  step = 'automatic-with-pending-prepare';
  await expectCount(() => answers.length,2);
  assert.deepEqual(answers[1],prep[1],'正式自动交卷必须复用完全相同的packet');
  assert.equal(answerHeaders[1]['x-require-prepared'],undefined,'预备仍在途时首次交卷不能等待');
  assert.notEqual(prep[0].client_submission_id,prep[1].client_submission_id,'续说后必须换提交号');
  assert.equal(gates.length,2,'正式交卷不得等待预备响应');
  for (const release of gates) release();
  await page.getByText(/第3问/).waitFor(); await button('重听').waitFor();
  step = 'unfinished';
  socket.send(JSON.stringify({type:'final',id:'outline',text:'我分两点说。'}));
  await page.waitForTimeout(700);
  assert.equal(prep.length,2,'未展开的短引子不得预备');
  assert.equal(answers.length,2,'短引子不得自动交卷');
  step = 'manual-and-edit';
  await button('说完了').click(); await expectCount(() => answers.length,3); await settledQuestion();
  socket.send(JSON.stringify({type:'final',id:'edit',text:'我核对了两条记录。'}));
  await expectCount(() => prep.length,3);
  await button('修正转写').click(); await expectCount(() => cancels.length,2);
  assert.equal(cancels[1].client_submission_id,prep[2].client_submission_id);
  await page.getByRole('textbox',{name:'你的回答'}).fill('我核对了三条记录。');
  await button('发送').click(); await expectCount(() => answers.length,4);
  assert.notEqual(answers[3].client_submission_id,prep[2].client_submission_id,'修改后不得复用旧预备');
  await settledQuestion();
  step = 'pause-cancels';
  socket.send(JSON.stringify({type:'final',id:'pause',text:'我检查了服务日志。'}));
  await expectCount(() => prep.length,4);
  await button('暂停').click(); await expectCount(() => cancels.length,3);
  assert.equal(cancels[2].client_submission_id,prep[3].client_submission_id);
  await button('继续面试').waitFor(); await button('继续面试').click(); await button('说完了').waitFor();
  await button('说完了').click(); await expectCount(() => answers.length,5);
  assert.notEqual(answers[4].client_submission_id,prep[3].client_submission_id,'暂停取消后手动提交应使用新提交号');
  await settledQuestion();
  step = 'withdraw-consent';
  socket.send(JSON.stringify({type:'final',id:'withdraw',text:'我会先检查接口。'}));
  await expectCount(() => prep.length,5);
  await button('更多').click(); await choice.uncheck(); await expectCount(() => cancels.length,4);
  assert.equal(cancels[3].client_submission_id,prep[4].client_submission_id);
  await button('更多').click();
  await button('说完了').click(); await expectCount(() => answers.length,6);
  assert.notEqual(answers[5].client_submission_id,prep[4].client_submission_id,'撤销同意后不能复用旧预备');
  await settledQuestion();
  step = 'manual-confirm-same-packet';
  immediatePrepare = true;
  await button('更多').click(); await choice.check(); await button('更多').click();
  socket.send(JSON.stringify({type:'final',id:'confirm',text:'我核对了服务状态。'}));
  await expectCount(() => prep.length,6);
  await page.waitForTimeout(100);
  const cancelCount = cancels.length;
  await button('说完了').click(); await expectCount(() => answers.length,7);
  assert.deepEqual(answers[6],prep[5],'自动模式下手动确认相同草稿应复用预备packet');
  assert.equal(answerHeaders[6]['x-require-prepared'],'1','准备成功后必须要求复用');
  assert.equal(cancels.length,cancelCount,'相同草稿确认不应撤销预备');
  await settledQuestion();
  step = 'switch-to-manual';
  socket.send(JSON.stringify({type:'final',id:'manual',text:'我复核了任务状态。'}));
  await expectCount(() => prep.length,7);
  await button('更多').click(); await button('改为手动交卷').click(); await expectCount(() => cancels.length,5);
  assert.equal(cancels[4].client_submission_id,prep[6].client_submission_id);
  await button('说完了').click(); await expectCount(() => answers.length,8);
  assert.notEqual(answers[7].client_submission_id,prep[6].client_submission_id,'切换手动模式要取消预备');
  await settledQuestion();
  step = 'expiry';
  await button('更多').click(); await button('恢复自动接话').click();
  await page.evaluate(() => {
    const original = window.setTimeout;
    window.setTimeout = function (fn, ms, ...args) { return original(fn, ms === 8000 ? 350 : ms, ...args); };
  });
  socket.send(JSON.stringify({type:'final',id:'expiry',text:'我核实了最终结果。'}));
  await expectCount(() => prep.length,8); await expectCount(() => cancels.length,6);
  assert.equal(cancels[5].client_submission_id,prep[7].client_submission_id,'预备过期应清理');
  await button('说完了').click(); await expectCount(() => answers.length,9);
  assert.notEqual(answers[8].client_submission_id,prep[7].client_submission_id,'过期后交卷不复用旧提交号');
  await settledQuestion();
  step = 'failure-and-explicit-retry';
  immediatePrepare = false;
  socket.send(JSON.stringify({type:'final',id:'failure',text:'我确认了请求结果。'}));
  await expectCount(() => prep.length,9);
  failNextAnswer = true;
  await button('说完了').click(); await expectCount(() => answers.length,10);
  await page.getByRole('alert').waitFor();
  await page.waitForTimeout(350);
  assert.equal(answers.length,10,'失败后不得静默重交');
  assert.deepEqual(answers[9],prep[8]);
  assert.equal(answerHeaders[9]['x-require-prepared'],undefined,'预备在途时首次提交不加严格头');
  await button('说完了').click(); await expectCount(() => answers.length,11);
  assert.deepEqual(answers[10],answers[9],'显式重试必须沿用同一提交号和内容');
  assert.equal(answerHeaders[10]['x-require-prepared'],'1','无回执后的原包重试必须要求准备结果');
  await settledQuestion();
  step = 'explicitly-not-prepared';
  immediatePrepare = true; prepareResult = false;
  socket.send(JSON.stringify({type:'final',id:'skipped',text:'我核对了日志结果。'}));
  await expectCount(() => prep.length,10); await page.waitForTimeout(80);
  failNextAnswer = true;
  await button('说完了').click(); await expectCount(() => answers.length,12);
  await page.getByRole('alert').waitFor();
  await button('说完了').click(); await expectCount(() => answers.length,13);
  assert.deepEqual(answers[12],answers[11]);
  assert.equal(answerHeaders[12]['x-require-prepared'],undefined,'明确未预备时继续普通交卷路径');
  await settledQuestion();
  step = 'component-destroy';
  immediatePrepare = false;
  socket.send(JSON.stringify({type:'final',id:'destroy',text:'我检查了缓存状态。'}));
  await expectCount(() => prep.length,11);
  // 模拟路由卸载，触发真实组件的onBeforeUnmount；不模拟浏览器强制终止进程。
  await page.evaluate(() => document.querySelector('#app').__vue_app__.unmount());
  await expectCount(() => cancels.length,7);
  assert.equal(cancels[6].client_submission_id,prep[10].client_submission_id,'组件销毁应取消该预备');
  assert.deepEqual(errors,[]);
  console.log('PASS • 默认关闭、同意、续说取消、冻结packet、短引子、修改、暂停、撤权、手动、超时及显式重试');
} catch(error) {
  console.error('FAIL step='+step,error);
  if(process.env.EVIDENCE_DIR) await page.screenshot({path:process.env.EVIDENCE_DIR+'/prepare-failure.png',fullPage:true}).catch(()=>{});
  process.exitCode=1;
} finally {
  for(const release of gates) release();
  if(process.env.EVIDENCE_FILE) fs.writeFileSync(process.env.EVIDENCE_FILE,JSON.stringify({step,prep,cancels,answers,answerHeaders,errors},null,2));
  await browser.close();
}

async function expectCount(get, expected) {
  const end=Date.now()+10000;
  while(get()<expected && Date.now()<end) await new Promise(resolve=>setTimeout(resolve,30));
  assert.equal(get(),expected);
}
async function settledQuestion() {
  await page.waitForFunction(() => Array.from(document.querySelectorAll('button'))
    .some(button => button.textContent.trim() === '重听' && !button.disabled));
}
