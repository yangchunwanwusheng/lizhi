// Run only against the isolated, offline Studio. No external requests or personal materials.
import {chromium} from 'playwright'
import assert from 'node:assert/strict'
import path from 'node:path'
const base = new URL(process.env.PRODUCT_URL || 'http://127.0.0.1:19781/')
assert.equal(base.hostname, '127.0.0.1')
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'msedge'})
const errors=[]
try {
  for (const [tag,viewport] of [['1366',{width:1366,height:850}],['390',{width:390,height:844}]]) {
    const p=await browser.newPage({viewport})
    p.setDefaultTimeout(15000)
    p.on('pageerror', e=>errors.push(e.message))
    const ready=await (await p.request.get(new URL('/api/system/ready',base).href)).json()
    assert.equal(ready.llm_configured,false)
    await p.goto(base.href)
    const click=async name=>p.getByRole('button',{name,exact:true}).first().click()
    const shot=async name=>{
      assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
      if(process.env.EVIDENCE_DIR) await p.screenshot({path:path.join(process.env.EVIDENCE_DIR,name+'-'+tag+'.png')})
    }
    await click('用示例项目体验')
    await click('开始面试')
    const box=p.getByLabel('你的回答',{exact:true})
    await box.fill('我负责导出调度，失败的任务按批次号重跑。')
    await click('发送')
    await p.locator('.lz-person').filter({hasText:'第2问'}).waitFor()
    const question=await p.locator('.lz-room h1').innerText()
    await box.fill('换一题')
    await click('发送')
    try { await p.getByText('刚才那句话没有算作回答。').waitFor() } catch (e) { console.log(await p.locator('.lz-room').innerText()); throw e }
    assert.notEqual(await p.locator('.lz-room h1').innerText(),question)
    await shot('reclaim-offer')
    await click('面试安排与对话')
    const history=p.getByRole('region',{name:'面试安排与对话'})
    const text=await history.innerText()
    assert(text.indexOf('我负责导出调度')<text.indexOf('换一题'),'对话要按时间顺序排，且看得到原话')
    await shot('timeline')
    await click('收起')
    await click('这是我的回答')
    await p.locator('.lz-person').filter({hasText:'第3问'}).waitFor()
    assert.equal(await p.getByText('刚才那句话没有算作回答。').count(),0)
    await shot('reclaimed')
    await p.close()
  }
  assert.deepEqual(errors,[])
  console.log('ok')
} finally { await browser.close() }
