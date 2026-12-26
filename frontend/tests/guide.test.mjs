// 面试官的话分成提问、提示和解释三种，节奏变化换成一句话。字段来自后端记录，旧记录没有这些字段。
import test from 'node:test';
import assert from 'node:assert/strict';
import { hintLabel, hintLevel, jot, jottings, lastSpot, materialNames, onCode, openingWords, progress, refsOf, replanLine, speaking, tempoLine } from '../src/product/guide.ts';

const Q = '同一个请求连着来两次，你怎么保证只建一笔订单？';
const turn = (id, extra = {}) => ({ turn_id: id, stage_id: 'knowledge', question: Q, answer: '', next_action: 'clarify', ...extra });
const hint = (id, level, text, extra) => turn(id, { followup_question: text, decision: { help: { level, asked: true } }, ...extra });

test('旧记录和普通追问都当提问', () => {
  assert.equal(speaking([], 'knowledge'), undefined);
  assert.equal(speaking([turn('a', { answer: '查单号', followup_question: '查不到呢？', decision: { intent: 'ask' } })], 'knowledge'), undefined);
});

test('提示带着级别，并留着最初那一问', () => {
  const small = '先不管并发，只来一次，你先写库还是先发消息？';
  const first = hint('a', 1, small, { answer: '不知道' });
  assert.deepEqual({ ...speaking([first], 'knowledge') }, { kind: 'hint', level: 1, tag: '提示', about: '先缩小一步', source: '', text: small, show: small, original: Q });
  const second = hint('b', 2, '消息可能到两次，第二次到会怎样？', { question: small, answer: '还是不会' });
  assert.equal(speaking([first, second], 'knowledge').original, Q, '连着提示两次，原题仍是最初那一问');
  assert.equal(speaking([first, second], 'design'), undefined, '别的环节的提示不带过来');
});

test('提示之后要时间想、又问了题意，提示还在；答了新的一句就退场', () => {
  const given = hint('a', 1, '只看一次请求呢？', { control: true, next_action: 'control' });
  const wait = turn('b', { control: true, next_action: 'wait', followup_question: '你慢慢想。' });
  const scope = turn('c', { control: true, next_action: 'control', followup_question: '我指的是订单助手。' });
  assert.equal(speaking([given, wait, scope], 'knowledge').text, '只看一次请求呢？');
  assert.equal(speaking([given, turn('d', { answer: '先写库', followup_question: '为什么？' })], 'knowledge'), undefined);
  assert.equal(speaking([{ ...given, retracted: true }], 'knowledge'), undefined);
});

test('解释写明依据，话里带着原题就不再重复一遍', () => {
  const said = (text, extra) => turn('a', { control: true, next_action: 'control', followup_question: text, decision: { explain: { kind: 'employer', source: 'none' } }, ...extra });
  const speech = speaking([said('材料里没写薪资，这个我不知道。')], 'knowledge');
  assert.deepEqual([speech.kind, speech.tag, speech.about, speech.source, speech.original], ['explain', '面试官解释', '关于公司', '材料里没写', Q]);
  assert.equal(speaking([said('幂等就是来几次结果都一样。回到刚才：' + Q)], 'knowledge').original, '');
  const later = turn('b', { control: true, next_action: 'control', followup_question: '我指的是订单助手。' });
  assert.equal(speaking([said('这个我不知道。'), later], 'knowledge'), undefined, '解释过去了就回到原题');
});

test('他问上一场：照记录念的写明，没找到就不再标材料里没写', () => {
  const said = (source, reply) => speaking([turn('a', { control: true, next_action: 'control', followup_question: reply, decision: { reply, explain: { kind: 'past', source } } })], 'knowledge');
  const found = said('material', '有印象，12月20日那场你说过：“先写库再发消息”。');
  assert.deepEqual([found.about, found.source, found.original], ['关于上一场', '照当时的记录', Q]);
  assert.equal(said('none', '往期里没找到和这题对得上的。').source, '');
});

test('换了说法单独标出来，原题还在；一字没换就不摆第二遍', () => {
  const again = (text, extra) => turn('a', { control: true, next_action: 'control', followup_question: text, decision: { intent: 'rephrase' }, ...extra });
  const speech = speaking([again('用户连点两次，你怎么只建一单？')], 'knowledge');
  assert.deepEqual([speech.kind, speech.tag, speech.show, speech.original], ['rephrase', '换个说法', '用户连点两次，你怎么只建一单？', Q]);
  assert.equal(speaking([again(Q)], 'knowledge'), undefined);
  const asked = again('用户连点两次，你怎么只建一单？', { next_action: 'clarify' });
  assert.equal(speaking([asked], 'knowledge').original, Q, '点按钮换的说法直接成了题面，原题标在下面');
  assert.equal(speaking([asked, turn('b', { question: asked.followup_question, answer: '加唯一键', followup_question: '为什么？' })], 'knowledge'), undefined);
  assert.equal(speaking([again('换了的说法'), turn('b', { control: true, next_action: 'control', followup_question: '我指的是订单助手。' })], 'knowledge'), undefined, '后面又说了别的，就不再占着位置');
});

