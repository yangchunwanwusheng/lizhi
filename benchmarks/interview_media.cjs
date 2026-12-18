/* Usage: PLAYWRIGHT_MODULE, CHROME_PATH, VOICE_WAV and optionally STUDIO_URL.
   The wav must be a synthetic Chinese correction; the fake camera sends a test pattern. */
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')
const url = process.env.STUDIO_URL || 'http://127.0.0.1:5175'
const path = require('node:path')

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH,
    args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream',
      '--autoplay-policy=no-user-gesture-required', '--use-file-for-fake-audio-capture=' + process.env.VOICE_WAV] })
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 }, permissions: ['microphone', 'camera'] })
    await page.addInitScript(() => {
      window.speechMeasurements = []
      const synth = window.speechSynthesis
      const speak = synth.speak.bind(synth)
      const cancel = synth.cancel.bind(synth)
      synth.speak = utterance => {
        for (const kind of ['start', 'end', 'error']) utterance.addEventListener(kind, e => {
          window.speechMeasurements.push({ kind, ms: performance.now(), error: e.error })
        })
        return speak(utterance)
      }
      synth.cancel = () => {
        if (synth.speaking) window.speechMeasurements.push({ kind: 'cancelWhileSpeaking', ms: performance.now() })
        return cancel()
      }
    })
    page.on('pageerror', err => console.log(JSON.stringify({ pageError: err.message })))
    await page.goto(url)
    const setup = await page.evaluate(async () => {
      const { api, signIn } = await import('/src/api.ts')
      await signIn('demo')
      const mid = (await api.createMission({ title: 'Synthetic media', role_id: 'agent-app-dev', daily_minutes: 30 })).id
      const scan = await api.quickScan({ mission_id: mid, demo_preset: 'demo-agent-platform', resume_text: '工单重试，提交与入队。' })
      const session = await api.interviewSession(mid, { operation: 'start', expected_revision: 0, duration_minutes: 30 })
      sessionStorage.setItem('pp_interview_position', JSON.stringify({ mission: mid, index: 0, scan: scan.scan_id, open: true }))
      return { session: session.session_id, probes: scan.counterfactual_probes.length }
    })
    await page.reload()
    await page.getByRole('button', { name: '语音面试', exact: true }).click()
    await page.getByRole('checkbox', { name: '同时发送我的摄像头画面' }).check()
    await page.getByRole('button', { name: '开启视频面试与语音' }).click()
    await page.getByText('面试端已收到摄像头画面').waitFor({ timeout: 35000 })
    const media = await page.locator('video').evaluateAll(els => els.map(e => ({ label: e.ariaLabel, width: e.videoWidth,
      height: e.videoHeight, frames: e.getVideoPlaybackQuality().totalVideoFrames })))
    console.log(JSON.stringify({ setup, media, voices: await page.evaluate(() => speechSynthesis.getVoices().filter(v => v.lang.startsWith('zh')).map(v => v.name)) }))
    const box = page.locator('textarea').last()
    let previous = ''
    const samples = []
    for (let i = 0; i < 110; i++) {
      await page.waitForTimeout(500)
      const value = await box.inputValue()
      if (value && previous !== value) { previous = value; samples.push({ seconds: i / 2, value }) }
      if (await page.getByText('已按改口更新草稿', { exact: false }).count()) break
    }
    console.log(JSON.stringify({ samples, speech: await page.evaluate(() => window.speechMeasurements), alerts: await page.getByRole('alert').allTextContents() }))
    if (process.env.MEDIA_EVIDENCE_DIR) await page.screenshot({ path: path.join(process.env.MEDIA_EVIDENCE_DIR, '语音改口与视频.png') })
    const feeds = page.getByLabel('数字人面试官')
    for (const width of [1440, 390, 1440]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 960 })
      const container = width === 390 ? '.discussion' : '.video-host'
      await page.locator(container).getByLabel('数字人面试官').waitFor()
      if (width === 390) await feeds.scrollIntoViewIfNeeded()
      const priorFrames = await page.locator('video').evaluateAll(videos =>
        videos.map(video => video.getVideoPlaybackQuality().totalVideoFrames))
      await page.waitForFunction(previous => {
        const videos = [...document.querySelectorAll('video')]
        return videos.length === 2 && videos.every((video, i) => {
          const box = video.getBoundingClientRect()
          return box.top >= 0 && box.bottom <= innerHeight && box.width > 0 &&
            video.getVideoPlaybackQuality().totalVideoFrames > previous[i]
        })
      }, priorFrames, { timeout: 8000 })
      if (process.env.MEDIA_EVIDENCE_DIR) await page.screenshot({ path: path.join(process.env.MEDIA_EVIDENCE_DIR, '视频布局-' + width + '.png') })
      console.log(JSON.stringify({ event: 'videoLayout', width, frameAdvance: true }))
    }
    if (!media.every(m => m.frames > 0) || !samples.length) throw Error('未观察到双向视频或听写结果')
    await page.getByRole('button', { name: '关闭视频', exact: true }).click()
    if (await page.locator('video').count()) throw Error('视频仍在播放')
    await page.getByRole('button', { name: '退出语音面试' }).click()
    const discard = page.getByRole('button', { name: '丢弃' })
    if (await discard.count()) await discard.click()
    const review = page.waitForResponse(r => r.url().includes('/counterfactual/evaluate'), { timeout: 170000 })
    await box.press('Control+Enter')
    const response = await review
    if (!response.ok()) throw Error('评审失败 ' + response.status())
    const assessed = await response.json()
    if (assessed.engine !== 'openjiuwen' || !assessed.trace_id) throw Error('缺少工作流回执')
    await page.getByRole('button', { name: '用实战验证这轮回答' }).click()
    await page.locator('textarea').last().waitFor()
    await page.reload()
    const code = page.locator('textarea').last()
    await code.fill('def process_deliveries(records):\n    seen = {}\n    outcomes = []\n    effects = []\n    for job, req, value in records:\n        key = (job, req)\n        if key not in seen:\n            seen[key] = value\n            outcomes.append("accept")\n            effects.append([job, req, value])\n        elif seen[key] == value:\n            outcomes.append("replay")\n        else:\n            outcomes.append("conflict")\n    return [outcomes, effects]')
    const ran = page.waitForResponse(r => r.url().endsWith('/labs/run'))
    await page.getByRole('button', { name: '提交实战并回到面试' }).click()
    const attempt = await (await ran).json()
    const returned = page.getByText(/通过了5\/5项测试/).first()
    await returned.waitFor({ timeout: 12000 })
    console.log(JSON.stringify({ event: 'browser_return', passed: attempt.passed, tests: attempt.tests.length, question: await returned.innerText() }))
    if (process.env.MEDIA_EVIDENCE_DIR) await page.screenshot({ path: path.join(process.env.MEDIA_EVIDENCE_DIR, '实战回场追问.png') })
    const explain = page.waitForResponse(r => r.url().includes('/counterfactual/evaluate'), { timeout: 170000 })
    await box.fill('这五项测试只在一个进程中执行。重启后局部字典不会保留首次指纹，跨进程重试需要持久化组合键与处理结果。')
    await box.press('Control+Enter')
    const answered = await explain
    if (!answered.ok()) throw Error('回场回答评审失败 ' + answered.status())
    const receipt = await answered.json()
    console.log(JSON.stringify({ event: 'browser_after_return', model: receipt.model, sdk: receipt.sdk_version, trace: receipt.trace_id, evidence: receipt.evidence_ids, verdict: receipt.verdict }))
  } finally { await browser.close() }
}
main().catch(err => { console.error(err); process.exitCode = 1 })
