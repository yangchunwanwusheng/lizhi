import assert from 'node:assert/strict'
import test from 'node:test'
import { UtteranceAudio } from '../src/utteranceAudio.ts'

test('slices only the requested time window and rejects overwritten samples', async () => {
  const audio = new UtteranceAudio()
  audio.push(Float32Array.from([-1, 0, 0.5, 1]))
  const blob = audio.slice(1 / 16000, 4 / 16000)
  assert.deepEqual([...new Int16Array(await blob.arrayBuffer())], [0, 16384, 32767])
  audio.push(new Float32Array(20 * 16000))
  assert.equal(audio.slice(0, 0.1), undefined)
  assert.equal(audio.slice(24, 25), undefined)
})