test('提示到第几级，中间听了解释、换了说法也不清零', () => {
  const given = hint('a', 1, '只看一次请求呢？', { control: true });
  const said = (decision) => turn('b', { control: true, next_action: 'control', followup_question: '换了的说法', decision });
  assert.equal(hintLevel([], 'knowledge'), 0);
  assert.equal(hintLevel([given, said({ intent: 'rephrase' })], 'knowledge'), 1);
  assert.equal(hintLevel([given, said({ explain: { kind: 'term', source: 'general' } })], 'knowledge'), 1);
  assert.equal(hintLevel([given, turn('c', { answer: '先写库', followup_question: '为什么？' })], 'knowledge'), 0);
  assert.equal(hintLevel([given], 'design'), 0);
});

test('问自己说得对不对时，来源标签说的是怎么判断的，不说材料里没写', () => {
  const said = (source, text) => speaking([turn('a', { control: true, next_action: 'control', followup_question: text, decision: { reply: text, explain: { kind: 'check', source } } })], 'knowledge');
  assert.deepEqual([said('run', '这句我不凭印象说，真跑一遍再告诉你。').about, said('run', '这句我不凭印象说，真跑一遍再告诉你。').source], ['核对你的说法', '跑完告诉你']);
  assert.equal(said('none', '这一句我现在拿不准，不随口说对。').source, '');
  assert.equal(said('material', '对，代码里就是先减再判断的。').source, '依据你的材料');
});

