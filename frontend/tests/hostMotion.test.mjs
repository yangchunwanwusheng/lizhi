import test from 'node:test'
import assert from 'node:assert/strict'
import { HostMotion } from '../src/interviewer/motion.ts'

test('a real viseme takes precedence over the energy fallback and stops at the turn boundary', () => {
  const host = new HostMotion()
  const sample = {
    state: 'speaking', opening: 3, reducedMotion: false,
    visemes: { viseme_PP: 1, viseme_aa: 0, jawOpen: 1 },
  }
  host.update(1, .05, sample)
  assert.ok(host.weights.viseme_PP > .7)
  assert.equal(host.weights.jawOpen, 0)
  host.update(1.04, .04, { ...sample, visemes: undefined })
  assert.equal(host.weights.viseme_PP, 0)
  assert.ok(host.weights.jawOpen > .2)
  for (const state of ['yielding', 'listening', 'considering']) {
    host.update(1.08, .04, { ...sample, state })
    assert.equal(host.weights.viseme_PP, 0)
    assert.equal(host.weights.jawOpen, 0)
  }
})

test('resting eyes blink together, then the gaze shifts while reviewing an answer', () => {
  const host = new HostMotion()
  host.update(2.8, .05, { state: 'listening', reducedMotion: false })
  assert.ok(host.weights.eyeBlinkLeft > .95)
  assert.equal(host.weights.eyeBlinkLeft, host.weights.eyeBlinkRight)
  host.update(3, .05, { state: 'considering', reducedMotion: false })
  assert.equal(host.weights.eyeBlinkLeft, 0)
  assert.ok(host.gazeX < -.03 && host.gazeY > .06)
})

test('reduced motion suppresses head and gaze animation while retaining mouth cues', () => {
  const host = new HostMotion()
  for (const state of ['listening', 'yielding', 'considering', 'speaking']) {
    for (let i=0; i<100; i++) {
      host.update(i / 24, 1/24, { state, opening: 2, reducedMotion: true })
      for (const key of ['yaw', 'pitch', 'roll', 'breath', 'gazeX', 'gazeY']) {
        assert.ok(Math.abs(host[key]) < .0001)
      }
      if (state === 'speaking') assert.ok(host.weights.jawOpen > 0)
    }
  }
})

test('a local end-of-phrase cue creates a brief, throttled listening nod only', () => {
  const host = new HostMotion()
  const control = new HostMotion()
  const update = (i, cue, state='listening') => {
    const input = {state, reducedMotion:false, listeningCue:cue}
    host.update(i/30, 1/30, input)
    control.update(i/30, 1/30, {...input, listeningCue:0})
  }
  update(0, 0)
  for (let i=1; i<=14; i++) update(i, 1)
  assert.ok(host.pitch - control.pitch > .04)
  assert.equal(host.weights.jawOpen, 0)
  for (let i=15; i<=77; i++) update(i, 2)
  assert.ok(Math.abs(host.pitch - control.pitch) < .001)
  for (let i=78; i<=143; i++) update(i, i, 'speaking')
  assert.ok(Math.abs(host.pitch - control.pitch) < .001)
})
