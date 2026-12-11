// node --experimental-strip-types benchmarks/human_voice/voice-replay.mjs EVIDENCE_DIR
import fs from 'node:fs'
import path from 'node:path'
import { VoiceFloor, uncertainWords } from '../../frontend/src/voiceFloor.ts'

const root = process.argv[2]
const read = name => fs.readFileSync(path.join(root, name), 'utf8')
const write = (name, rows) => fs.writeFileSync(path.join(root, name),
  rows.map(r => JSON.stringify(r)).join('\n') + '\n', { flag: 'wx' })
const clips = JSON.parse(read('clips.json'))
const asr = new Map(read('asr.jsonl').trim().split('\n').map(l => { const r = JSON.parse(l); return [r.id, r] }))
const decisions = []
const packets = []

function pcmCrossings(file) {
  const wav = fs.readFileSync(file)
  const offset = wav.indexOf(Buffer.from('data')) + 8
  const output = []
  for (let start = offset; start < wav.length; start += 2048) {
    let changes = 0
    const end = Math.min(start + 2048, wav.length)
    for (let i = start + 2; i < end; i += 2)
      changes += Number((wav.readInt16LE(i) < 0) !== (wav.readInt16LE(i - 2) < 0))
    output.push(changes / ((end - start) / 2))
  }
  return output
}

function baselineAck(value) {
  return /^(嗯+|啊+|哦+|呃+|好+|对+|是的|好的|对+我在听)$/.test(value) ||
    (value.length >= 2 && '对对我在听'.startsWith(value))
}
for (const clip of clips) {
  const r = asr.get(clip.id)
  if (clip.kind !== 'overlap') {
    const words = uncertainWords(r.words)
    packets.push({ id: clip.id, stages: { before: {
      question: clip.question, answer: r.text, history: words.length ? ['语音听写低置信片段：' + JSON.stringify(words)] : [],
      evidence: [{ id: 'conversation', path: '本轮口头表达', source_type: 'self_declared', excerpt: '本轮只有候选人口述，未提交独立材料。' }],
    } } })
    continue
  }
  const floor = new VoiceFloor()
  const priorFloor = new VoiceFloor()
  // Older decodes did not store crossings. Both paths read the same mono int16 PCM.
  const crossings = r.crossings ?? pcmCrossings(path.join(root, 'wav', clip.id + '-mic.wav'))
  const at = { b27: null, b28: null, energy384: null, energy640: null, current: null }
  let ack = false, voicedMs = 0, quietMs = 0, pos = 0
  const cutoff = 1000 * (clip.other_end - Math.max(0, clip.start - 0.35))
  const mark = (arm, ms) => { if (at[arm] === null) at[arm] = ms }
  for (let i = 0; i < r.rms.length; i++) {
    const ms = (i + 1) * 64
    if (ms >= cutoff) break
    if (r.rms[i] >= 0.018) { voicedMs += 64; quietMs = 0 } else if ((quietMs += 64) > 160) voicedMs = 0
    if (voicedMs >= 384) mark('energy384', ms)
    if (voicedMs >= 640) mark('energy640', ms)
    if (priorFloor.audio(r.rms[i], 64, 0)) mark('b28', ms)
    if (floor.audio(r.rms[i], 64, crossings[i])) mark('current', ms)
    while (pos < r.events.length && r.events[pos][0] <= ms) {
      const [t, text, final] = r.events[pos++]
      const s = text.replace(/[\s，。！？、,.!?]/g, '')
      ack ||= baselineAck(s)
      if (s === '等等' || (ack ? s.length >= 8 || /^(打断一下|我想补充|我有问题)/.test(s) : s.length >= 3 && !baselineAck(s))) mark('b27', t)
      if (s === '等等' || priorFloor.text(s)) mark('b28', t)
      if (s === '等等' || floor.text(s)) mark('current', t)
      if (final) { ack = false; floor.reset(); priorFloor.reset() }
    }
  }
  decisions.push({ id: clip.id, split: clip.split, goal: clip.goal, cutoff, at })
}
write(process.argv[3] ?? 'floor.jsonl', decisions)
if (!process.argv[3]) write('voice-packets.jsonl', packets)