test('把题放下的那句不挂提示标签', () => {
  const left = turn('a', { control: true, next_action: 'control', followup_question: '没关系，这题先放下。你做过哪项取舍？', decision: { help: { level: 0, asked: true, let_go: true } } });
  assert.equal(speaking([left], 'knowledge'), undefined);
});
test('解释那一块只摆解释，末尾带着的题不管一不一样都不摆', () => {
  const said = (line) => turn('a', { control: true, next_action: 'control', followup_question: '幂等就是来几次都一样。' + line, decision: { reply: '幂等就是来几次都一样。', explain: { kind: 'term', source: 'general' } } });
  assert.equal(speaking([said('回到刚才那题，' + Q)], 'knowledge').show, '幂等就是来几次都一样。');
  assert.equal(speaking([said('那第二次来的时候你先查什么？')], 'knowledge').show, '幂等就是来几次都一样。');
  const bare = turn('a', { control: true, next_action: 'control', followup_question: '抖动就是多等零点几秒。回到刚才的代码，如果反过来，哪种输入会不一样？', decision: { explain: { kind: 'term', source: 'general' } } });
  const speech = speaking([bare], 'knowledge');
  assert.deepEqual([speech.show, speech.original], ['抖动就是多等零点几秒。', ''], '没有分开给时自己去掉末尾的题，原题也不摆第二遍');
  const only = turn('a', { control: true, next_action: 'control', followup_question: '你是想问重试几次吗？', decision: { explain: { kind: 'check', source: 'general' } } });
  assert.equal(speaking([only], 'knowledge').show, '你是想问重试几次吗？', '整句就是一问时照样显示');
});
test('先回应再问的，回应单列成小字', () => {
  const last = turn('a', { decision: { reply: '先不管并发。' } });
  assert.equal(openingWords('先不管并发。只来一次会怎样？', last), '先不管并发。');
  assert.equal(openingWords('只来一次会怎样？', last), '');
  assert.equal(openingWords('先不管并发。', last), '', '整句都是回应就不拆');
  assert.equal(openingWords(Q, undefined), '');
});
test('核对完顺口说的那一声也是小字，说得不对的那句本身就是题', () => {
  const unsure = '你刚才问对不对的那句，我这边没跑出结论，先不算对，也不算错。', holds = '刚才你说“默认重试三次”，我把改过的那一版跑了一下，确实是这样。';
  assert.equal(openingWords(unsure + Q), unsure);
  assert.equal(openingWords(holds + Q), holds);
  assert.equal(openingWords(holds + '接下来聊聊协作。' + Q, undefined, holds + '接下来聊聊协作。'), holds + '接下来聊聊协作。', '换环节的过渡里已经带着核对结果');
  assert.equal(openingWords(holds + '好，我一次只问一点。' + Q, turn('a', { decision: { reply: '好，我一次只问一点。' } })), holds + '好，我一次只问一点。');
  assert.equal(openingWords(unsure), '', '只剩这一句时照样显示');
  const fails = '回头说一句，刚才你说“默认重试三次”。我真跑了一下，不传次数时，一直重试。你看看是哪一步让它这样的？';
  assert.equal(openingWords(fails), '');
});
test('答完顺带问了一句对不对，再要提示时，原题是他刚才没答上来的那一问', () => {
  const told = '你刚才问对不对的那句，我这边没跑出结论，先不算对，也不算错。', promise = '这句我不凭印象说，真跑一遍再告诉你。', next = '两个请求同时查到没有记录，会怎样？';
  const answered = turn('a', { question: told + Q, answer: '先查单号。我说得对吗？', followup_question: promise + next, decision: { intent: 'ask', reply: promise, explain: { kind: 'check', source: 'run' } } });
  const help = hint('b', 1, '先只看第一个请求。它查完以后做什么？', { question: promise + next, control: true, control_text: '这个我没想清楚，给点提示' });
  assert.equal(speaking([answered, help], 'knowledge').original, next);
  // 下一问前面只顺口交代了核对结果，也只留题。
  const plain = turn('a', { answer: '先查单号。', followup_question: told + next, decision: { intent: 'ask' } });
  assert.equal(speaking([plain, { ...help, question: told + next }], 'knowledge').original, next);
  // 整段都是在问，没有作答：回答完还是原来那题，接着往回找。
  const asked = turn('a', { control: true, next_action: 'control', followup_question: '幂等就是来几次都一样。那第二次来呢？', decision: { explain: { kind: 'term', source: 'general' } } });
  assert.equal(speaking([asked, hint('b', 1, '先看第一次。', { question: '幂等就是来几次都一样。那第二次来呢？' })], 'knowledge').original, Q);
});
test('面试官认下自己说错的那句之后接着问，题面和原题都只留后面那一问', () => {
  const owned = '你说得对，这处是我说错了。我实际跑过，client.post抛出TimeoutError时，结果是抛出TimeoutError。';
  assert.equal(openingWords(owned + Q), owned);
  const help = hint('b', 1, '先只看第一次请求。它查完做什么？', { question: owned + Q, control: true, origin: { question_id: 'q1', text: owned + Q } });
  assert.equal(speaking([help], 'knowledge').original, Q);
});
test('先解释了他问的那个词、请他接着讲，再要提示：原题是后端记着的那一问，不是“接着讲”那句', () => {
  const onward = '每次结果都一样，就叫幂等。那题你按这个意思往下讲就行。', bridge = '好，接下来聊基础。';
  const told = turn('a', { question: bridge + Q, answer: '先查单号。幂等是什么意思？', followup_question: onward, decision: { intent: 'ask', reply: '每次结果都一样，就叫幂等。', explain: { kind: 'term', source: 'general', back: true } } });
  const help = hint('b', 1, '先只看第一次请求。它查完做什么？', { question: onward, control: true, origin: { question_id: 'q1', text: bridge + Q } });
  assert.equal(speaking([told], 'knowledge', bridge).original, Q);
  assert.equal(speaking([told, help], 'knowledge', bridge).original, Q);
  assert.equal(speaking([told, help, hint('c', 2, '第二次来，它又查了一遍，会查到什么？', { question: help.followup_question, control: true, origin: help.origin })], 'knowledge', bridge).original, Q);
});
test('刚换环节就要提示，原题不带过渡那几句', () => {
  const bridge = '好，这部分我清楚了。接下来看一段代码。';
  assert.equal(speaking([hint('a', 1, '先看第一行。它做什么？', { question: bridge + Q })], 'knowledge', bridge).original, Q);
});

test('换了话题，屏幕上那段代码就收起；又引用回来就打开', () => {
  const asked = turn('a', { answer: '先查单号', followup_question: '为什么？' });
  const left = turn('b', { answer: '不清楚', followup_question: '换个方向，你怎么验证的？', decision: { probe: 'pivot' } });
  assert.equal(onCode([], 'knowledge'), true, '第一问就在问这段代码');
  assert.equal(onCode([asked], 'knowledge'), true);
  assert.equal(onCode([asked, left], 'knowledge'), false);
  assert.equal(onCode([asked, left, turn('c', { answer: '跑过', followup_question: '跑了几次？' })], 'knowledge'), false, '顺着新话题追问，仍然没在看代码');
  assert.equal(onCode([left, turn('c', { answer: '跑过', followup_question: '那create_order里呢？' })], 'knowledge', 'create_order'), true);
  assert.equal(onCode([left, turn('c', { answer: '跑过', evidence_ids: ['src'] })], 'knowledge'), true);
  assert.equal(onCode([left], 'design'), true, '别的环节不算');
});

