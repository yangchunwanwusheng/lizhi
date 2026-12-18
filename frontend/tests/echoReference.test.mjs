import assert from 'node:assert/strict'
import test from 'node:test'
import { EchoReference } from '../src/echoReference.ts'

function signal(seed) {
  return Float32Array.from({ length: 1024 * 12 }, () => {
    seed = Math.imul(1664525, seed) + 1013904223 | 0
    return seed / 2 ** 34
  })
}

test('a non-aligned echo crossing capture blocks is removed without erasing double talk', () => {
  const ref = signal(3)
  const near = signal(8).map(x => x * .15)
  const echo = new EchoReference()
  let err = 0, power = 0
  for (let i = 0; i < ref.length; i += 1024) {
    const mic = near.slice(i, i+1024).map((x,j) => x + .55 * (ref[i+j-1073] ?? 0))
    const result = echo.clean(mic, ref.subarray(i, i+1024))
    if (i >= 2048) assert.equal(result.delay, 1073)
    result.samples.forEach((x,j) => { err += (x-near[i+j])**2; power += near[i+j]**2 })
  }
  assert.ok(err / power < .02)
})

test('silent and unrelated references leave candidate audio intact', () => {
  const near = signal(71).slice(0, 1024)
  const echo = new EchoReference()
  for (const ref of [new Float32Array(1024), signal(42).slice(0,1024)]) {
    assert.deepEqual(echo.clean(near, ref).samples, near)
  }
})

test('an additional delayed reflection does not become a new speaker', () => {
  const ref = signal(114)
  const echo = new EchoReference()
  let residual = 0, total = 0
  for (let i = 0; i < ref.length; i += 1024) {
    const mic = ref.slice(i, i + 1024).map((_, j) => .6 * (ref[i+j-311] ?? 0) + .23 * (ref[i+j-783] ?? 0))
    const out = echo.clean(mic, ref.subarray(i, i + 1024))
    out.samples.forEach((x,j) => { residual += x*x; total += mic[j]**2 })
  }
  assert.ok(residual / total < .005)
})
