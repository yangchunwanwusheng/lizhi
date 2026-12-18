// 真实离线入口。提纲按方向消耗，提前转场不能把剩余时间全送给反问。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || 'msedge'});
const page = await browser.newPage({viewport: {width: 390, height: 844}, hasTouch: true});
page.setDefaultTimeout(15000);
const click = (name) => page.getByRole('button', {name, exact: true}).first().click();
try {
  const ready = await (await page.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(ready.jiuwen_configured, false);
  await page.goto(url);
  await click('用示例项目体验');
  await page.locator('.agenda-open').click();
  const list = page.locator('[data-stage]');
  const names = await list.evaluateAll(nodes => nodes.map(node => node.dataset.stage));
  if (!names.includes('resume')) await click('添加项目经历');
  for (const id of names) {
    if (!['resume', 'questions'].includes(id))
      await page.locator('[data-stage="' + id + '"] button[aria-label^="移除"]').click();
  }
  await click('保存安排');
  const created = page.waitForResponse(r => r.url().includes('/interview-session/') && r.request().method() === 'POST');
  await click('开始面试');
  const initial = await (await created).json();
  assert.deepEqual(initial.agenda.plan.stages.map(x=>x.id), ['resume','questions']);
  const seen = new Set(), topics = new Set();
  let advanced = false;
  for (let turn = 1; turn <= 14; turn++) {
    await page.getByLabel('你的回答').fill('在第' + turn + '次练习中，我用相同的订单编号对过两条记录。');
    const wait = page.waitForResponse(r => r.url().endsWith('/answer'));
    await click('发送');
    const response = await wait;
    assert.equal(response.status(), 200);
    const row = await response.json();
    assert.equal(row.engine, 'local');
    assert.equal(row.stage_id, 'resume');
    console.log(turn, row.question, row.decision.topic || row.decision.intent);
    assert(!seen.has(row.question), row.question);
    seen.add(row.question);
    await page.getByLabel('你的回答').waitFor();
    await page.waitForFunction(() => !document.querySelector('.lz-input textarea')?.disabled);
    if (row.move_to) {
      assert.equal(row.move_to, 'questions');
      advanced = true;
      break;
    }
    assert(row.decision.topic && !topics.has(row.decision.topic));
    topics.add(row.decision.topic);
  }
  assert(advanced && topics.size >= 6);
  await page.reload();
  await page.locator('.lz-room').waitFor();
  const state = await (await page.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(state.jiuwen_configured, false);
  await click('结束');
  await click('确认结束');
  await page.locator('.lz-report').waitFor();
  console.log('PASS • offline coverage', [...topics]);
} catch (error) {
  console.error((await page.locator('body').innerText()).slice(-580));
  throw error;
} finally {
  await browser.close();
}
