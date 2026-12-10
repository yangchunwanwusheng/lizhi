import test from 'node:test'
import assert from 'node:assert/strict'
import { awaitingCorrection, reviseSpokenDraft } from '../src/voiceRevision.ts'

const cases = [
  ['inline', '', ['我负责调用方。每次换键。更正一下，重试复用同一把键'], '我负责调用方。\n重试复用同一把键'],
  ['across finals', '先读源码。每次换键。', ['上一句改为', '重试复用同一把键'], '先读源码。\n重试复用同一把键'],
  ['only latest segment', '先读源码\n数据库会撤销队列', ['我说错了，不会撤销'], '先读源码\n不会撤销'],
  ['quoted cue', '第一步', ['例如用户说“更正一下”'], '第一步\n例如用户说“更正一下”'],
  ['negation', '保留原话', ['不是我说错了，是题干假设错了'], '保留原话\n不是我说错了，是题干假设错了'],
  ['ordinary turn', '', ['第一次已经写入', '第二次收到旧结果'], '第一次已经写入\n第二次收到旧结果'],
]
for (const [name, initial, segments, expected] of cases) {
  test(name, () => assert.equal(segments.reduce((d, v) => reviseSpokenDraft(d, v).text, initial), expected))
}
test('unfinished correction blocks submission', () => assert.equal(awaitingCorrection('成功\n我说错了。'), true))
