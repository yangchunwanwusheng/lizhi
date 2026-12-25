import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { asked, clock, dayOf, FLAWS, lasted, modelNames, notesOf, placesOf, PLACES, scenesOf } from '../src/product/sample.ts';
import { parse } from '../src/product/route.ts';

const text = readFileSync(new URL('../src/product/sampleInterview.json', import.meta.url), 'utf8');
const sample = JSON.parse(text);

test('没有登录和密钥也有自己的网址', () => {
  assert.deepEqual(parse('#/sample'), { page: 'sample', ids: [] });
});

test('录下来的每一句都摆出来，一个字不改', () => {
  for (const session of sample.sessions) {
    const lines = scenesOf(session).flatMap((scene) => scene.lines);
    const host = lines.filter((line) => line.who === 'host').map((line) => line.text);
    const guest = lines.filter((line) => line.who === 'guest').map((line) => line.text);
    assert.equal(guest.length, session.turns.length);
    for (const turn of session.turns) {
      assert.ok(host.includes(turn.question), turn.question);
      if (turn.followup_question) assert.ok(host.includes(turn.followup_question), turn.followup_question);
      if (turn.answer || turn.control_text) assert.ok(guest.includes(turn.answer || turn.control_text));
    }
    // 追问就是下一轮的题，不重复写；面试官接连说两句，只会是换了一段。
    for (const scene of scenesOf(session)) for (let i = 1; i < scene.lines.length; i++) assert.ok(scene.lines[i].who !== scene.lines[i - 1].who, scene.lines[i].text);
  }
});

test('问数和复盘的数法一致，第几问从一数起', () => {
  const [first] = sample.sessions;
  const orders = scenesOf(first).flatMap((scene) => scene.lines).flatMap((line) => line.order || []);
  assert.deepEqual(orders, orders.map((_, i) => i + 1));
  assert.equal(orders.length, asked(first));
  const labelled = first.review.turns.flatMap((row) => row.label.match(/\d+/g).map(Number));
  assert.ok(labelled.length && labelled.every((n) => orders.includes(n)), '复盘说的第几问，对话里都找得到');
});

test('每处按钮都跳得到，真发生过才列', () => {
  const scenes = scenesOf(sample.sessions[0]), ids = new Set(scenes.flatMap((scene) => scene.lines.map((line) => line.id)));
  const places = placesOf(scenes);
  assert.ok(places.length >= 4, '这一场要看得出面试官会应变');
  for (const place of places) {
    assert.equal(place.name, PLACES[place.place]);
    assert.ok(place.lines.length && place.lines.every((id) => ids.has(id)));
  }
  assert.deepEqual(placesOf(scenesOf({ stages: [{ id: 's', title: '', host: '', seconds: 0 }], turns: [
    { turn_id: 't1', stage_id: 's', question: '介绍一下。', answer: '做过客服。', followup_question: '负责哪块？', at: 5 }] })), []);
});

test('录的时候出的毛病写在旁边，对得上那一句，话不改', () => {
  assert.equal(FLAWS.length, sample.sessions.length);
  FLAWS.forEach((flaws, i) => {
    const session = sample.sessions[i], said = (scenes) => scenes.flatMap((scene) => scene.lines);
    for (const [id, flaw] of Object.entries(flaws)) {
      const line = said(scenesOf(session, flaws)).find((row) => row.id === id + '-a');
      assert.ok(line.text.includes(flaw.seen), flaw.seen);
      assert.deepEqual(line.notes.at(-1), { title: flaw.title, text: flaw.text, flaw: true });
    }
    assert.deepEqual(said(scenesOf(session, flaws)).map((row) => row.text), said(scenesOf(session)).map((row) => row.text));
  });
});

test('旁注只照记录写', () => {
  const turn = { turn_id: 't', stage_id: 's', question: '问题一', followup_question: '问题二', at: 1 };
  assert.deepEqual(notesOf(turn), []);
  assert.equal(notesOf({ ...turn, decision: { help: { level: 1, asked: true } } })[0].title, '他要了提示');
  assert.equal(notesOf({ ...turn, decision: { help: { level: 3, let_go: true } } })[0].title, '这题先放下');
  assert.equal(notesOf({ ...turn, decision: { tempo: { gear: 'deep', why: '第1问和第2问都讲清了。', changed: true } } })[0].text, '第1问和第2问都讲清了，往深里问。');
  assert.deepEqual(notesOf({ ...turn, decision: { tempo: { gear: 'deep', why: '', changed: false } } }), []);
  // 一个字没换，就不说换了说法。
  assert.deepEqual(notesOf({ ...turn, followup_question: '问题一', decision: { intent: 'rephrase' } }), []);
  assert.equal(notesOf({ ...turn, decision: { intent: 'rephrase' } })[0].title, '他没听懂');
});

