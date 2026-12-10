/* Capture one synthetic WAV via Chromium's microphone and the actual Vite application's ASR and draft editor. */
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')
const fs = require('node:fs/promises')
async function capture() {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH,
    args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', '--autoplay-policy=no-user-gesture-required',
      '--use-file-for-fake-audio-capture=' + process.env.VOICE_WAV],
  })
  try {
    const page = await browser.newPage({ permissions: ['microphone'] })
    await page.goto(process.env.STUDIO_URL, { waitUntil: 'domcontentloaded' })
    const data = await page.evaluate(async duration => {
      const { openLocalVoice } = await import('/src/localVoice.ts')
      const { reviseSpokenDraft } = await import('/src/voiceRevision.ts')
      const controller = new AbortController()
      const finals = []
      const errors = []
      let text = ''
      const close = await openLocalVoice({
        onText(segment, final) {
          if (final) { finals.push(segment); text = reviseSpokenDraft(text, segment).text }
        },
        onError(message) { errors.push(message) },
      }, controller.signal)
      try { await new Promise(resolve => setTimeout(resolve, duration)) }
      finally { controller.abort(); if (typeof close === 'function') close() }
      return { finals, text, errors }
    }, Number(process.env.VOICE_MS))
    await fs.writeFile(process.env.CAPTURE_OUT, JSON.stringify(data, null, 2), { flag: 'wx' })
    if (!data.finals.length || data.errors.length) throw Error('browser ASR did not produce a usable final')
  } finally { await browser.close() }
}
capture().catch(e => { console.error(e); process.exitCode = 1 })
