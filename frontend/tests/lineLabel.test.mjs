import test from 'node:test'
import assert from 'node:assert/strict'
import { lineLabel } from '../src/product/lineLabel.ts'

test('缺行号时为空，不出现第–行', () => {
  assert.equal(lineLabel(undefined, undefined), '')
  assert.equal(lineLabel(null, 9), '')
  assert.equal(lineLabel(3, null), '第3行')
  assert.equal(lineLabel(3, 3), '第3行')
  assert.equal(lineLabel(3, 8), '第3–8行')
})
