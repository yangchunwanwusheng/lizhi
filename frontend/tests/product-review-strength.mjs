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
let saved = [];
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
 if(target.pathname.endsWith('/turns/turn-1/practice') && req.method()==='POST') { const body=req.postDataJSON(); saved.push({id:'retry-1',answer:body.answer,question:turn.question,interaction_mode:body.interaction_mode}); return route.fulfill({json:{id:'retry-1'}}); }
 if(target.pathname==='/api/studio/report/synthetic') return route.fulfill({json:{turns:[turn],interview_review:{turns:saved.length ? [{turn_id:'turn-1',practice_prompt:turn.question,answers:saved,attempts:[],lab_choices:[]}] : []},interview_timelines:[timeline],session_notes:[notes],retry_notes:[]}});
 if(target.pathname.endsWith('/items')) return route.fulfill({json:{items:[]}});
 errors.push(`unexpected ${req.method()} ${target.pathname}`); return route.abort();
});
const btn=name=>page.getByRole('button',{name,exact:true});
try {
 for (const mode of ['empty','grounded','legacy']) {
  saved=[];
  if(mode==='grounded') {
   turn.answer='我没有核对过写入次数。我当时只对过请求编号。';
   notes.strength_quote='我当时只对过请求编号。'; notes.strength_offset=turn.answer.indexOf(notes.strength_quote);
   notes.strength='你区分了请求编号和落库次数。'; notes.strength_turn='turn-1'; notes.schema_version='episode_review-v12';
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
 assert.deepEqual(errors,[]);
 console.log('PASS Edge: 空亮点及旧亮点，原话跳转、重答焦点、下载内容、1440/820/390；API均为受控夹具');
} catch (error) { console.error('errors', errors, 'posts', posts, 'body', (await page.locator('body').innerText()).slice(-1800)); throw error; } finally { await browser.close(); }