test('提示按钮的字跟着级别走', () => assert.deepEqual([0, 1, 2, 3].map(hintLabel), ['给点提示', '再提示一点', '直接讲给我听', '这题讲过了']));

test('换档和重排各说一句，没变就不说', () => {
  assert.equal(tempoLine({ gear: 'deep', why: '最近两次都讲得很具体。', changed: true }), '最近两次都讲得很具体，接下来聊深一点。');
  assert.equal(tempoLine({ gear: 'deep', why: '最近两次都讲得很具体', changed: false }), '');
  assert.equal(tempoLine(), '');
  const change = (title, from, to) => ({ id: title, title, from, to });
  assert.equal(replanLine({ why: '这一块你讲得具体', changes: [change('岗位基础', 8, 4), change('系统设计', 6, 10)] }), '这一块你讲得具体，系统设计多留4分钟。');
  assert.equal(replanLine({ why: '前面聊得久', changes: [change('动机与协作', 5, 3)] }), '前面聊得久，动机与协作少聊2分钟。');
  assert.equal(replanLine({ why: '没变', changes: [] }), '');
});

test('进度说清第几段、还剩几段、下一段', () => {
  const stages = ['自我介绍', '岗位基础', '系统设计'].map((title) => ({ id: title, title }));
  const at = (index, outlook) => progress({ agenda: { index, plan: { stages } }, outlook });
  assert.deepEqual(at(0), { here: '第1段', left: '还剩2段', next: '岗位基础', spoken: '第1段，共3段' });
  assert.equal(at(1, { index: 2, total: 3, minutes_left: 9, next: '系统设计（重点）' }).next, '系统设计（重点）');
  assert.deepEqual([at(2).left, at(2).next], ['最后一段', '']);
});

test('本子只记原话，提示后答出的标出来', () => {
  const long = '嗯这个问题挺有意思的。我先查单号有没有处理过，处理过就返回旧结果。后来大家觉得还行。加了唯一索引，因为两个请求可能同时到。';
  const kept = jot(long);
  for (const part of kept.split('……')) assert.ok(long.includes(part), part);
  assert.ok(kept.includes('唯一索引') && !kept.includes('挺有意思'));
  const rows = [turn('a', { answer: '先查单号。' }), hint('stuck', 1, '只看一次请求呢？', { control: true, control_text: '想不起来。' }), turn('b', { answer: '加唯一索引。', assisted: { level: 1 } }), turn('c', { answer: '想想', next_action: 'wait' }),
    turn('d', { answer: '不算', retracted: true })];
  const stages = [{ id: 'knowledge', title: '岗位基础' }];
  assert.deepEqual(jottings(rows, stages).map((r) => [r.id, r.aided]), [['a', false], ['b', true]]);
  assert.deepEqual(lastSpot(rows, stages), { stage: '岗位基础', quote: '加唯一索引。' });
  assert.equal(lastSpot([], stages), undefined);
  const later = [...rows, turn('e', { answer: '停用的这句。', muted: true }), turn('f', { answer: '', muted: true, withdrawn: true })];
  assert.deepEqual(jottings(later, stages).map((r) => r.id), ['a', 'b', 'e'], '撤回的不留在本子上');
  assert.equal(lastSpot(later, stages).quote, '加唯一索引。', '回来时不拿停用、撤回的那句说“上次聊到”');
});

test('材料的内部编号换成叫得出的名字，同一类只说一次', () => {
  assert.equal(materialNames(['job', 'cv', 'code', 'code_more', 'h1', 'h2', 'case', '新加的']), '招聘信息、你的档案、项目代码、前面聊过的、面试官知道的事、别的材料');
  assert.equal(materialNames(), '');
});
test('参考材料只看问出这一句的那一轮', () => {
  const refs = [{ id: 'review:1', kind: 'past', title: '上一场没说清的重试条件' }];
  assert.deepEqual(refsOf([turn('a', { decision: { case_refs: refs } })], 'knowledge'), refs);
  assert.deepEqual(refsOf([turn('a', { decision: { case_refs: refs } }), turn('b')], 'knowledge'), []);
});