test('问了个词再接着答，原来那一问不重摆', () => {
  const [scene] = scenesOf({ stages: [{ id: 'a', title: '', host: '', seconds: 1 }], turns: [
    { turn_id: 't1', stage_id: 'a', question: '怎么防重？', control: true, control_text: '防重是什么意思？', followup_question: '就是只退一次。', at: 1, decision: { intent: 'explain', explain: { kind: 'term' } } },
    { turn_id: 't2', stage_id: 'a', question: '怎么防重？', control: true, control_label: '给点提示', followup_question: '先看两次请求里什么一样？', at: 2, decision: { help: { level: 1, asked: true } } },
    { turn_id: 't3', stage_id: 'a', question: '先看两次请求里什么一样？', answer: '单号。', followup_question: '怎么防重？', at: 3 },
    { turn_id: 't4', stage_id: 'a', question: '怎么防重？', answer: '查单号。', at: 4 }] });
  assert.deepEqual(scene.lines.map((line) => line.text), ['怎么防重？', '防重是什么意思？', '就是只退一次。', '按了“给点提示”', '先看两次请求里什么一样？', '单号。', '怎么防重？', '查单号。']);
});

test('换环节时那句话归到下一段，没答就走的那一问说清楚', () => {
  const stages = [{ id: 'a', title: '一', host: '', seconds: 1 }, { id: 'b', title: '二', host: '', seconds: 1 }, { id: 'c', title: '三', host: '', seconds: 1 }];
  const scenes = scenesOf({ stages, turns: [
    { turn_id: 't1', stage_id: 'a', question: '甲', answer: '答甲', followup_question: '乙', move_to: 'b', at: 1 },
    { turn_id: 't2', stage_id: 'b', question: '乙', answer: '答乙', followup_question: '丙', at: 2 },
    { turn_id: 't3', stage_id: 'c', question: '丁', answer: '答丁', at: 3 }] });
  assert.deepEqual(scenes.map((scene) => scene.lines.map((line) => line.text)), [['甲', '答甲'], ['乙', '答乙', '丙'], ['丁', '答丁']]);
  assert.deepEqual(scenes.map((scene) => scene.left), [false, true, false]);
});

test('数据里没有编号、本机路径、邮箱和密钥', () => {
  assert.doesNotMatch(text, /\b[0-9a-f]{24,}\b|[A-Za-z]:\\\\|\/Users\/|\/home\/|[\w.+-]+@[\w-]+\.\w+|\bsk-[\w-]{8,}|api[_-]?key/i);
  assert.ok(text.length < 80_000, '点开才取，也别太大');
});

test('README里引用的对话，在评测记录里一句挨一句，省略号以外一个字没改', () => {
  const readme = readFileSync(new URL('../../README.md', import.meta.url), 'utf8');
  const quoted = [...readme.matchAll(/^> \*\*(面试官|候选人)\*\*：(.+?)\\?$/gm)].map((hit) => ({ who: hit[1], parts: hit[2].trim().split('……').filter(Boolean) }));
  assert.ok(quoted.length >= 4);
  const file = readme.match(/\[评测记录\]\((benchmarks\/interview_sim\/records\/[^)]+)\)/)[1];
  const { turns } = JSON.parse(readFileSync(new URL('../../' + file, import.meta.url), 'utf8'));
  const lines = turns.flatMap((turn) => [{ who: '面试官', text: turn.question }, { who: '候选人', text: turn.candidate.say }]);
  const from = lines.findIndex((line) => line.text.includes(quoted[0].parts[0]));
  assert.ok(from >= 0);
  quoted.forEach((quote, index) => {
    const line = lines[from + index];
    assert.equal(line.who, quote.who);
    let at = 0;
    for (const part of quote.parts) {
      at = line.text.indexOf(part, at);
      assert.ok(at >= 0, part);
      at += part.length;
    }
  });
});

test('时间和日期说人话', () => {
  assert.equal(clock(70), '1:10');
  assert.equal(lasted(501), '8分21秒');
  assert.equal(lasted(120), '2分');
  assert.equal(lasted(17), '17秒');
  assert.equal(dayOf('2026-12-05'), '2026年12月5日');
  assert.equal(modelNames(['qwen3.7-plus-2026-05-26', 'qwen3.8-flash']), 'qwen3.7-plus和qwen3.8-flash');
});
