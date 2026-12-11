import assert from 'node:assert/strict'
import test from 'node:test'
import { ReviewAudio, UtteranceAudio } from '../src/utteranceAudio.ts'

test('slices only the requested time window and rejects overwritten samples', async () => {
  const audio = new UtteranceAudio()
  audio.push(Float32Array.from([-1, 0, 0.5, 1]))
  const blob = audio.slice(1 / 16000, 4 / 16000)
  assert.deepEqual([...new Int16Array(await blob.arrayBuffer())], [0, 16384, 32767])
  audio.push(new Float32Array(20 * 16000))
  assert.equal(audio.slice(0, 0.1), undefined)
  assert.equal(audio.slice(24, 25), undefined)
})

test('review keeps consecutive accepted segments within the server limit', () => {
  const audio = new ReviewAudio()
  const part = new Blob([new Uint8Array(320000)])
  audio.append('甲', part)
  assert.deepEqual(audio.append('乙', part).segments, ['乙'])
  assert.deepEqual(audio.append('丙', new Blob([new Uint8Array(1600)])).segments, ['乙','丙'])
  assert.equal(audio.append('缺少声音'), undefined)
  assert.deepEqual(audio.append('丁', part).segments, ['丁'])
})
