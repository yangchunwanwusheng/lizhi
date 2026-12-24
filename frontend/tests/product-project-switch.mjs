// 检查多项目时按所选项目提问、查看提问依据不提交、改指另一个项目后草稿保留。
// 在frontend/下运行，PRODUCT_URL指向一个使用独立数据库的生产构建实例。
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import path from 'node:path';
const base = process.env.PRODUCT_URL || 'http://127.0.0.1:19783/';
const browser = await chromium.launch({channel:'msedge'});
try {
  for (const viewport of [{width:390,height:844},{width:1440,height:900}]) {
    const p = await browser.newPage({viewport});
    p.setDefaultTimeout(15000);
    const posts = [];
    p.on('request', r=>{if(r.method()==='POST' && /\/(control|answer)$/.test(r.url())) posts.push(r.url());});
    const button = name=>p.getByRole('button',{name,exact:true}).first();
    const click = name=>button(name).click();
    const shot = async tag=>{assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)); if(process.env.EVIDENCE_DIR) await p.screenshot({path:path.join(process.env.EVIDENCE_DIR, 'project-switch-'+viewport.width+'-'+tag+'.png')});};
    await p.goto(base);
    await click('用示例项目体验');
    await click('添加项目');
    await p.getByLabel('项目名称').nth(1).fill('报表助手');
    await p.locator('textarea[placeholder="仅写你负责的部分，面试官会围绕它提问"]').nth(1).fill('我负责报表导出核验。');
    await p.getByLabel('优先讨论的项目').selectOption({index:2});
    await click('开始面试');
    const heading = p.locator('.lz-room h1');
    await heading.waitFor();
    assert.match(await heading.innerText(), /报表助手/);
    const box = p.getByLabel('你的回答',{exact:true});
    await box.fill('这是尚未提交的草稿。');
    await click('更多…');
    await click('看提问依据');
    const dialog = p.getByRole('dialog',{name:'这道题为什么问我？'});
    await dialog.getByText(/报表助手/).first().waitFor();
    assert.equal(posts.length,0);
    await shot('basis');
    await click('回到题目');
    assert.equal(await box.inputValue(),'这是尚未提交的草稿。');
    await click('更多…');
    await click('我指的是另一个项目');
    const response = p.waitForResponse(r=>r.url().endsWith('/control'));
    await click('我的项目');
    assert.equal((await response).status(),200);
    await p.locator('.room-control-reply').waitFor();
    assert.match(await heading.innerText(),/我的项目/);
    assert.equal(await box.inputValue(),'这是尚未提交的草稿。');
    await click('更多…');
    await click('看提问依据');
    await dialog.getByText(/我的项目/).first().waitFor();
    await shot('switched');
    await click('回到题目');
    await p.waitForTimeout(5000);
    assert.equal(posts.length,1,'读取依据及等待不应提交');
    await p.close();
    console.log('PASS',viewport.width);
  }
} finally { await browser.close(); }
