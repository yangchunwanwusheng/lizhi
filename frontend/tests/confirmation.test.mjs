import test from 'node:test'
import assert from 'node:assert/strict'
import { closedBeforeRequest, isReplyToConfirmation, playbackOpening } from '../src/voiceFloor.ts'

test('release the previous onset only when its final is known to precede the request', () => {
  assert.equal(closedBeforeRequest(.6, 1.8, 3.2), true)
  assert.equal(closedBeforeRequest(.6, 3.2, 3.2), false)
  assert.equal(closedBeforeRequest(.6, 3.8, 3.2), false)
  assert.equal(closedBeforeRequest(undefined, 1.8, 3.2), false)
  assert.equal(closedBeforeRequest(2.1, 1.8, 3.2), false)
})

test('only four poses are emitted for the playback channel including silent gaps', () => {
  assert.equal(playbackOpening(new Float32Array()), 0)
  for (const [amplitude, expected] of [[0, 0], [.01, 1], [.08, 2], [.2, 3]]) {
    assert.equal(playbackOpening(new Float32Array([amplitude, -amplitude])), expected)
  }
})

test('the same acknowledgement yields only after an actual confirmation request', () => {
  for (const text of ['对', '是的。', '没错', '对，对']) {
    assert.equal(isReplyToConfirmation(text, 2.5, undefined), false)
    assert.equal(isReplyToConfirmation(text, 2.5, 2.1), true)
    assert.equal(isReplyToConfirmation(text, 2.5, 2.8), false)
  }
})

test('a delayed final and an ambiguous sound cannot confirm an interpretation', () => {
  assert.equal(isReplyToConfirmation('对', 2.0, 2.1), false)
  assert.equal(isReplyToConfirmation('对', undefined, 2.1), false)
  for (const text of ['嗯', '哦', '您继续说', '我在听', '对但是上界不包含', '是这个意思吗']) {
    assert.equal(isReplyToConfirmation(text, 2.5, 2.1), false)
  }
})
