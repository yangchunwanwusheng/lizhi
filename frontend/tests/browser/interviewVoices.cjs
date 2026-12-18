// Voice preference boundaries. The silent test input and WAV response require no physical devices.
const assert = require('node:assert/strict')
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')

function exampleWav() {
  const rate = 16000
  const size = rate * 2 * 3
  const wave = Buffer.alloc(44 + size)
  wave.write('RIFF')
  wave.writeUInt32LE(size + 36, 4)
  wave.write('WAVEfmt ', 8)
  wave.writeUInt32LE(16, 16)
  wave.writeUInt16LE(1, 20)
  wave.writeUInt16LE(1, 22)
  wave.writeUInt32LE(rate, 24)
  wave.writeUInt32LE(rate * 2, 28)
  wave.writeUInt16LE(2, 32)
  wave.writeUInt16LE(16, 34)
  wave.write('data', 36)
  wave.writeUInt32LE(size, 40)
  return wave
}

async function check() {
  const target = new URL(process.env.STUDIO_URL || 'http://127.0.0.1:5175')
  assert.ok(['127.0.0.1', 'localhost'].includes(target.hostname))
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH || undefined,
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
  })
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
    const ready = await page.request.get(new URL('/api/system/ready', target).href)
    const status = await ready.json()
    assert.equal(status.jiuwen_configured, false)
    assert.equal(status.llm_configured, false)
    const renders = [], errors = []
    page.on('pageerror', e => errors.push(e.message))
    await page.addInitScript(() => {
      window.inputs = []
      navigator.mediaDevices.getUserMedia = async () => {
        const context = new AudioContext()
        const input = context.createMediaStreamDestination()
        window.inputs.push({ context, input })
        return input.stream
      }
    })
    await page.route('**/api/studio/speech/voices', route => route.fulfill({
      json: { native: true, melo: true, neural: true, english: true },
    }))
    await page.route('**/api/studio/speech/render', route => {
      renders.push(route.request().postDataJSON())
      return route.fulfill({ contentType: 'audio/wav', body: exampleWav() })
    })
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string' }).first()
    const click = name => button(name).click()
    await page.goto(target.href)
    await click('先用示例体验')
    await click(/直接进行岗位面试/)
    await click('确认方案')
    await click(/语音＋文字/)
    const voice = page.getByLabel('候场音色')
    await voice.waitFor()
    assert.deepEqual(await voice.locator('option').allTextContents(), ['清亮女声', '柔和女声', '沉稳男声'])
    await voice.selectOption('steady')
    await page.getByLabel('候场语速').selectOption('fast')
    await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/speech/render')),
      click('试听声音'),
    ])
    await click('停止试听')
    await click('开始面试')
    await page.locator('.voice-settings summary').click()
    const inRoom = page.getByLabel('面试官音色')
    const rate = page.getByLabel('朗读语速')
    assert.equal(await inRoom.inputValue(), 'steady')
    assert.equal(await rate.inputValue(), 'fast')
    await click('试听音色')
    await click('停止试听')
    assert.equal(await page.evaluate(() => inputs.length), 0)
    assert.deepEqual(renders[0], renders[1])
    assert.equal(renders[1].text, '你好，咱们先从你最熟悉的项目聊起吧。')
    await click('开始语音面试')
    const speaking = () => page.getByText('朗读中，可插话', { exact: true }).waitFor({ timeout: 45000 })
    const stop = () => click('停止朗读，继续收听')
    await speaking()
    await stop()
    await click('慢速重听')
    await speaking()
    await stop()
    assert.equal(await rate.inputValue(), 'fast')
    await click('重听问题')
    await speaking()
    await stop()
    assert.deepEqual(renders.slice(2).map(r => [r.voice, r.speed]), [
      ['steady', 'fast'], ['steady', 'slow'], ['steady', 'fast'],
    ])
    await inRoom.selectOption('neural')
    await rate.selectOption('normal')
    await click('重听问题')
    await speaking()
    await stop()
    assert.equal(renders.at(-1).voice, 'neural')
    assert.equal(renders.at(-1).speed, 'normal')
    await click('退出语音面试')
    assert.equal(await page.evaluate(() => inputs.length === 1 && inputs[0].input.stream.getTracks().every(t => t.readyState === 'ended')), true)
    await page.evaluate(() => Promise.all(inputs.map(({ context }) => context.close())))
    await page.reload()
    await page.locator('.voice-settings summary').click()
    assert.equal(await inRoom.inputValue(), 'neural')
    assert.equal(await rate.inputValue(), 'normal')
    await click('结束面试')
    await click('确认结束')
    await page.locator('.finished').waitFor()
    assert.deepEqual(errors, [])
    console.log('PASS: three voice choices, identical previews, no preview capture, one slow replay, switch and reload')
  } finally {
    await browser.close()
  }
}
check().catch(error => { console.error(error); process.exitCode = 1 })

