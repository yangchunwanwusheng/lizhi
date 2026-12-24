// 通过本机页面正式交卷，分别检查回答追问和直接结束时的回看与导出。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
try {
  for (const answered of [true, false]) {
    const page = await browser.newPage({
      viewport: answered ? { width: 390, height: 844 } : { width: 1366, height: 768 },
    });
    page.setDefaultTimeout(12000);
    const ready = await (await page.request.get(new URL('/api/system/ready', url).href)).json();
    assert.equal(ready.llm_configured, false);
    assert.equal(ready.jiuwen_configured, false);
    const click = name => page.getByRole('button', { name, exact: true }).click();
    const answer = async text => {
      await page.getByLabel('你的回答').fill(text);
      const wait = page.waitForResponse(r => r.url().endsWith('/answer'));
      await click('发送');
      const response = await wait;
      assert.equal(response.status(), 200);
      return response.json();
    };

    await page.goto(url);
    await click('用示例项目体验');
    await page.locator('.agenda-open').click();
    const stages = await page.locator('[data-stage]').evaluateAll(nodes => nodes.map(n => n.dataset.stage));
    for (const id of stages) {
      if (!['knowledge', 'code', 'questions'].includes(id))
        await page.locator('[data-stage="' + id + '"] button[aria-label^="移除"]').click();
    }
    await click('保存安排');
    await click('开始面试');
    let origin = await answer('我用重复投递验证幂等边界，同一个请求号最多产生一次副作用。');
    if (origin.next_action !== 'invite')
      origin = await answer('我想试一下写代码用两个输入来验证。');
    await click('进入代码实战');
    const source = await page.getByRole('textbox', { name: '代码编辑器' }).inputValue();
    await click('提交面试官');
    await click('确认提交');
    await page.getByLabel('你的回答').waitFor();
    const question = await page.locator('.lz-room h1').innerText();
    const handback = answered ? await answer('我还要补测多进程同时写入的场景。') : null;
    await click('结束');
    const report = page.waitForResponse(r => r.url().includes('/api/studio/report/'));
    await click('确认结束');
    const data = await (await report).json();
    const original = data.turns.find(t => t.challenge_receipt);
    assert.equal(original.stage_id, 'knowledge');
    assert.equal(original.answer, origin.answer);
    assert.equal(original.challenge_receipt.question, question);
    if (answered) {
      assert.equal(handback.stage_id, 'code');
      assert.equal(handback.parent_turn_id, original.turn_id);
      assert.equal(handback.return_receipt_id, original.challenge_receipt.attempt_id);
    }
    const originalIndex = data.turns.indexOf(original);
    const selected = answered ? handback : original;
    const number = originalIndex + (answered ? 2 : 1);
    const detail = page.locator('.lz-detail');
    const heading = detail.locator('#review-question');
    const receipt = detail.locator('.receipts .submission-head');
    const assertSelected = async () => {
      await receipt.waitFor();
      assert.equal(await heading.innerText(), selected.question);
      assert.match(await receipt.innerText(), /面试实战.*独立编程/);
      assert.equal((await detail.innerText()).includes('没有关联的追问回答'), !answered);
      assert.equal(await page.locator('.lz-questions button').count(), data.turns.length);
    };
    const openRecords = async () => {
      await page.getByRole('tab', { name: '证据与记录' }).click();
      assert.match(await page.locator('.recap-meta:visible').innerText(), /1次实战/);
      assert.match(await page.locator('.passage li', { hasText: '独立编程' }).innerText(), /已提交代码/);
    };
    await openRecords();
    await click('查看代码与结果');
    await assertSelected();
    assert.equal(await detail.locator('.receipts pre').count(), 0, '代码默认收着');
    await click('实际提交的代码');
    assert.equal((await detail.locator('.receipts pre').innerText()).trim(), source.trim());
    if (process.env.EVIDENCE_DIR) {
      await page.screenshot({
        path: path.join(process.env.EVIDENCE_DIR, answered ? 'answered.png' : 'ended.png'), fullPage: true,
      });
    }
    await page.reload();
    await openRecords();
    await page.getByRole('tab', { name: '逐题回看' }).click();
    await page.locator('.lz-questions button').first().click();
    const pills = page.getByRole('group', { name: '按环节筛选' });
    await pills.getByRole('button', { name: /独立编程/ }).click();
    assert.equal(await page.locator('.lz-questions button').count(), 1, '交过代码的那一问归在独立编程里');
    await pills.getByRole('button', { name: /全部/ }).click();
    await assertSelected();
    if (answered) {
      await page.locator('.lz-questions button').nth(originalIndex).click();
      assert.equal(await receipt.count(), 0);
      await page.locator('.lz-questions button').nth(number - 1).click();
      await assertSelected();
    }
    const download = page.waitForEvent('download');
    await click('导出笔记');
    const chunks = [];
    for await (const chunk of await (await download).createReadStream()) chunks.push(chunk);
    const sections = Buffer.concat(chunks).toString('utf8').split(/^### 第/m);
    assert.equal(sections.filter(s => s.includes('面试实战')).length, 1);
    assert.match(sections[number], /面试实战.*独立编程/);
    await page.close();
    console.log('PASS', answered ? 'answered handback' : 'ended without handback answer');
  }
} finally {
  await browser.close();
}
