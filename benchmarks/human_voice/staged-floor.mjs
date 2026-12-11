// Replays completed microphone blocks and ASR callbacks before the annotated deadline.
import fs from 'node:fs'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { isAcknowledgement, matchesPlayback, VoiceFloor } from '../../frontend/src/voiceFloor.ts'

const [dir, baselineFile, sileroFile, output, renderedFile] = process.argv.slice(2)
const { VoiceFloor: Previous } = await import(pathToFileURL(resolve(baselineFile)))
const read = path => fs.readFileSync(path, 'utf8').trim()
const clips = JSON.parse(read(join(dir, 'clips.json')))
const decoded = new Map(read(join(dir, 'decode.jsonl')).split('\n').map(line => {
  const item = JSON.parse(line)
  return [item.id, item]
}))
const vad = new Map(JSON.parse(read(sileroFile)).map(item => [item.id, item.probabilities]))
const rendered = new Map(renderedFile ? read(renderedFile).split('\n').map(line => {
  const { id, events } = JSON.parse(line)
  return [id, events]
}) : [])
const rows = []
for (const clip of clips) {
  const { rms, crossings, events } = decoded.get(clip.id)
  const probabilities = vad.get(clip.id)
  const farEvents = rendered.get(clip.id) ?? []
  if (renderedFile && !rendered.has(clip.id)) throw Error('Missing playback track for ' + clip.id)
  let farIndex = 0, spoken = '', completed = ''
  if (!probabilities) throw Error('Missing Silero output for ' + clip.id)
  const old = new Previous(), current = new VoiceFloor(), lexicon = new VoiceFloor()
  const stages = { annotated_onset: clip.on_ms, annotated_deadline: clip.cutoff_ms }
  const delay = { current: null, previous: null, silero384: null, silero640: null, words: null }
  const log = (key, ms) => { stages[key] ??= ms }
  const stop = (arm, ms) => { delay[arm] ??= ms - clip.on_ms }
  let index = 0, voiced = 0, quiet = 0, ack = false
  for (let ms = 32; ms < clip.cutoff_ms; ms += 32) {
    if (ms % 64 === 0 && ms / 64 <= rms.length) {
      const i = ms / 64 - 1, level = rms[i], z = crossings[i]
      if (level >= .005) log('first_signal', ms)
      if (level >= .018) log('first_legacy_level', ms)
      lexicon.audio(level, 64, z)
      if (old.audio(level, 64, z)) stop('previous', ms)
      if (current.audio(level, 64, z) && delay.current === null) {
        stop('current', ms); stages.trigger = current.decision
      }
    }
    while (index < events.length && events[index][0] <= ms) {
      const [t, text, final] = events[index++]
      while (farIndex < farEvents.length && farEvents[farIndex][0] <= t) {
        const [, partial, ended] = farEvents[farIndex++]
        spoken = (completed + partial).slice(-48)
        if (ended) completed = spoken
      }
      log('first_text', t)
      if (matchesPlayback(text, spoken)) log('first_playback_match', t)
      ack = isAcknowledgement(text)
      if (ack) log('first_ack', t)
      if (old.text(text)) stop('previous', t)
      if (current.text(text, spoken) && delay.current === null) {
        stop('current', t); stages.trigger = 'words'
      }
      if (lexicon.text(text, spoken)) {
        for (const arm of ['words','silero384','silero640']) stop(arm, t)
      }
      if (final) { old.reset(); current.reset(); lexicon.reset(); ack = false }
    }
    const prob = probabilities[ms / 32 - 1]
    if (prob === undefined) continue
    if (prob >= .5) { voiced += 32; quiet = 0; log('first_silero_voice', ms) }
    else if ((quiet += 32) > 160) { voiced = 0; ack = false }
    if (!ack && voiced >= 384) stop('silero384', ms)
    if (!ack && voiced >= 640) stop('silero640', ms)
  }
  if (delay.current !== null) stages.stop_requested = clip.on_ms + delay.current
  rows.push({ ...clip, delay_ms: delay, stages })
}
fs.writeFileSync(output, rows.map(x => JSON.stringify(x)).join('\n')+'\n', { flag: 'wx' })
