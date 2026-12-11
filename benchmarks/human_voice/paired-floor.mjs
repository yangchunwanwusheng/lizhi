// Replay gated microphone frames only while the original interviewer still holds the floor.
import fs from 'node:fs'
import { resolve, join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { VoiceFloor } from '../../frontend/src/voiceFloor.ts'

const [directory, previousFile, output] = process.argv.slice(2)
const { VoiceFloor: Previous } = await import(pathToFileURL(resolve(previousFile)))
const clips = JSON.parse(fs.readFileSync(join(directory, 'clips.json'), 'utf8'))
const decodes = new Map(fs.readFileSync(join(directory, 'decode.jsonl'), 'utf8').trim().split('\n')
  .map(line => { const item = JSON.parse(line); return [item.id, item] }))
const results = clips.map(clip => {
  const r = decodes.get(clip.id)
  if (!r) throw Error('Missing microphone stream for '+clip.id)
  const policies = { previous: new Previous(), current: new VoiceFloor(), wordsOnly: new VoiceFloor() }
  const at = { previous: null, current: null, wordsOnly: null, energy384: null, energy640: null }
  const mark = (arm, ms) => { at[arm] ??= ms - clip.on_ms }
  let pos = 0, voiced = 0, quiet = 0
  for (let i = 0; i < r.rms.length; i++) {
    const ms = (i + 1) * 64
    if (ms >= clip.cutoff_ms) break
    if (r.rms[i] >= .018) { voiced += 64; quiet = 0 } else if ((quiet += 64) > 160) voiced = 0
    if (voiced >= 384) mark('energy384', ms)
    if (voiced >= 640) mark('energy640', ms)
    for (const arm of ['previous', 'current']) {
      if (policies[arm].audio(r.rms[i], 64, r.crossings[i])) mark(arm, ms)
    }
    while (pos < r.events.length && r.events[pos][0] <= ms) {
      const [t, text, final] = r.events[pos++]
      for (const [arm, policy] of Object.entries(policies)) {
        if (text.replace(/\s/g,'') === '等等' || policy.text(text)) mark(arm, t)
        if (final) policy.reset()
      }
    }
  }
  return { ...clip, delay_ms: at }
})
fs.writeFileSync(output, results.map(r => JSON.stringify(r)).join('\n')+'\n', {flag:'wx'})
