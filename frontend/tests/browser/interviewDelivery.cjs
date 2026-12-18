// Run only on an isolated local Studio with the offline speech assets installed.
const assert = require('node:assert/strict')
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')

async function check() {
  const base=new URL(process.env.STUDIO_URL || 'http://127.0.0.1:5175')
  assert.ok(['127.0.0.1','localhost'].includes(base.hostname))
  const browser=await chromium.launch({
    executablePath:process.env.CHROME_PATH || undefined,
    args:['--use-fake-ui-for-media-stream','--use-fake-device-for-media-stream','--autoplay-policy=no-user-gesture-required'],
  })
  try {
    const page=await browser.newPage({viewport:{width:1280,height:800}})
    const ready=await (await page.request.get(new URL('/api/system/ready',base).href)).json()
    assert.equal(ready.jiuwen_configured,false)
    assert.equal(ready.llm_configured,false)
    const errors=[],requests=[],external=[]
    page.on('pageerror',e=>errors.push(e.message))
    page.on('console',m=>{
      if(m.type()==='error'&&/TypeError|ReferenceError|Unhandled|Uncaught/.test(m.text()))errors.push(m.text())
    })
    page.on('request',r=>{
      const u=new URL(r.url())
      if(/^https?:$/.test(u.protocol)&&u.origin!==base.origin)external.push(u.origin)
      if(r.method()==='POST'){
        requests.push({path:u.pathname,fields:u.pathname.endsWith('/answer')?Object.keys(r.postDataJSON()):[]})
      }
    })
    await page.addInitScript(()=>{
      window.attempts=[]
      window.streams=[]
      navigator.mediaDevices.getUserMedia=async constraints=>{
        window.attempts.push(constraints.video?'camera':'mic')
        if(constraints.video)throw new DOMException('Denied for this test','NotAllowedError')
        const ctx=new AudioContext({sampleRate:16000})
        await ctx.resume()
        const dest=ctx.createMediaStreamDestination()
        window.testSpeech=()=>{
          const schedule=(hz,start)=>{
            const node=ctx.createOscillator(),gain=ctx.createGain()
            node.frequency.value=hz
            gain.gain.value=.06
            node.connect(gain).connect(dest)
            node.start(start)
            node.stop(start+1.4)
          }
          const at=ctx.currentTime+.1
          schedule(147,at)
          schedule(220,at+3.2)
        }
        window.streams.push(...dest.stream.getTracks())
        return dest.stream
      }
    })
    const button=name=>page.getByRole('button',{name,exact:typeof name==='string'}).first()
    const reports=()=>page.evaluate(()=>Object.keys(sessionStorage)
      .filter(k=>k.startsWith('pp_interview_draft:delivery:')).map(k=>JSON.parse(sessionStorage.getItem(k))))
    await page.goto(base.href)
    await button('先用示例体验').click()
    await button(/直接进行岗位面试/).click()
    await button('确认方案').click()
    await page.locator('.interview-modes button').filter({hasText:'视频'}).click()
    await button('开始面试').click()
    await button('开启声音与画面分析').waitFor()
    assert.deepEqual(await page.evaluate(()=>attempts),[])
    await button('开启声音与画面分析').click()
    await page.getByText(/未授权摄像头/).waitFor({timeout:45000})
    const stop=button('停止朗读，继续收听')
    if(await stop.isVisible())await stop.click()
    await page.getByText('正在聆听',{exact:true}).waitFor()
    assert.deepEqual(await page.evaluate(()=>attempts),['mic','camera'])
    await page.evaluate(()=>testSpeech())
    await page.waitForTimeout(5400)
    await page.fill('#stage-answer','我负责评测样本的整理和复测。')
    await button('提交回答').click()
    await page.waitForFunction(()=>Object.keys(sessionStorage).some(k=>k.startsWith('pp_interview_draft:delivery:')))
    const saved=await reports()
    assert.equal(saved.length,1)
    assert.equal(saved[0].camera,undefined)
    assert.ok(Math.abs(saved[0].pitch.low-147)<=3 && Math.abs(saved[0].pitch.high-220)<=3)
    assert.equal(saved[0].pauses,1)
    assert.doesNotMatch(JSON.stringify(saved),/样本|speakerId|faceLandmarks|waveform|audioBuffer|pcm|embedding/i)
    await button('结束面试').click()
    await button('确认结束').click()
    await page.locator('.delivery-review').waitFor()
    assert.ok(await page.evaluate(()=>streams.every(t=>t.readyState==='ended')))
    await page.reload()
    await page.locator('.delivery-review').waitFor()
    assert.deepEqual(await page.evaluate(()=>attempts),[])
    await button('清除本场摘要').click()
    await button('确认清除').click()
    await page.locator('.delivery-review').waitFor({state:'detached'})
    assert.equal((await reports()).length,0)
    await page.getByText('我负责评测样本的整理和复测。',{exact:true}).first().waitFor()
    assert.deepEqual(external,[])
    assert.ok(!requests.some(r=>/video|relisten/.test(r.path)||r.fields.some(k=>/delivery|voiceprint|pitch|face|landmark|pose|gesture/.test(k))))
    assert.deepEqual(errors,[])
    console.log('PASS: permission, voice clock, local-only storage, refresh, clearing and media release')
  } finally {await browser.close()}
}
check().catch(e=>{console.error(e); process.exitCode=1})
