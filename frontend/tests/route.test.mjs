import test from 'node:test';
import assert from 'node:assert/strict';
import { format, isFind, parse } from '../src/product/route.ts';

const one = 'a'.repeat(32), two = 'b'.repeat(32);

test('收进找错位之后，旧网址还是打开原来那一页', () => {
  for (const [hash, page, ids] of [
    ['#/mind', 'mind', []], ['#/mind/' + one, 'mind', [one]],
    ['#/duel', 'duel', []], ['#/duel/' + one + '/' + two, 'duel', [one, two]],
    ['#/echo', 'echo', []], ['#/echo/' + one, 'echo', [one]],
    ['#/history', 'history', []], ['#/case/' + one, 'case', [one]], ['#/report/' + one + '/' + two, 'report', [one, two]],
  ]) {
    assert.deepEqual(parse(hash), { page, ids });
    assert.equal(format(page, ...ids), hash);
  }
});

test('总览和错位清单各有网址，五页都算在找错位里', () => {
  assert.deepEqual(parse('#/find'), { page: 'find', ids: [] });
  assert.deepEqual(parse('#/gaps'), { page: 'gaps', ids: [] });
  for (const page of ['find', 'mind', 'duel', 'echo', 'gaps']) assert.ok(isFind(page), page);
  for (const page of ['prepare', 'practice', 'history', 'room', 'report', 'workbench']) assert.ok(!isFind(page), page);
});

test('认不出的网址回到面试准备', () => assert.deepEqual(parse('#/nowhere/' + one), { page: 'prepare', ids: [] }));
