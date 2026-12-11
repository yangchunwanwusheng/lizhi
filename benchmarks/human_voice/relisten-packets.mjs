import fs from 'node:fs'
import path from 'node:path'
import { reviseSpokenDraft } from '../../frontend/src/voiceRevision.ts'

const root = process.argv[2]
const rows = (dir, file) => fs.readFileSync(path.join(dir, file), 'utf8').trim().split('\n').map(line => JSON.parse(line))
const output = []
for (const dir of [root, path.join(root, 'reserve')]) {
  const clips = new Map(rows(dir, 'relisten-api.jsonl').map(r => [r.id, r]))
  for (const packet of rows(dir, 'voice-packets.jsonl')) {
    const r = clips.get(packet.id)
    if (r.replacement) {
      packet.stages.before.answer = [...r.segments.slice(0, -1), r.replacement]
        .reduce((draft, segment) => reviseSpokenDraft(draft, segment).text, '')
      packet.stages.before.history = []
    }
    output.push(JSON.stringify(packet))
  }
}
fs.writeFileSync(path.join(root, 'all-deployed-packets.jsonl'), output.join('\n')+'\n', {flag:'wx'})
