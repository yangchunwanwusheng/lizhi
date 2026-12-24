// 交付前验收：默认跑两个操作人的30分钟长时间使用；另有重启保持、画面辅助、判题示例、
// 表达辅助几种单项检查，分别用--restart、--vision、--observation、--delivery选择。
// Run from frontend with Node 22+ and Playwright Edge installed.
// Set EVIDENCE_DIR to an output directory, ACCEPTANCE_PORT to an unused loopback port,
// and optionally ACCEPTANCE_RUN_TAG. Run --start, then the script for a 30-minute run.
// --delivery tests local analysis with synthetic speech, --observation tests examples.
// ACCEPTANCE_FLOW=1 starts an isolated local Jiuwen review service on port+1.
// Read instance.json for process IDs and the temporary snapshot. Stop only those
// processes after testing. Remove the named temporary snapshot when no longer needed.
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import * as fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';

const root = path.resolve(import.meta.dirname, '../..');
const evidence = path.join(process.env.EVIDENCE_DIR || path.join(os.tmpdir(),'lizhi-acceptance-evidence'),process.env.ACCEPTANCE_RUN_TAG || '');
const port = process.env.ACCEPTANCE_PORT || '19881';
fs.mkdirSync(evidence, {recursive:true});
const save = (name, data) => fs.writeFileSync(path.join(evidence,name), JSON.stringify(data,null,2));
if (process.argv.includes('--start')) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(),'lizhi-acceptance-'));
  for (const item of ['backend/proofpilot','frontend/dist','scripts/studio.py']) {
    fs.mkdirSync(path.dirname(path.join(dir,item)),{recursive:true});
    fs.cpSync(path.join(root,item),path.join(dir,item),{recursive:true});
  }
  if(process.env.ACCEPTANCE_MODELS==='1') {
    fs.cpSync(path.join(root,'frontend/public/observations'),path.join(dir,'frontend/dist/observations'),{recursive:true});
  }
  if(process.env.ACCEPTANCE_FLOW==='1') {
    fs.mkdirSync(path.join(dir,'services'),{recursive:true});
    fs.cpSync(path.join(root,'services/jiuwen'),path.join(dir,'services/jiuwen'),{
      recursive:true,filter:source=>!['.venv','.env','__pycache__','.pytest_cache','.git'].includes(path.basename(source))
    });
  }
  const hashes = {};
  function fingerprint(dirName) {
    for (const entry of fs.readdirSync(path.join(dir,dirName),{withFileTypes:true})) {
      const rel = path.join(dirName,entry.name);
      if(entry.isDirectory()) fingerprint(rel);
      else hashes[rel.replaceAll('\\','/')] = createHash('sha256').update(fs.readFileSync(path.join(dir,rel))).digest('hex');
    }
  }
  for(const item of ['backend/proofpilot','frontend/dist']) fingerprint(item);
  const env = {};
  for (const key of ['SystemRoot','SYSTEMROOT','WINDIR','PATH','TEMP','TMP','USERPROFILE']) if(process.env[key]) env[key]=process.env[key];
  Object.assign(env,{PYTHON_DOTENV_DISABLED:'1',STUDIO_PORT:port,DATABASE_URL:'sqlite+aiosqlite:///'+path.join(dir,'test.db').replaceAll('\\','/'),PROOFPILOT_WORKBENCH_DEMO:'1'});
  let flow;
  if(process.env.ACCEPTANCE_FLOW==='1') {
    const flowPort=String(Number(port)+1);
    env.JIUWEN_SERVICE_TOKEN=randomUUID()+randomUUID();
    env.JIUWEN_URL='http://127.0.0.1:'+flowPort;
    flow=spawn(path.join(root,'services/jiuwen/.venv/Scripts/python.exe'),
      ['-B','-X','utf8','-m','uvicorn','server:app','--host','127.0.0.1','--port',flowPort,'--log-level','warning','--no-access-log'],{
      cwd:path.join(dir,'services/jiuwen'),env,detached:true,windowsHide:true,
      stdio:['ignore',fs.openSync(path.join(evidence,'flow-out.log'),'w'),fs.openSync(path.join(evidence,'flow-err.log'),'w')]
    });
    flow.unref();
  }
  const child = spawn(path.join(root,'backend/.venv/Scripts/python.exe'),['-B','-X','utf8',path.join(dir,'scripts/studio.py')],{
    cwd:dir,env,detached:true,windowsHide:true,stdio:['ignore',fs.openSync(path.join(evidence,'service-out.log'),'w'),fs.openSync(path.join(evidence,'service-err.log'),'w')]
  });
  child.unref();
  save('instance.json',{pid:child.pid,flowPid:flow?.pid,snapshot:dir,started:new Date().toISOString(),hashes});
  process.exit(0);
}

