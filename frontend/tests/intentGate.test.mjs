import test from 'node:test'
import assert from 'node:assert/strict'
import { IntentGate, floorProbability } from '../src/intentGate.ts'

test('uses negative and floor-take within a single frame, never across frames', () => {
  const scores = [0,0,.4,.1,.5, .1,.1,.1,.6,.1]
  assert.equal(floorProbability(scores), .7)
})

test('two consecutive high scores are required, and a new playback forgets previous scores', () => {
  const gate = new IntentGate()
  assert.equal(gate.push(.91), false)
  assert.equal(gate.push(.84), false)
  assert.equal(gate.push(.85), false)
  assert.equal(gate.push(.88), true)
  assert.equal(new IntentGate().push(.98), false)
})
