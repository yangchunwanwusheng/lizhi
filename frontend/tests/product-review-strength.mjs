import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { chromium } from 'playwright';

const origin = new URL(process.env.PRODUCT_URL || 'http://127.0.0.1:19132/');
assert.equal(origin.hostname, '127.0.0.1');
const out = process.env.EVIDENCE_DIR;
assert.ok(out, '需要指定EVIDENCE_DIR');
await fs.mkdir(out, { recursive: true });
const browser = await chromium.launch({ channel: 'msedge' });
const page = await browser.newPage({ viewport: { width: 1440, height: 960 }, acceptDownloads: true });
page.setDefaultTimeout(10000);
const errors = [], posts = [];
let saved = [], preferences = [], otherTurns = [], preferenceDelay = 0;
page.on('pageerror', e => errors.push(e.message));
const turn = { turn_id:'turn-1', session_id:'main', stage_id:'project', stage_title:'项目经历', question:'你如何验证写入次数？', answer:'我没有核对过写入次数。', followup_question:'你会怎样核对？', next_action:'clarify' };
const plan = {live:{kind:'full'}, stages:[{id:'project',title:'项目经历'}], material:{}, profile:{company:'示例公司',role:'后端开发'}};
const timeline = {session_id:'main',plan,finished_at:'2026-12-18T07:31:10Z'};
const notes = {session_id:'main', priority_turn:'turn-1', strength_turn:null, reviewed_turns:['turn-1'],related_turns:[],strength:null,priority:'这次还没有核对写入次数。',next_step:'先查看数据库中对应请求的记录数量。',example:null, schema_version:'episode_review-v7', prompt_version:'episode_review-v17',insight:{kind:'clarify',focus_quote:turn.answer,support_turn:null,support_quote:null,effect:'这样才能确认请求是否重复写入。'}};
await page.route('**/*',async route => {
 const req=route.request(), target=new URL(req.url());
 if(target.origin!==origin.origin) return route.abort();
 if(!target.pathname.startsWith('/api/')) return route.continue();
 if(req.method()!=='GET') posts.push({url:target.pathname,body:req.postDataJSON()});
 const practice=target.pathname.match(/\/turns\/(turn-[12])\/practice$/);
 if(practice && req.method()==='POST') { const body=req.postDataJSON(), id='retry-'+(saved.length+1); saved.push({id,turn_id:practice[1],answer:body.answer,question:turn.question,interaction_mode:body.interaction_mode}); return route.fulfill({json:{id}}); }
 if(target.pathname==='/api/studio/report/synthetic') return route.fulfill({json:{turns:[turn,...otherTurns],interview_review:{turns:['turn-1','turn-2'].map(id=>({turn_id:id,practice_prompt:turn.question,answers:saved.filter(a=>a.turn_id===id),attempts:[],lab_choices:[]})).filter(item=>item.answers.length)},interview_timelines:[timeline],session_notes:[notes],retry_notes:[]}});
 if(target.pathname.endsWith('/items')) {
  if(preferenceDelay) await new Promise(resolve => setTimeout(resolve, preferenceDelay));
  return route.fulfill({json:{items:preferences}});
 }
 errors.push(`unexpected ${req.method()} ${target.pathname}`); return route.abort();
});
const btn=name=>page.getByRole('button',{name,exact:true});
try {
 for (const mode of ['empty','grounded','verbatim','legacy']) {
  saved=[];
  if(mode==='grounded') {
   turn.answer='我没有核对过写入次数。我当时只对过请求编号。';
   notes.strength_quote='我当时只对过请求编号。'; notes.strength_offset=turn.answer.indexOf(notes.strength_quote);
   notes.strength='你区分了请求编号和落库次数。'; notes.strength_turn='turn-1'; notes.schema_version='episode_review-v12';
  }
  if(mode==='verbatim') {
   turn.answer='我没有核对过写入次数。我当时只对过请求编号。';
   notes.strength_quote='我当时只对过请求编号。'; notes.strength_offset=turn.answer.indexOf(notes.strength_quote);
   notes.strength=notes.strength_quote; notes.strength_turn='turn-1'; notes.schema_version='episode_review-v12';
  }
  if(mode==='legacy') { delete notes.strength_quote; delete notes.strength_offset; turn.answer='我没有核对过写入次数。'; notes.strength='你清楚说明了验证边界。'; notes.strength_turn='turn-1'; delete notes.insight; notes.schema_version='episode_review-v5'; notes.prompt_version='episode_review-v15'; }
  await page.goto(new URL('/tests/report-fixture.html',origin).href);
  await page.locator('.review-coach').waitFor();
  const box=page.locator('.session-summary');
  if(mode==='empty') {
   await page.locator('.deep-brief').waitFor();
   assert.equal(await page.locator('.anchor-source q').innerText(),turn.answer);
   assert.equal(await box.getByText('值得保留',{exact:true}).count(),0);
   await page.locator('.anchor-source').first().click();
   assert.match(await page.locator('.lz-detail').innerText(),/没有核对过写入次数/);
  } else if(mode==='grounded') {
   assert.equal(await page.locator('.kept-source q').textContent(), notes.strength_quote);
   assert.match(await page.locator('.kept-source p').textContent(), /教练解读.*请求编号和落库次数/);
   await btn('回看第1问').first().click();
   assert.match(await page.locator('.lz-detail').innerText(),/我当时只对过请求编号/);
  } else if(mode==='verbatim') {
   assert.equal(await page.locator('.kept-source q').textContent(), notes.strength_quote);
   assert.equal(await page.locator('.kept-source p').count(), 0);
   await btn('回看第1问').first().click();
   assert.doesNotMatch(await page.locator('.lz-detail').innerText(),/教练解读/);
  } else {
   await page.locator('.recap-grid').waitFor();
   assert.match(await box.innerText(), /你清楚说明了验证边界/);
   await btn('回看第1问').first().click();
   assert.match(await page.locator('.lz-detail').innerText(),/没有核对过写入次数/);
  }
  for(const width of [1440,820,390]) {
   await page.setViewportSize({width,height:960});
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
   await page.screenshot({path:path.join(out,`${mode}-${width}.png`),fullPage:true});
  }
  const download=page.waitForEvent('download');
  await btn('导出本场').click();
  const d=await download; const content=await fs.readFile(await d.path(),'utf8');
  assert.match(content,/我没有核对过写入次数/);
  assert.match(content,/先查看数据库中对应请求的记录数量/);
  if(mode==='empty') assert.doesNotMatch(content,/值得保留|undefined|null/);
  else if(mode==='grounded') {
   assert.match(content,/值得保留的原话 · 我当时只对过请求编号。/);
   assert.match(content,/教练解读 · 你区分了请求编号和落库次数。/);
  } else if(mode==='verbatim') {
   assert.match(content,/值得保留的原话 · 我当时只对过请求编号。/);
   assert.doesNotMatch(content,/教练解读/);
  } else assert.match(content,/值得保留 · 你清楚说明了验证边界/);
  await btn('从这里开始重答').click();
  assert.match(await page.locator('.lz-quote').innerText(),/没有核对过写入次数/);
  assert.ok(await page.getByLabel('重答内容').evaluate(el=>el===document.activeElement));
  const text='我会按请求标识查询记录数量。';
  await page.getByLabel('重答内容').fill(text);
  await btn('保存重答').click();
  await page.locator('.comparison').waitFor();
  assert.match(await page.locator('.comparison').innerText(), /我会按请求标识查询记录数量/);
  const afterDownload = page.waitForEvent('download');
  await btn('导出本场').click();
  assert.match(await fs.readFile(await (await afterDownload).path(), 'utf8'), /我会按请求标识查询记录数量/);
  assert.equal(posts.at(-1).body.answer,text);
  assert.equal(posts.at(-1).body.interaction_mode,'text');
  assert.equal(posts.at(-1).url,'/api/studio/report/synthetic/turns/turn-1/practice');
 }
 // 先重答适用于整个报告，而不是只遮住摘要中的一部分。
 preferences=[{kind:'preference',payload:{order:'retry_first'},status:'active'}];
 const later={turn_id:'turn-2',session_id:'main',stage_id:'project',stage_title:'项目经历',question:'后来核对过吗？',answer:'后来核对了两次记录。',next_action:'ask'};
 for(const mode of (process.env.BRIEF_CASE ? [process.env.BRIEF_CASE] : ['linked','separate-strength','no-insight','legacy-retry'])) {
  saved=[]; otherTurns=mode==='linked'||mode==='separate-strength' ? [later] : [];
  turn.answer='我没有核对过写入次数。我当时只对过请求编号。';
  notes.strength='你区分了请求编号和落库次数。';
  notes.strength_turn=mode==='separate-strength'?'turn-2':'turn-1';
  notes.strength_quote=mode==='separate-strength'?later.answer:'我当时只对过请求编号。';
  notes.strength_offset=mode==='separate-strength'?0:turn.answer.indexOf(notes.strength_quote);
  notes.schema_version='episode_review-v12'; notes.priority='对照后续记录再说明。';
  notes.next_step='将后续核对结果放在原答前。'; notes.example='后来核对了两次记录。';
  notes.related_turns=otherTurns.length?['turn-2']:[];
  if(mode==='linked'||mode==='separate-strength') notes.insight={kind:'advance',focus_quote:turn.answer,support_turn:'turn-2',support_quote:later.answer,effect:'后续记录补充了证据。'};
  else delete notes.insight;
  if(mode==='legacy-retry') { delete notes.strength_quote; delete notes.strength_offset; notes.schema_version='episode_review-v5'; }
  await page.goto(new URL('/tests/report-fixture.html',origin).href);
  await page.locator('.review-coach').waitFor();
  await btn('查看重答建议').waitFor();
  assert.doesNotMatch(await page.locator('body').innerText(),/你区分了请求编号和落库次数|将后续核对结果放在原答前|后续记录补充了证据/,'未重答时首屏和详情不能泄露解读');
  assert.equal(await page.locator('.session-summary').getByText(later.answer,{exact:true}).count(),0,'未揭示时不得显示后文示范');
  if(mode==='linked'||mode==='no-insight') {
   await page.setViewportSize({width:390,height:844});
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
   await page.screenshot({path:path.join(out,`${mode}-before.png`),fullPage:true});
  }
  if(mode==='separate-strength') {
   await btn('回看第2问').first().click();
   assert.doesNotMatch(await page.locator('.lz-detail').innerText(),/教练解读|你区分了请求编号和落库次数/,'查看其他题原话不应提前显示亮点解读');
   await page.getByLabel('重答内容').fill('我先核对其他记录。');
   await btn('保存重答').click(); await page.locator('.comparison').waitFor();
   assert.doesNotMatch(await page.locator('.session-summary').innerText(),/你区分了请求编号和落库次数/,'重答别题不能解除本题遮挡');
  }
  await btn('查看重答建议').click();
  assert.match(await page.locator('.session-summary').innerText(),/你区分了请求编号和落库次数/);
  if(mode==='linked'||mode==='no-insight') await page.screenshot({path:path.join(out,`${mode}-revealed.png`),fullPage:true});
  if(mode!=='legacy-retry') {
   const strength = page.locator('.session-summary').getByRole('heading',{name:'值得保留'}).locator('..');
   assert.equal(await strength.locator('q').textContent(),notes.strength_quote,'即使无insight也应显示准确原话');
   assert.match(await page.locator('.session-summary').innerText(),/教练解读/);
  }
  if(mode==='legacy-retry') assert.equal(await page.locator('.session-summary q').count(),0,'旧版无引文不能伪称原话');
  if(otherTurns.length) assert.ok(await page.locator('.session-summary').getByText(later.answer,{exact:true}).count()>0);
  await btn('收起重答建议').click();
  assert.doesNotMatch(await page.locator('.lz-detail').innerText(),/教练解读|你区分了请求编号和落库次数/,'收起应同时遮挡详情');
  await btn('从这里开始重答').click();
  await page.getByLabel('重答内容').fill('我会查询对应记录的数量。');
  await btn('保存重答').click(); await page.locator('.comparison').waitFor();
  assert.match(await page.locator('.session-summary').innerText(),/你区分了请求编号和落库次数/,'保存本题重答后应自动展示建议');
  await page.setViewportSize({width:1440,height:960});
 }
 // 报告先于偏好返回时也不能先闪出建议。
 if(!process.env.BRIEF_CASE) {
  saved=[]; otherTurns=[later]; preferenceDelay=1200;
  notes.schema_version='episode_review-v12'; notes.strength_turn='turn-1';
  notes.strength_quote='我当时只对过请求编号。'; notes.strength_offset=turn.answer.indexOf(notes.strength_quote);
  notes.insight={kind:'advance',focus_quote:turn.answer,support_turn:'turn-2',support_quote:later.answer,effect:'后续记录补充了证据。'};
  const settings=page.waitForResponse(res=>res.url().endsWith('/items'));
  await page.goto(new URL('/tests/report-fixture.html',origin).href);
  await page.locator('.session-summary').waitFor();
  assert.doesNotMatch(await page.locator('body').innerText(),/你区分了请求编号和落库次数|后续记录补充了证据/,'偏好尚未返回时不能提前显示解读');
  await settings; await btn('查看重答建议').waitFor();
  preferenceDelay=0;
 }
 assert.deepEqual(errors,[]);
 console.log('PASS Edge: 空亮点及旧亮点，原话跳转、重答焦点、下载内容、1440/820/390；API均为受控夹具');
} catch (error) { console.error('errors', errors, 'posts', posts, 'body', (await page.locator('body').innerText()).slice(-1800)); throw error; } finally { await browser.close(); }
