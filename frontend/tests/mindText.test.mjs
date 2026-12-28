import test from 'node:test';
import assert from 'node:assert/strict';
import { alignedTitle, dueText, sharedSteps, speakable, sides, tally } from '../src/product/mindText.ts';

test('the summary counts only answers that matched', () => {
  const rows = Array.from({ length: 3 }, () => ({ matched: true }));
  assert.equal(alignedTitle(rows), '问到的3题，你都没看错');
  assert.equal(alignedTitle([...rows, { matched: false }]), '问到的4题，你答对了3题');
});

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
    mark({ line: 7, fact: '满足条件时直接报错' }), mark({ line: 7, family: 'negate', fact: 'x成立时才走这里' }),
    mark({ line: 7, family: 'count', fact: '这里写的是`n - 1`' }), mark({ line: 8, family: 'negate', fact: 'y成立时才走这里' }),
    mark({ line: 7, family: 'count', fact: '总共执行`n`次' }),
  ];
  assert.deepEqual(speakable(rows).map((r) => r.fact), ['满足条件时直接报错', '总共执行`n`次', 'y成立时才走这里']);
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

const row = (kind, text) => ({ kind, text });

test('两版代码并排时行数一致，少的一边写明没有这一行', () => {
  const pair = sides([row('same', '    a = 1'), row('same', '    b = 2'), row('real', '    if not items:'), row('real', '        raise ValueError'), row('same', '    c = 3'), row('same', '    d = 4')]);
  assert.equal(pair.mine.length, pair.real.length);
  assert.deepEqual(pair.real.map((l) => l.text), ['b = 2', 'if not items:', '    raise ValueError', 'c = 3']);
  assert.deepEqual(pair.mine.map((l) => l.hint), [undefined, 'absent', 'pad', undefined]);
  assert.deepEqual(pair.real.filter((l) => l.hot).length, 2);
});

test('只是换了先后的行，不说成没有这一行', () => {
  const pair = sides([row('mine', '  save()'), row('same', '  send()'), row('real', '  save()')]);
  assert.deepEqual(pair.mine.map((l) => l.text), ['save()', 'send()', '']);
  assert.deepEqual(pair.real.map((l) => l.text), ['', 'send()', 'save()']);
  assert.ok([...pair.mine, ...pair.real].every((l) => l.hint !== 'absent'));
});

test('没解决的按来源分开数，今天该再验的单独数，解决了的不算', () => {
  const item = (kind, state, due = false) => ({ kind, state, due });
  assert.deepEqual(
    tally([item('code', 'open', true), item('code', 'practising'), item('claim', 'open'), item('retell', 'held'), item('code', 'archived', true)]),
    { code: 2, claim: 1, retell: 0, all: 3, due: 1 },
  );
  assert.deepEqual(tally([]), { code: 0, claim: 0, retell: 0, all: 0, due: 0 });
});
