import test from 'node:test';
import assert from 'node:assert/strict';
import { PLACE, plainDiff } from '../src/product/probeDiff.ts';

test('改动位置换成原文件的行号，不露出@@', () => {
  const lines = plainDiff('--- a/x.py\n+++ b/x.py\n@@ -10,5 +10,5 @@\n def f():\n-    a\n+    b\n@@ -30 +30 @@ def g():\n c', 97);
  assert.deepEqual(lines, ['第106行附近', ' def f():', '-    a', '+    b', '第126行附近', ' c']);
  assert.ok(PLACE.test(lines[0]) && !PLACE.test(' 第106行附近'));
  assert.deepEqual(plainDiff('def f():\n    pass'), ['def f():', '    pass'], '没有改动时原样显示');
  assert.deepEqual(plainDiff(''), ['']);
});
