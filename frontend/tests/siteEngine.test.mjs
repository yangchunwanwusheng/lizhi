/** 试看页自己挑题、自己判断。拿真实后端随机答过的几百遍逐题核对，每一步页面拿到的内容都要一样。 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createServer } from '../src/site/server.ts';

const read = (path) => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
const samples = read('../src/site/samples.json'), rounds = read('./site-rounds.json');
const decks = Object.fromEntries(samples.map(({ name }) => [name, read('../src/site/decks/' + name + '.json')]));

/** 写法和scripts/export_site.py里的digest一致。 */
const sorted = (x) => (Array.isArray(x) ? x.map(sorted) : x && typeof x === 'object' ? Object.fromEntries(Object.keys(x).sort().map((k) => [k, sorted(x[k])])) : x);
const digest = (x) => createHash('sha256').update(JSON.stringify(sorted(x))).digest('hex').slice(0, 12);

async function replay({ name, mode, steps }) {
  const request = createServer(samples, async (wanted) => decks[wanted]);
  const post = (path, body) => request('/api/mind/sessions' + path, { method: 'POST', body: JSON.stringify(body) });
  const marks = [];
  let now = await post('', { sample: name, mode });
  const { id } = now;
  const mark = async () => {
    const { id: _, ...seen } = now;
    marks.push(digest({ ...seen, ...(await request('/api/mind/sessions/' + id + '/words?number=' + (now.answered + 1))) }));
  };
  await mark();
  for (const step of steps) {
    if (step) {
      const [scenario, choice, sure, peeked, plain] = step;
      assert.equal(now.question?.scenario, scenario, '挑的题不一样');
      now = await post('/' + id + '/answers', { number: now.question.number, scenario, choice, sure, peeked, plain, ms: 0 });
    } else now = await post('/' + id + '/finish', {});
    await mark();
  }
  assert.equal(now.state, 'done');
  if (now.verdict.kind === 'gap') {
    const { scenario } = now.history[now.verdict.evidence[0]];
    marks.push(digest(await Promise.all(['real', 'mine'].map((version) => post('/' + id + '/run', { scenario, version })))));
  }
  return { marks, kind: now.verdict.kind };
}

test('几百遍随机作答，题目、选项、口语题面、结论和走过的行都和Python引擎一样', async () => {
  const kinds = {};
  for (const [n, round] of rounds.entries()) {
    const { marks, kind } = await replay(round);
    assert.deepEqual(marks, round.marks, '第' + n + '遍（' + round.name + '）对不上：' + JSON.stringify(round.steps));
    kinds[kind] = (kinds[kind] || 0) + 1;
  }
  assert.ok(rounds.length >= 300 && samples.every(({ name }) => rounds.some((r) => r.name === name)));
  assert.ok(kinds.gap > 20 && kinds.aligned > 20 && kinds.unclear > 20, '三种结论都要核对到：' + JSON.stringify(kinds));
});

test('同一段可以再猜一次，原来那次不变；没有的功能直说', async () => {
  const request = createServer(samples, async (name) => decks[name]);
  const post = (path, body) => request('/api/mind/sessions' + path, { method: 'POST', body: JSON.stringify(body) });
  const first = await post('', { sample: samples[0].name });
  await post('/' + first.id + '/answers', { choice: 'none', sure: true });
  const again = await post('/' + first.id + '/again', { mode: 'open' });
  assert.deepEqual([again.mode, again.answered, again.id === first.id], ['open', 0, false]);
  assert.equal((await post('/' + first.id + '/finish', {})).answered, 1);
  await assert.rejects(request('/api/gaps'), /装到自己电脑上/);
});
