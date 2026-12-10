import fs from 'node:fs'
import { suggestVoiceTerms } from '../../frontend/src/voiceTerms.ts'
import { reviseSpokenDraft } from '../../frontend/src/voiceRevision.ts'

const [casesFile, speechFile, out] = process.argv.slice(2)
const cases = fs.readFileSync(casesFile, 'utf8').trim().split('\n').map(line => JSON.parse(line))
const speech = JSON.parse(fs.readFileSync(speechFile, 'utf8'))
const norm = s => s.toLowerCase().replace(/[^\p{Letter}\p{Number}]/gu, '')
function distance(a, b) {
  let last = Array.from({ length: b.length + 1 }, (_, i) => i)
  for (let i = 0; i < a.length; i++) {
    const row = [i + 1]
    for (let j = 0; j < b.length; j++) {
      row.push(Math.min(last[j+1] + 1, row[j] + 1, last[j] + Number(a[i] !== b[j])))
    }
    last = row
  }
  return last[b.length]
}
const rows = []
for (const c of cases) {
  const recorded = speech[c.id]
  if (!recorded) continue
  const draft = recorded.segments.reduce((s, segment) => reviseSpokenDraft(s, segment).text, '')
  const reference = norm(c.before.answer)
  const errors = distance(norm(draft), reference)
  const choices = suggestVoiceTerms(draft, c.before.question).map(item => {
    const edited = draft.slice(0,item.start) + item.term + draft.slice(item.start + item.heard.length)
    return {...item, errorReduction: errors - distance(norm(edited), reference)}
  })
  rows.push({ id:c.id, waveform: recorded.audio_sha256, chars: reference.length, errors, choices })
}
fs.writeFileSync(out, JSON.stringify(rows,null,2), { flag:'wx' })
const distinct = [...new Map(rows.map(r=>[r.waveform,r])).values()]
const suggestions = distinct.flatMap(r=>r.choices)
console.log(JSON.stringify({cases:rows.length, utterances:distinct.length, chars:distinct.reduce((s,r)=>s+r.chars,0),
  errors:distinct.reduce((s,r)=>s+r.errors,0), suggestions:suggestions.length, helpful:suggestions.filter(c=>c.errorReduction>0).length,
  harmful:suggestions.filter(c=>c.errorReduction<0).length, neutral:suggestions.filter(c=>!c.errorReduction).length}))