const base = 'http://127.0.0.1:'+port+'/';
if(process.argv.includes('--restart')) {
  const profile=fs.mkdtempSync(path.join(os.tmpdir(),'lizhi-edge-restart-'));
  const credentials={username:'qa-'+randomUUID().slice(0,10),password:randomUUID()};
  let context;
  const click=(p,n)=>p.getByRole('button',{name:n,exact:true}).first().click();
  try {
    context=await chromium.launchPersistentContext(profile,{channel:'msedge'});
    let p=await context.newPage();
    await p.goto(base);await click(p,'粘贴经历或填写意向岗位');
    await p.getByLabel('目标公司').fill('合成重启团队');
    await p.getByLabel('目标岗位').fill('后端开发');
    await p.getByPlaceholder(/项目背景/).fill('我负责订单服务的重试。');
    await click(p,'准备面试');await click(p,'保存档案');await p.getByText(/上次保存/).waitFor();
    await click(p,'体验账号');await click(p,'注册并保留练习');
    let dialog=p.getByRole('dialog',{name:'账号'});
    await dialog.getByLabel('用户名').fill(credentials.username);
    await dialog.getByLabel('密码').fill(credentials.password);
    await click(p,'注册并保留');await p.getByRole('button',{name:credentials.username,exact:true}).waitFor();
    await context.close();context=undefined;
    context=await chromium.launchPersistentContext(profile,{channel:'msedge'});
    p=await context.newPage();await p.goto(base);
    await p.getByRole('button',{name:credentials.username,exact:true}).waitFor();
    await click(p,'面试复盘');await p.locator('.lz-target').filter({hasText:'合成重启团队'}).waitFor();
    save('restart-check.json',{passed:true,persistentProfile:true,syntheticAccount:true});
  } finally {
    await context?.close();
    fs.rmSync(profile,{recursive:true,force:true});
  }
  process.exit(0);
}
if(process.argv.includes('--vision')) {
  const browser=await chromium.launch({channel:'msedge',args:['--autoplay-policy=no-user-gesture-required']});
  const checks=[];
  try {
    for(const mode of ['models','missing','denied']) {
      const context=await browser.newContext();
      const p=await context.newPage();
      const external=[],assets=[],errors=[];
      p.setDefaultTimeout(45000);
      p.on('pageerror',e=>errors.push(e.message));
      await context.route('**/*',r=>{
        const u=new URL(r.request().url());
        if(u.origin!==new URL(base).origin){external.push(u.origin);return r.abort();}
        if(u.pathname.includes('/observations/')){
          assets.push(u.pathname);
          if(mode==='missing')return r.abort();
        }
        return r.continue();
      });
      await p.addInitScript(({mode})=>{
        window.visionEvents=[];
        window.visionStops=0;
        const NativeWorker=window.Worker;
        window.Worker=class extends NativeWorker {
          constructor(...args){super(...args);this.addEventListener('message',e=>{
            if(e.data?.type)window.visionEvents.push({type:e.data.type,status:e.data.value?.status});
          });}
          terminate(){window.visionStops++;return super.terminate();}
        };
        navigator.mediaDevices.getUserMedia=async({video})=>{
          if(mode==='denied')throw new DOMException('Synthetic permission denial','NotAllowedError');
          const ctx=new AudioContext(), dest=ctx.createMediaStreamDestination(), osc=ctx.createOscillator(), gain=ctx.createGain();
          osc.frequency.value=180; gain.gain.value=.12;
          osc.connect(gain).connect(dest); osc.start();
          const stream=dest.stream;
          if(video){
            const canvas=document.createElement('canvas');canvas.width=640;canvas.height=480;
            const c=canvas.getContext('2d');let tick=0;
            const draw=()=>{c.fillStyle='rgb('+((tick++%2)*2+30)+',30,30)';c.fillRect(0,0,640,480);};
            draw();setInterval(draw,100);
            stream.addTrack(canvas.captureStream(10).getVideoTracks()[0]);
          }
          window.syntheticTracks=stream.getTracks();
          return stream;
        };
      },{mode});
      await p.route('**/api/studio/dossiers',async r=>{
        const response=await r.fetch();await r.fulfill({json:{...await response.json(),voice:true}});
      });
      await p.route('**/say',r=>r.fulfill({status:503}));
      await p.routeWebSocket('**/listen',ws=>ws.onMessage(msg=>{
        if(typeof msg==='string' && msg.includes('"consent"'))ws.send(JSON.stringify({type:'ready'}));
      }));
      const click=n=>p.getByRole('button',{name:n,exact:true}).first().click();
      await p.goto(base);await click('用示例项目体验');await click('开始面试');
      await click('接入语音');await click('同意并开启视频');
      if(mode==='denied'){
        await p.getByText(/麦克风未连接/).waitFor();
        checks.push({mode,denied:true,external,errors});
      } else {
        await p.getByRole('button',{name:'静音',exact:true}).waitFor();
        await click('更多');await click('本机表达辅助');
        const dialog=p.getByRole('dialog',{name:'本机表达辅助'});
        await dialog.getByLabel('分析我的声音节奏').check();
        await dialog.getByLabel('同时观察画面中的动作变化').check();
        if(mode==='models'){
          await dialog.getByText('声音与画面辅助已开启').waitFor();
          assert.ok(assets.includes('/observations/face_landmarker.task'));
          assert.ok(assets.includes('/observations/pose_landmarker_lite.task'));
        } else await dialog.getByText(/画面分析不可用/).waitFor();
        await click('回到面试');
        if(mode==='models')await p.waitForFunction(()=>window.visionEvents.some(e=>e.type==='result'),null,{timeout:20000});
        await click('更多');await click('管理表达辅助');
        await dialog.getByLabel('分析我的声音节奏').uncheck();
        assert.equal(await dialog.getByLabel('同时观察画面中的动作变化').isChecked(),false);
        assert.equal(await dialog.getByLabel('同时观察画面中的动作变化').isDisabled(),true);
        if(mode==='models')assert.ok(await p.evaluate(()=>window.visionStops>0));
        await click('回到面试');await click('更多');await click('关闭摄像头');
        await click('更多');await click('改为文字');
        assert.ok(await p.evaluate(()=>window.syntheticTracks.every(t=>t.readyState==='ended')),'退出语音后合成设备轨道须停止');
        checks.push({mode,assets,external,errors});
      }
      assert.deepEqual(external,[]);assert.deepEqual(errors,[]);
      await context.close();
    }
    save('vision-check.json',{passed:true,syntheticOnly:true,checks});
  } finally {await browser.close();}
  process.exit(0);
}
if (process.argv.includes('--observation')) {
  const browser=await chromium.launch({channel:'msedge'});
  const checks=[];
  try {
    for(const viewport of [{width:390,height:844},{width:1440,height:900}]) {
      const context=await browser.newContext({viewport});
      const p=await context.newPage();
      const posts=[], errors=[];
      p.on('pageerror',e=>errors.push(e.message));
      p.on('request',r=>{if(r.method()==='POST')posts.push(r.url());});
      const click=n=>p.getByRole('button',{name:n,exact:true}).first().click();
      await p.goto(base); await click('用示例项目体验');
      if(process.env.ACCEPTANCE_FLOW==='1') {
        await p.locator('.agenda-open').click();
        await p.locator('[data-stage="project"] button[aria-label^="上移"]').click();
        await click('保存安排');
      }
      await click('开始面试');
      const dialog=p.getByRole('dialog',{name:'这道题为什么问我？'});
      for(let attempt=0;attempt<6;attempt++) {
        await click('更多…'); await click('看提问依据'); await dialog.waitFor();
        if(await dialog.getByRole('button',{name:'看验证 · 订单包邮'}).isVisible()) break;
        await click('回到题目');
        await p.getByRole('textbox',{name:'你的回答'}).fill('我负责订单服务的重试与结果核验。');
        await click('发送');
        await p.locator('.lz-input textarea:enabled').waitFor();
      }
      assert.ok(await dialog.getByRole('button',{name:'看验证 · 订单包邮'}).isVisible(),'应进入可验证的环节');
      const before=posts.length;
      for(const [label,id] of [['订单包邮','shipping'],['库存提醒','stock']]) {
        const response=p.waitForResponse(r=>r.url().endsWith('/observation-demo/'+id));
        await dialog.getByRole('button',{name:'看验证 · '+label}).click();
        const r=await response;
        assert.equal(r.status(),200);
        const data=await r.json();
        assert.equal(data.example,id);
        if(process.env.ACCEPTANCE_FLOW==='1') {
          assert.equal(data.review,'retract','真实回环复核应推翻边界假设');
          await dialog.getByText(/openJiuwen已核对回执/).waitFor();
        }
        await dialog.getByText(/实际运行/).waitFor();
        await p.waitForFunction(()=>{
          const result=document.querySelector('.observation .contrast')?.getBoundingClientRect();
          const back=document.querySelector('.basis-return')?.getBoundingClientRect();
          return result && back && result.top >= 0 && result.bottom <= innerHeight && back.bottom <= innerHeight;
        },null,{timeout:5000});
        assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
        await p.screenshot({path:path.join(evidence,'observation-'+viewport.width+'-'+id+'.png')});
        checks.push({width:viewport.width,id,review:data.review,status:r.status()});
      }
      assert.equal(posts.length,before,'验证不得提交回答');
      await click('回到题目'); assert.deepEqual(errors,[]);
      await context.close();
    }
    save('observation-check.json',{passed:true,checks});
  } finally {await browser.close();}
  process.exit(0);
}
if (process.argv.includes('--delivery')) {
  const {sessionIndex} = await import('../src/product/sessionIndex.ts');
  const timelines = [
    {session_id:'normal',started_at:'2026-12-21T10:00:00Z',finished_at:'2026-12-21T10:30:00Z',plan:{profile:{role:'后端'}}},
    {session_id:'rehearsal',finished_at:'2026-12-21T11:00:00Z',plan:{material:{rehearsal:{branch:true}}}},
    {session_id:'active',plan:{profile:{role:'后端'}}},
  ];
  const index = sessionIndex({interview_timelines:timelines,turns:[]});
  assert.deepEqual(index.map(x=>[x.sid,x.eligible]),[['active',false],['rehearsal',false],['normal',true]]);
  assert.match(index[2].label,/第1场 · 面试 · 后端 · 开始/);
  assert.match(index[1].label,/第2场 · 从原题再面/);
  assert.deepEqual(sessionIndex({interview_timelines:timelines,turns:[]}),index);
  const browser = await chromium.launch({channel:'msedge',args:['--autoplay-policy=no-user-gesture-required']});
  const context = await browser.newContext();
  const p = await context.newPage();
  const external=[], posts=[], errors=[];
  p.on('pageerror',e=>errors.push(e.message));
  p.on('request',r=>{if(r.method()==='POST') posts.push(r.url());});
  await context.route('**/*',r=>{
    if(new URL(r.request().url()).origin!==new URL(base).origin){external.push(r.request().url());return r.abort();}
    return r.continue();
  });
  await p.addInitScript(()=>{
    navigator.mediaDevices.getUserMedia=async()=>{
      const ctx=new AudioContext(), dest=ctx.createMediaStreamDestination(), osc=ctx.createOscillator(), gain=ctx.createGain();
      osc.frequency.value=180; gain.gain.value=.15;
      osc.connect(gain).connect(dest); osc.start(); return dest.stream;
    };
  });
  await p.route('**/api/studio/dossiers',async r=>{
    const response=await r.fetch(); await r.fulfill({json:{...await response.json(),voice:true}});
  });
  await p.route('**/say',r=>r.fulfill({status:503,body:'offline synthetic playback'}));
  let socket;
  await p.routeWebSocket('**/listen',ws=>{
    socket=ws;
    ws.onMessage(msg=>{if(typeof msg==='string' && msg.includes('"consent"')) ws.send(JSON.stringify({type:'ready'}));});
  });
  const btn=n=>p.getByRole('button',{name:n,exact:true}).first();
  const click=n=>btn(n).click();
  try {
    await p.goto(base); await click('用示例项目体验'); await click('开始面试');
    await click('接入语音'); await click('同意并开麦');
    await btn('静音').waitFor();
    await click('更多'); await click('本机表达辅助');
    const dialog=p.getByRole('dialog',{name:'本机表达辅助'});
    const sound=dialog.getByLabel('分析我的声音节奏');
    assert.equal(await sound.isChecked(),false);
    await sound.check(); await click('回到面试');
    const before=posts.length;
    await p.waitForTimeout(6500);
    assert.equal(posts.length,before,'分析期间不得新增HTTP POST');
    socket.send(JSON.stringify({type:'final',id:'synthetic-1',text:'我负责订单重试并核对去重结果。'}));
    await btn('说完了').waitFor();
    const answer=p.waitForResponse(r=>r.url().endsWith('/answer'));
    await click('说完了'); assert.equal((await answer).status(),200);
    await p.locator('.lz-person').filter({hasText:'第2问'}).waitFor();
    const stored=await p.evaluate(()=>Object.keys(sessionStorage).filter(k=>k.startsWith('pp_interview_draft:delivery:')).map(k=>[k,sessionStorage.getItem(k)]));
    assert.ok(stored.length,'应保存匹配的摘要');
    for(const [,v] of stored) assert.ok(!v.includes('我负责订单重试'),'摘要不得包含原话');
    await click('更多'); await click('管理表达辅助'); await sound.uncheck(); await click('回到面试');
    await click('结束'); await click('确认结束');
    await p.getByRole('tab',{name:/证据与记录/}).click();
    await p.getByRole('button',{name:/临场复盘/}).first().click();
    await click('清除本场摘要'); await click('确认清除');
    assert.equal(await p.evaluate(()=>Object.keys(sessionStorage).filter(k=>k.startsWith('pp_interview_draft:delivery:')).length),0);
    await p.evaluate(()=>sessionStorage.setItem('pp_interview_draft:delivery:synthetic-test/turn','{}'));
    await click('体验账号'); await click('退出账号');
    await click('仍然退出');
    await btn('登录').waitFor();
    assert.equal(await p.evaluate(()=>Object.keys(sessionStorage).filter(k=>k.startsWith('pp_interview_draft:delivery:')).length),0,'退出账号须清除本标签页摘要');
    assert.deepEqual(external,[]); assert.deepEqual(errors,[]);
    save('delivery-check.json',{passed:true,syntheticSpeech:true,sessionIndex:index,storedCount:stored.length,external,errors});
  } finally {await browser.close();}
  process.exit(0);
}
const duration = Number(process.env.ACCEPTANCE_DURATION_MS || 1800000);
const browser = await chromium.launch({channel:'msedge'});
const started = Date.now();
const results = {started:new Date(started).toISOString(), duration,
  script_sha256:createHash('sha256').update(fs.readFileSync(import.meta.filename)).digest('hex'),
  cycles:0, errors:[], external:[], steps:{}};
