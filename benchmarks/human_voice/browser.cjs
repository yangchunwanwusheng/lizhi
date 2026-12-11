// Replay an actual microphone clip through the Vue editor and the opt-in, hosted second listen.
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')
const fs = require('node:fs/promises')
async function test() {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH,
    args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', '--autoplay-policy=no-user-gesture-required',
      '--use-file-for-fake-audio-capture=' + process.env.VOICE_WAV] })
  try {
    const page = await browser.newPage({ permissions: ['microphone'] })
    const uploads = []
    await page.addInitScript(() => {
      const original = window.fetch
      window.fetch = async function(input, options) {
        if (String(input).endsWith('/speech/relisten') && options?.body instanceof Blob) {
          window.uploadedClip = Array.from(new Uint8Array(await options.body.arrayBuffer()))
        }
        return original.call(this, input, options)
      }
    })
    page.on('request', r => { if (r.url().endsWith('/speech/relisten')) uploads.push(r.method()) })
    await page.goto(process.env.STUDIO_URL)
    await page.evaluate(async () => {
      const { api, signIn } = await import('/src/api.ts')
      await signIn('demo')
      const id = (await api.createMission({ title: '中文复听验收', role_id: 'agent-app-dev', daily_minutes: 30 })).id
      const scan = await api.quickScan({ mission_id: id, demo_preset: 'demo-agent-platform', resume_text: '工单应用开发。' })
      await api.interviewSession(id, { operation: 'start', expected_revision: 0, duration_minutes: 30 })
      sessionStorage.setItem('pp_interview_position', JSON.stringify({ mission: id, index: 0, scan: scan.scan_id, open: true }))
    })
    await page.reload()
    await page.getByRole('button', { name: '语音面试', exact: true }).click()
    await page.getByRole('button', { name: '开始语音面试' }).click()
    const send = page.getByRole('button', { name: /发送(?:上段录音|最近\d+段回答)到项目服务复听/ })
    await send.waitFor({ timeout: 75000 })
    const box = page.locator('textarea').last()
    if (process.env.WAIT_FOR_HEARD) {
      await page.waitForFunction(fragment => [...document.querySelectorAll('textarea')].at(-1)?.value.includes(fragment),
        process.env.WAIT_FOR_HEARD, { timeout: 65000 })
    }
    const before = await box.inputValue()
    if (uploads.length) throw Error('audio sent before confirmation')
    await send.click()
    await page.getByRole('button', { name: '采用这段文稿' }).click({ timeout: 30000 })
    const after = await box.inputValue()
    const pcm = await page.evaluate(() => window.uploadedClip)
    if (process.env.CAPTURE_PCM && pcm) await fs.writeFile(process.env.CAPTURE_PCM, Buffer.from(pcm), { flag: 'wx' })
    await fs.writeFile(process.env.CAPTURE_OUT, JSON.stringify({ before, after, uploads, autoUploads: 0 }, null, 2), { flag: 'wx' })
    const expected = (process.env.EXPECT_WORDS || 'python,c加加|c\\+\\+').split(',')
    if (!expected.every(word => new RegExp(word, 'i').test(after)) || uploads.length !== 1) throw Error(JSON.stringify({ before, after, uploads }))
  } finally { await browser.close() }
}
test().catch(e => { console.error(e); process.exitCode = 1 })
