// Run only against the isolated, offline Studio. No external requests or personal materials.
import {chromium} from 'playwright'
import assert from 'node:assert/strict'
import path from 'node:path'
const base = new URL(process.env.PRODUCT_URL || 'http://127.0.0.1:19781/')
assert.equal(base.hostname, '127.0.0.1')
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'msedge'})
const errors=[]
async function open(size={width:390,height:844}) {
  const p=await browser.newPage({viewport:size})
  p.setDefaultTimeout(7500)
  p.on('pageerror', e=>errors.push(e.message))
  const ready=await (await p.request.get(new URL('/api/system/ready',base).href)).json()
  assert.equal(ready.llm_configured,false)
  assert.equal(ready.jiuwen_configured,false)
  await p.goto(base.href)
  const button=(name)=>p.getByRole('button',{name,exact:true}).first()
  const click=async name=>button(name).click()
  await button('准备面试').waitFor()
  return {p,button,click,box:p.getByLabel('你的回答',{exact:true}),shot:async tag=>{
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
    if(process.env.EVIDENCE_DIR) await p.screenshot({path:path.join(process.env.EVIDENCE_DIR,tag+'.png')})
  }}
}
try {
  {
    const {p,click,box,shot}=await open()
    await p.locator('input[type=file]').setInputFiles({name:'demo.py',mimeType:'text/plain',buffer:Buffer.from('def demo():\n    return "blueberry-482"\n')})
    await p.getByText('给这份Python代码加样例（选填）',{exact:true}).click()
    await p.getByLabel('项目样例').fill('assert demo() == "blueberry-482"')
    await click('准备面试')
    const response=p.waitForResponse(r=>/interview-session\/[a-z0-9]+$/.test(r.url()) && r.request().method()==='POST')
    await click('开始面试')
    const res=await response
    assert.equal(res.status(),200,(await res.text()).slice(0,160))
    const agenda=(await res.json()).agenda
    assert(!agenda.plan.stages.some(s=>s.id==='resume'))
    await box.waitFor()
    await shot('source-only')
    await p.close()
  }
  {
    const {p,click,button,box,shot}=await open({width:1440,height:900})
    await click('用示例项目体验')
    await click('添加项目')
    await p.getByLabel('项目名称').nth(1).fill('报表助手')
    await p.locator('textarea[placeholder="仅写你负责的部分，面试官会围绕它提问"]').nth(1).fill('我负责导出调度和结果核验。')
    await p.getByLabel('优先讨论的项目').selectOption({index:2})
    await click('开始面试')
    await box.waitFor()
    assert.match(await p.locator('.lz-room h1').innerText(),/报表助手/)
    await click('更多…')
    await click('指哪个项目？')
    await p.locator('.room-control-reply').filter({hasText:'报表助手'}).waitFor()
    await shot('project')
    await click('更多…')
    await click('看提问依据')
    await p.getByRole('heading',{name:'这道题为什么问我？'}).waitFor()
    await shot('basis')
    await click('回到题目')
    await box.fill('中'.repeat(7999)+'🍓')
    assert.equal(await button('发送').isEnabled(),true)
    await box.fill('中'.repeat(8000)+'🍓')
    await p.getByText(/已超出 1 个字符/).waitFor()
    assert.equal(await button('发送').isEnabled(),false)
    assert.equal([...(await box.inputValue())].length,8001)
    await box.fill('我负责导出调度和结果核验。')
    await click('发送')
    await p.locator('.lz-person').filter({hasText:'第2问'}).waitFor()
    await box.fill('我还没提交这一段草稿。')
    await click('面试安排与对话')
    assert.equal(await p.getByRole('button',{name:/更正这次回答/}).first().isDisabled(),true)
    await click('收起')
    await box.fill('')
    await click('面试安排与对话')
    await click('更正这次回答')
    await p.getByText(/重新生成下一问/).waitFor()
    await box.fill('我只负责结果核验。')
    await click('发送')
    await p.locator('.lz-input textarea:enabled').waitFor()
    assert.match(await p.locator('.lz-person').innerText(),/第2问/)
    await click('更多…')
    await click('换到下一环节')
    await click('确认切换')
    await p.locator('.lz-input textarea:enabled').waitFor()
    await shot('next')
    await p.close()
  }
  {
    const {p,click,box,shot}=await open()
    await click('用示例项目体验')
    await click('开始面试')
    await box.waitFor()
    const first=await p.locator('.lz-room h1').innerText()
    let sent=0, saved=false, staleReads=0
    let release
    const pending=new Promise(resolve=>{ release=resolve })
    await p.route('**/answer',async route=>{
      sent++
      // Hold the POST response even after the server commits. Reload must restore its exact client ID.
      const response=await route.fetch()
      saved=response.ok()
      await pending
      await route.fulfill({response}).catch(()=>{})
    })
    let previous
    await p.route('**/api/studio/state/*',async route=>{
      if(saved && previous && staleReads<2) {
        staleReads++
        return route.fulfill({json:previous})
      }
      const r=await route.fetch()
      previous=await r.json()
      return route.fulfill({response:r})
    })
    await click('这题想问什么？')
    await p.locator('.room-control-reply').waitFor()
    assert(previous)
    await box.fill('先确认订单状态。')
    await click('发送')
    for(let i=0;!saved && i<50;i++)await p.waitForTimeout(100)
    assert(saved)
    await p.reload()
    release()
    await box.waitFor()
    assert.equal(await box.inputValue(),'先确认订单状态。')
    await p.locator('.lz-person').filter({hasText:'第2问'}).waitFor()
    assert.notEqual(await p.locator('.lz-room h1').innerText(),first)
    assert.equal(sent,1)
    assert.equal(staleReads,2)
    assert.equal(await box.inputValue(),'')
    await shot('refresh')
    await p.close()
  }
  {
    const {p,click,box,shot}=await open()
    await p.route('**/interview-session/*',async route=>{
      const r=await route.fetch()
      const data=await r.json()
      if(data.status==='running') data.elapsed_seconds=data.duration_minutes*60-2
      await route.fulfill({response:r,json:data})
    })
    await click('用示例项目体验')
    await click('开始面试')
    await box.fill('仍在组织答案')
    await p.getByRole('heading',{name:'本场面试时间已到'}).waitFor()
    await shot('deadline')
    await click('继续说完')
    assert.equal(await box.inputValue(),'仍在组织答案')
    await p.reload()
    await box.waitFor()
    assert.equal(await box.inputValue(),'仍在组织答案')
    assert.equal(await p.getByRole('heading',{name:'本场面试时间已到'}).count(),0)
    await p.close()
  }
  assert.deepEqual(errors,[])
  console.log('PASS source-only • selected project • Unicode • correction • manual stage • pending refresh • deadline')
} finally {await browser.close()}
