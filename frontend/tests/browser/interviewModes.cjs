// Run against a local, model-free Studio with STUDIO_URL and Playwright installed.
const assert = require('node:assert/strict')
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')

async function check() {
  const target = new URL(process.env.STUDIO_URL || 'http://127.0.0.1:5175')
  assert.ok(['127.0.0.1', 'localhost'].includes(target.hostname))
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH || undefined,
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
  })
  try {
    const page = await browser.newPage({viewport:{width:1280,height:720},colorScheme:'light'})
    page.setDefaultTimeout(12000)
    const ready = await page.request.get(new URL('/api/system/ready',target).href)
    const status = await ready.json()
    assert.equal(status.jiuwen_configured,false)
    assert.equal(status.llm_configured,false)
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    await page.addInitScript(() => {
      const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
      window.testTracks = []
      navigator.mediaDevices.getUserMedia = async options => {
        const stream = await open(options)
        window.testTracks.push(...stream.getTracks())
        return stream
      }
    })
    const button = name => page.getByRole('button',{name,exact:typeof name === 'string'}).first()
    const choose = label => page.locator('.interview-modes button').filter({hasText:new RegExp('^'+label)}).click()
    const selected = () => page.locator('.interview-modes [aria-pressed=true]').innerText()
    const narrow = async () => {
      await page.setViewportSize({width:320,height:640})
      const wide = await page.evaluate(() => Array.from(document.querySelectorAll(
        '.studio,.shell-header,.lobby,.waiting-room,.meeting-head,.conversation,.composer,.voice-panel,.interview-modes'
      )).filter(el=>el.scrollWidth>el.clientWidth+2).map(el=>el.className))
      assert.deepEqual(wide,[])
      await page.setViewportSize({width:1280,height:720})
    }

    await page.goto(target.href)
    await button('先用示例体验').click()
    await button(/直接进行岗位面试/).click()
    await page.locator('.stage-list li').first().waitFor()
    await button('确认方案').click()
    await choose('视频')
    await narrow()
    assert.equal(await page.evaluate(()=>testTracks.length),0)
    await button('预览摄像头').click()
    await page.waitForFunction(()=>testTracks.some(t=>t.readyState==='live'))
    await choose('语音')
    await page.waitForFunction(()=>testTracks.every(t=>t.readyState==='ended'))
    await button('返回修改方案').click()
    await button('确认方案').click()
    assert.match(await selected(),/语音/)
    await button('开始面试').click()
    await button('开始语音面试').waitFor()
    await narrow()
    const editor = page.locator('#stage-answer')
    await editor.fill('同时提交，同时回滚')
    await choose('视频')
    await button('开启声音与画面分析').waitFor()
    assert.equal(await button('临场练习').getAttribute('aria-pressed'),'true')
    await button('数字人对话').click()
    await button('开启视频面试与语音').waitFor()
    await narrow()
    assert.equal(await page.evaluate(()=>testTracks.length),1)
    await button('切换到深色').click()
    // Restore a fixed ASR warning, independent of device timing and ASR confidence.
    await page.evaluate(() => {
      const key = Object.keys(sessionStorage).find(k=>k.startsWith('pp_interview_draft:['))
      const draft = JSON.parse(sessionStorage.getItem(key))
      draft.uncertain = ['同时']
      sessionStorage.setItem(key,JSON.stringify(draft))
    })
    await page.reload()
    await button('开启声音与画面分析').waitFor()
    assert.equal(await button('临场练习').getAttribute('aria-pressed'),'true')
    await button('数字人对话').click()
    await button('开启视频面试与语音').waitFor()
    assert.equal(await selected(),'视频')
    assert.equal(await page.evaluate(()=>testTracks.length),0)
    assert.equal(await page.getByRole('checkbox',{name:/同时发送/}).isChecked(),false)
    await choose('文字')
    const mark = button('在草稿中选中同时')
    for (const start of [0,5,0]) {
      await mark.click()
      assert.deepEqual(await editor.evaluate(e=>[e.selectionStart,e.selectionEnd]),[start,start+2])
    }
    await editor.fill('分别提交，分别回滚')
    assert.equal(await mark.count(),0)
    await button('切换到浅色').click()
    await button('暂停').click()
    await button('恢复').waitFor()
    await button('恢复').click()
    await button('暂停').waitFor()
    assert.equal(await editor.inputValue(),'分别提交，分别回滚')
    await button('结束面试').click()
    await button('确认结束').click()
    await page.locator('.finished').waitFor()
    await page.locator('.shell-header button[title^="展开导航栏"]').click()
    await button(/简历与源码体检/).click()
    await page.locator('.interview-shell').waitFor({state:'detached'})
    assert.equal(await page.locator('.interview-theme').count(),0)
    assert.deepEqual(errors,[])
    console.log('PASS: lobby, release, switching, restoration, dictation, pause and route isolation')
  } finally { await browser.close() }
}
check().catch(error=>{console.error(error); process.exitCode=1})
