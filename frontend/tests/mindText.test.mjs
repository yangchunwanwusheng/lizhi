import test from 'node:test';
import assert from 'node:assert/strict';
import { dueText, sharedSteps, speakable } from '../src/product/mindText.ts';

const mark = (over) => ({ line: 1, family: 'guard_drop', family_name: '', belief: '', fact: '', state: 'ruled_out', proof: [0], ...over });

test('only proven facts are offered as safe to say, in code order and without repeats', () => {
  const rows = [
    mark({ line: 9, fact: '只接住超时' }), mark({ line: 3, fact: '总共执行三次' }), mark({ line: 3, fact: '总共执行三次' }),
    mark({ line: 5, fact: '还没验证', state: 'open', proof: [] }), mark({ line: 6, fact: '被怀疑', state: 'suspected' }),
  ];
  assert.deepEqual(speakable(rows).map((r) => r.fact), ['总共执行三次', '只接住超时']);
});

test('a bare condition is dropped when the same line has a fuller statement', () => {
  const rows = [
    mark({ line: 7, fact: '满足条件时直接报错' }), mark({ line: 7, family: 'negate', fact: '判断条件是x' }),
    mark({ line: 7, family: 'count', fact: '这里写的是`n - 1`' }), mark({ line: 8, family: 'negate', fact: '判断条件是y' }),
    mark({ line: 7, family: 'count', fact: '总共执行`n`次' }),
  ];
  assert.deepEqual(speakable(rows).map((r) => r.fact), ['满足条件时直接报错', '总共执行`n`次', '判断条件是y']);
});

test('only the common opening of every option is dimmed', () => {
  const option = (...steps) => ({ head: '', kind: 'return', steps });
  assert.equal(sharedSteps([option('a', 'b', 'c'), option('a', 'b'), option('a', 'b', 'd')]), 2);
  assert.equal(sharedSteps([option('a'), option('b')]), 0);
  assert.equal(sharedSteps([option('a', 'b')]), 0);
});

test('due dates read as days in Beijing time', () => {
  const now = new Date('2026-12-22T15:30:00Z'); // 北京时间23:30
  const gap = (over) => ({ state: 'practising', due: false, due_at: '2026-12-22T16:00:00Z', ...over });
  assert.equal(dueText(gap(), now), '明天再验');
  assert.equal(dueText(gap({ due_at: '2026-12-25T16:00:00Z' }), now), '4天后再验');
  assert.equal(dueText(gap({ due: true }), now), '今天该再验一次');
  assert.match(dueText(gap({ state: 'held' }), now), /没再看错/);
});