function step(name) { results.steps[name] = (results.steps[name] || 0)+1; }
async function operator(index) {
  const context = await browser.newContext({viewport:index ? {width:390,height:844} : {width:1440,height:900}});
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    if(url.origin !== new URL(base).origin) {
      results.external.push(url.origin);
      return route.abort();
    }
    return route.continue();
  });
  const p = await context.newPage();
  p.setDefaultTimeout(15000);
  p.on('pageerror', e => results.errors.push(e.message));
  const button = name => p.getByRole('button',{name,exact:true}).first();
  const click = name => button(name).click();
  try {
    await p.goto(base);
    await click('用示例项目体验');
    await click('开始面试');
    const box = p.getByRole('textbox',{name:'你的回答'});
    await box.waitFor();
    const first = await p.locator('.lz-room h1').innerText();
    await box.fill('这是操作人'+index+'的合成草稿。');
    await click('更多…');
    await click('指哪个项目？');
    await p.locator('.room-control-reply').waitFor();
    assert.equal(await p.locator('.lz-room h1').innerText(),first);
    await p.reload();
    await box.waitFor();
    assert.equal(await box.inputValue(),'这是操作人'+index+'的合成草稿。');
    step('control-reload-draft');
    await box.fill('我负责订单重试和去重，操作人'+index+'。');
    const sent = p.waitForResponse(r => r.url().endsWith('/answer'));
    await click('发送');
    assert.equal((await sent).status(),200);
    await p.locator('.lz-input textarea:enabled').waitFor();
    assert.match(await p.locator('.lz-person').innerText(),/第2问/);
    step('answer');
    await click('面试安排与对话');
    assert.ok(await p.locator('.live-history article').count());
    await click('收起');
    await click('更多…');
    await click('换到下一环节');
    await click('确认切换');
    await p.locator('.lz-input textarea:enabled').waitFor();
    step('handoff');
    assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth+1));
    await click('结束');
    await click('确认结束');
    await button('实战练习').waitFor();
    await click('实战练习');
    await p.locator('#wb-task').waitFor();
    await p.reload();
    await button('实战练习').waitFor();
    await click('实战练习');
    await p.locator('#wb-task').waitFor();
    step('workbench-reload');
  } finally { await context.close(); }
}
try {
  const ready = await (await fetch(new URL('/api/system/ready',base))).json();
  assert.equal(ready.llm_configured,false);
  assert.equal(ready.jiuwen_configured,false);
  results.ready = ready;
  do {
    const outcomes = await Promise.allSettled([operator(0),operator(1)]);
    for(const o of outcomes) if(o.status==='rejected') results.errors.push(String(o.reason?.stack || o.reason));
    results.cycles++;
    results.elapsed_ms = Date.now()-started;
    save('long-run.json',results);
    if(results.errors.length || results.external.length || results.elapsed_ms >= duration) break;
    await new Promise(r=>setTimeout(r,1000));
  } while(true);
} finally {
  results.ended = new Date().toISOString();
  save('long-run.json',results);
  await browser.close();
}
assert.deepEqual(results.errors,[]);
assert.deepEqual(results.external,[]);
assert.ok(results.elapsed_ms >= duration);
