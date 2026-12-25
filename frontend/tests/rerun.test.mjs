// 再跑一遍：回放里能换的几种情形和后端一致，第一种就是他当时那种；复盘里的一句能找回当时那种情形。
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { CASES, placeOf } from '../src/product/rerun.ts';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

test('几种情形和后端收的一样，第一种就是录像里那种', () => {
  const source = read('../../backend/proofpilot/domain/sample_rerun.py');
  assert.deepEqual(CASES.map((c) => c.id), [...source.matchAll(/^ {4}"(\w+)": \("/gm)].map((m) => m[1]));
  const [check] = JSON.parse(read('../src/product/sampleInterview.json')).sessions[0].checks;
  assert.equal(check.entry, 'fetch_order');
  assert.ok(check.quote && check.when.includes('client.get每次都抛出ConnectionError'));
});

test('按情形的文字找回编号，对不上就不猜', () => {
  const parts = [{ id: 's1' }, { id: 's2', proof: [{ scenario: 4, conditions: ['`tries`是`1`'] }, { scenario: 9, conditions: ['`tries`是`0`。', '`client.get`每次都抛出`ConnectionError`'] }] }];
  const when = ['tries是0', 'client.get每次都抛出ConnectionError'];
  assert.equal(placeOf({ part_id: 's2', when }, parts), 9);
  assert.equal(placeOf({ part_id: 's1', when }, parts), undefined);
  assert.equal(placeOf({ part_id: 's2', when: ['tries是2'] }, parts), undefined);
  assert.equal(placeOf({ when }, parts), undefined);
});
