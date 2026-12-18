import test from 'node:test'
import assert from 'node:assert/strict'
import { diffRows } from '../src/codeLines.ts'

test('line numbers use the source excerpt offset and restart at each hunk', () => {
  const rows = diffRows('--- a/x.py\n+++ b/x.py\n@@ -1,3 +1,2 @@\n line\n-x\n-y\n+z\n@@ -13 +12 @@\n result\n', 143)
  assert.deepEqual(rows.map(r => [r.before, r.after]), [
    [undefined, undefined], [undefined, undefined], [undefined, undefined],
    [143, 143], [144, undefined], [145, undefined], [undefined, 144],
    [undefined, undefined], [155, 154],
  ])
})

test('operators and no-newline markers are not mistaken for file headers or code', () => {
  const rows = diffRows('@@ -0,0 +1,2 @@\r\n+++value\r\n\\ No newline at end of file\r\n+done', 10)
  assert.deepEqual(rows[1], { kind: 'add', code: '++value', after: 10 })
  assert.equal(rows[2].kind, 'meta')
  assert.equal(rows[3].after, 11)
})
