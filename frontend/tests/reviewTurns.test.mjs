import test from 'node:test';
import assert from 'node:assert/strict';
import { defaultSession, latestStageAnswer, groupInterviewTurns, replyLabel, reviewPlayback, stageGroups, submissionLabel } from '../src/product/reviewTurns.ts';

function row(turn_id, extras = {}) {
  return {
    turn_id,
    stage_id: 'questions',
    question: '还有什么想问的？',
    answer: '想问' + turn_id,
    decision: { intent: 'ask_employer' },
    reply_source: 'unknown',
    ...extras,
  };
}

test('questions, corrections, pauses and answers have separate totals without reordering the transcript', () => {
  const rows = [
    row('1', { stage_id: 'intro', decision: { intent: 'ask' } }),
    row('2', { decision: { intent: 'rephrase' }, stage_id: 'design' }),
    row('3', { next_action: 'wait' }),
    row('4', { followup_topic: 'mentoring' }),
    row('5', { followup_topic: 'hiring', correction_of: '4' }),
    row('6', { reply_source: 'posting' }),
    row('7', { reply_source: 'hypothetical' }),
    row('8', { retracted: true }),
    row('9', { decision: { intent: 'no_questions' } }),
    row('10', { decision: { intent: 'withdraw' } }),
    row('11', { followup_topic: 'hiring', next_action: 'finish' }),
  ];
  const { answered, asked, pending } = groupInterviewTurns(rows);
  assert.deepEqual(
    answered.map((t) => t.turn_id),
    ['1'],
  );
  assert.deepEqual(
    asked.map((t) => t.turn_id),
    ['5', '6', '7', '11'],
  );
  assert.equal(pending.length, 1);
  assert.equal(pending[0].title, '招聘流程');
  assert.deepEqual(
    pending[0].items.map((t) => t.turn_id),
    ['5', '11'],
  );
  assert.equal(replyLabel(rows[5]), '岗位原文');
  assert.equal(replyLabel(rows[6]), '模拟举例');
  assert.equal(replyLabel(rows[7]), '待确认');
  assert.equal(replyLabel(row('12', { reply_source: 'company' })), '公司背景');
  assert.equal(rows.length, 11);
});

test('停用、撤回的几答仍占一问，编号和服务端一致；反问撤回后不再列进待确认', () => {
  const said = { stage_id: 'intro', decision: { intent: 'ask' } };
  const { answered, asked, pending } = groupInterviewTurns([
    row('1', said), row('2', { ...said, answer: '', muted: true, withdrawn: true }), row('3', { ...said, muted: true }), row('4', { ...said, answer: '' }),
    row('5', { answer: '', muted: true, withdrawn: true }), row('6', { muted: true }),
  ]);
  assert.deepEqual(answered.map((t) => t.turn_id), ['1', '2', '3']);
  assert.equal(asked.length, 2);
  assert.deepEqual(pending, []);
});

test('older questions without a topic retain the original text, local sessions do not certify employer facts', () => {
  const { answered, asked, pending } = groupInterviewTurns([
    row('A', { followup_topic: '__proto__', answer: '谁负责代码评审？' }),
    row('B', { engine: 'local', decision: undefined, reply_source: undefined, answer: '希望了解新人带教。' }),
    row('C', { reply_source: 'posting' }),
  ]);
  assert.equal(answered.length, 0);
  assert.equal(asked.length, 3);
  assert.deepEqual(pending.map((group) => [group.title, group.items.map((t) => t.answer)]), [['其他问题', ['谁负责代码评审？', '希望了解新人带教。']]]);
});

function interview(id, mode = 'code') {
  return {
    id, entry_source: 'interview', challenge_turn_id: 'origin', review_phase: 'practice',
    challenge_receipt: { attempt_id: id, session_id: 's', mode, question: '还有什么没测？' },
    submitted_source: 'source-' + id,
  };
}
function invitation(...attempts) {
  return row('origin', {
    session_id: 's', stage_id: 'knowledge', decision: undefined,
    challenge_receipt: attempts.findLast(a => a.challenge_receipt)?.challenge_receipt,
    review: { turn_id: 'origin', attempts },
  });
}
function answer(turn_id, attempt, extra = {}) {
  return row(turn_id, {
    session_id: 's', stage_id: 'code', question: '还有什么没测？', decision: undefined,
    parent_turn_id: 'origin', return_receipt_id: attempt, ...extra,
  });
}

test('handback keeps the run', () => {
  const entry = { ...invitation(interview('real')), control: true, next_action: 'challenge', answer: '' };
  const rows = reviewPlayback([entry, answer('reply', 'real')]);
  assert.deepEqual(rows.map(t => t.turn_id), ['reply']);
  assert.equal(rows[0].runs[0].receipt.attempt_id, 'real');
  assert.equal(rows[0].submissions[0].submitted_source, 'source-real');
});

test('handback displays only its submitted version with the matching answer, leaving practice on its source turn', () => {
  const original = invitation(
    interview('real'),
    { id: 'retry', entry_source: 'report', review_phase: 'practice', submitted_source: 'later' },
  );
  const [owner, reply] = reviewPlayback([original, answer('reply', 'real')]);
  assert.deepEqual(owner.submissions.map(a => a.id), ['retry']);
  assert.equal(submissionLabel(owner.submissions[0]), '练习');
  assert.equal(owner.runs.length, 0);
  assert.equal(reply.submissions[0].submitted_source, 'source-real');
  assert.match(submissionLabel(reply.submissions[0]), /面试实战.*独立编程/);
  assert.equal(reply.runs[0].receipt.attempt_id, 'real');
  assert.equal(reply.runs[0].originId, 'origin');
  assert.equal(original.challenge_receipt.attempt_id, 'real');
  assert.equal(original.review.attempts.length, 2);
  assert.equal(groupInterviewTurns([owner,reply]).answered.length, 2);
});

test('ending after submission, missing links, retraction and other sessions never guess a destination by question text', () => {
  for (const rest of [
    [], [answer('x', 'other')], [answer('x', 'real', { parent_turn_id: 'other' })],
    [answer('x', 'real', { session_id: 'elsewhere' })], [answer('x', 'real', { retracted: true })],
  ]) {
    const [owner, ...unrelated] = reviewPlayback([invitation(interview('real')), ...rest]);
    assert.equal(owner.runs.length, 1);
    assert.equal(owner.submissions[0].id, 'real');
    assert.equal(unrelated.flatMap(t => t.submissions).length, 0);
  }
});

test('multiple receipts stay distinct, preserve assistance and never multiply a result with duplicate reply links', () => {
  const vibe = { ...interview('two','vibe'), review_phase: 'guided', provided_proposals: 2, applied_proposals: 1 };
  const rows = reviewPlayback([
    invitation(interview('one'), vibe), answer('a', 'one'),
    answer('b', 'two', { stage_id: 'vibe' }), answer('c', 'two', { stage_id: 'vibe', correction_of: 'b' }),
  ]);
  assert.deepEqual(rows.flatMap(t=>t.runs).map(r=>r.receipt.attempt_id), ['one', 'two']);
  assert.deepEqual(rows.map(t=>t.submissions.map(a=>a.id)), [[], ['one'], [], ['two']]);
  assert.match(submissionLabel(rows[3].submissions[0]), /面试实战.*Vibe Coding.*获得帮助/);
  assert.equal(rows[3].submissions[0].provided_proposals, 2);
});

test('practice alone does not create an interview run, mismatched receipts do not expose another submission', () => {
  const practice = invitation({ id: 'p', review_phase: 'independent' });
  const [owner] = reviewPlayback([practice]);
  assert.deepEqual(owner.runs, []);
  assert.equal(submissionLabel(owner.submissions[0]), '独立复测');
  const other = interview('hidden');
  other.challenge_receipt.session_id = 'other-session';
  const invalid = reviewPlayback([invitation(other), answer('reply', 'hidden')]);
  assert.equal(invalid.flatMap(t=>t.runs).length, 0);
  assert.equal(invalid.flatMap(t=>t.submissions).length, 0);
});

test('an older receipt without detail is preserved without substituting a different submitted version', () => {
  const old = invitation(interview('v1'));
  old.review.attempts = [{ id: 'v2', entry_source: 'report', submitted_source: 'changed' }];
  const [owner, handback] = reviewPlayback([old, answer('answer', 'v1')]);
  assert.equal(owner.submissions[0].submitted_source, 'changed');
  assert.equal(handback.runs[0].receipt.attempt_id, 'v1');
  assert.deepEqual(handback.submissions, []);
});


test('review follows corrected handback only within its own session and stage', () => {
  const original = answer('original', 'v1');
  const correction = {...original, turn_id: 'updated', correction_of: 'original', parent_turn_id: undefined, return_receipt_id: undefined};
  const final = {...correction, turn_id: 'final', correction_of: 'updated'};
  const owner = invitation(interview('v1'));
  const rows = reviewPlayback([owner, original, correction, final]);
  assert.deepEqual(rows.map(t => t.runs.length), [0, 0, 0, 1]);
  assert.equal(rows[3].submissions[0].id, 'v1');
  assert.equal(original.challenge_receipt, undefined);
  for (const change of [{session_id:'elsewhere'}, {stage_id:'elsewhere'}, {retracted:true}]) {
    const view = reviewPlayback([owner,original,{...correction,...change}]);
    assert.equal(view[1].runs.length, 1);
  }
});

test('a pause is never a correction target, including pauses that retract an answer', () => {
  const a = {turn_id: 'a', stage_id: 'resume'};
  const pause = {turn_id: 'b', stage_id: 'resume', next_action: 'wait'};
  assert.equal(latestStageAnswer([pause], 'resume'), undefined);
  assert.equal(latestStageAnswer([a, {stage_id: 'resume'}], 'resume'), a);
  assert.equal(latestStageAnswer([a, pause], 'resume'), a);
  const withdrawal = {...pause, correction_of: a.turn_id};
  assert.equal(latestStageAnswer([a, withdrawal], 'resume'), undefined);
  assert.equal(latestStageAnswer([a, {...withdrawal, retracted: true}], 'resume'), a);
  assert.equal(latestStageAnswer([a, pause], 'code'), undefined);
});


test('等待不增加复盘题号、不截走实战回执，录像仍指向当时的发言', () => {
  const link = {session_id:'s',stage_id:'code',parent_turn_id:'invite',return_receipt_id:'run'};
  const turns = [
    row('invite',{session_id:'s',stage_id:'code',client_submission_id:'invite-id',challenge_receipt:{attempt_id:'run'}}),
    row('pause',{...link,next_action:'wait'}),
    row('answer',{...link,next_action:'clarify',client_submission_id:'answer-id'}),
  ];
  const rows = reviewPlayback(turns);
  assert.deepEqual(rows.map(t => t.turn_id), ['invite','answer']);
  assert.deepEqual(rows.map(t => t.client_submission_id), ['invite-id','answer-id']);
  assert.equal(rows[0].runs.length,0);
  assert.equal(rows[1].runs[0].receipt.attempt_id,'run');
});


test('撤回上一问、切换场次或同题号时，录像只跟随服务端确认的提交', async () => {
  const { clipsForAnswer } = await import('../src/product/reviewTurns.ts');
  const clips = [
    {sid:'s',submissionId:'old',url:'first'},
    {sid:'s',submissionId:'current',url:'second'},
    {sid:'other',submissionId:'current',url:'third'},
    {sid:'s',turn:0,url:'legacy'},
  ];
  const visible = reviewPlayback([
    row('one',{session_id:'s',client_submission_id:'old',retracted:true}),
    row('two',{session_id:'s',client_submission_id:'current'}),
  ]);
  assert.equal(visible.length,1);
  assert.deepEqual(clipsForAnswer(clips,visible[0]).map(c=>c.url),['second']);
  assert.deepEqual(clipsForAnswer(clips,{session_id:'s'}),[]);
  assert.deepEqual(clipsForAnswer(clips,{...visible[0],retracted:true}),[]);
  assert.deepEqual(clipsForAnswer(clips,undefined),[]);
});

test('接着上一答说的时候，题面、题号和环节都回到没交之前', async () => {
  const { beforeAnswer } = await import('../src/product/reviewTurns.ts');
  const stages = [{ id: 'intro', minutes: 4 }, { id: 'resume', minutes: 8 }];
  const state = (index) => ({
    counterfactual_turns: [{ turn_id: 'a', stage_id: 'intro' }, { turn_id: 'b', stage_id: 'intro' }],
    interview_session: { revision: 5, agenda: { index, spent_seconds: 30, budget_seconds: 480, plan: { stages } } },
  });
  const stayed = beforeAnswer(state(0), 'b');
  assert.deepEqual(stayed.counterfactual_turns.map((t) => t.turn_id), ['a']);
  assert.deepEqual(stayed.interview_session, state(0).interview_session);
  // 那半句已经让场次进了下一环节，先退回来。
  const moved = beforeAnswer(state(1), 'b').interview_session;
  assert.deepEqual([moved.revision, moved.agenda.index, moved.agenda.budget_seconds], [5, 0, 240]);
  for (const id of [undefined, 'gone']) {
    const same = state(1);
    assert.equal(beforeAnswer(same, id), same);
  }
});

test('没指定场次时先看最近一场有作答的，没有作答的场次不抢位置', () => {
  const turn = (session_id, extras = {}) => row(session_id + '-1', { session_id, stage_id: 'intro', decision: { intent: 'ask' }, ...extras });
  const done = (session_id) => ({ session_id, finished_at: '2026-12-23T00:00:00Z' });
  const report = {
    interview_timelines: [done('old'), done('asked'), done('empty'), { session_id: 'running' }],
    turns: [turn('old'), turn('asked', { stage_id: 'questions' }), turn('running')],
  };
  const newest = ['running', 'empty', 'asked', 'old'];
  assert.equal(defaultSession(report, newest), 'old');
  assert.equal(defaultSession({ ...report, turns: [turn('running')] }, newest), 'running');
  assert.equal(defaultSession({ ...report, turns: [] }, newest), 'running');
  assert.equal(defaultSession(report, []), '');
});

test('stages follow the plan, keep unplanned dialogue and report what was never reached', () => {
  const rows = [
    { turn_id: 'a', stage_id: 'intro', stage_title: '自我介绍', runs: [] },
    { turn_id: 'b', stage_id: 'extra', stage_title: '临时加问', runs: [] },
    { turn_id: 'c', stage_id: 'extra', stage_title: '临时加问', runs: [] },
    { turn_id: 'd', stage_id: 'legacy', runs: [] },
    { turn_id: 'e', runs: [] },
  ];
  const groups = stageGroups(rows, {
    plan: { stages: [{ id: 'intro', title: '自我介绍' }, { id: 'design', title: '系统设计' }] },
    stage_history: [{ id: 'intro', seconds: 90 }],
  });
  assert.deepEqual(groups.map((s) => [s.title, s.turns, s.seconds]), [
    ['自我介绍', ['a'], 90], ['系统设计', [], 0], ['临时加问', ['b', 'c'], 0], ['其他对话', ['d'], 0],
  ]);
  assert.deepEqual(stageGroups([]), []);
  assert.deepEqual(stageGroups(rows.slice(0, 1)).map((s) => s.id), ['intro']);
});

test('submitted code belongs to its coding stage even when it hangs on the question that invited it', () => {
  const run = (attempt_id, mode, originId = 'a') => ({ originId, receipt: { attempt_id, mode } });
  const plan = { stages: [{ id: 'project', title: '源码推演' }, { id: 'code', title: '独立编程' }, { id: 'vibe', title: 'Vibe Coding' }] };
  const rows = [
    { turn_id: 'a', stage_id: 'project', runs: [run('r1', 'code')] },
    { turn_id: 'b', stage_id: 'project', runs: [run('r2', 'vibe', 'b')] },
    { turn_id: 'c', stage_id: 'code', runs: [] },
  ];
  const byStage = (timeline) => Object.fromEntries(stageGroups(rows, timeline).map((s) => [s.id, [s.turns, s.submitted]]));
  assert.deepEqual(byStage({ plan }), {
    project: [['a', 'b'], undefined], code: [['a', 'c'], 'a'], vibe: [['b'], 'b'],
  });
  // 记了是哪一问发起的，就只认那一问的提交。
  const history = [{ id: 'code', execution_turn_id: 'x' }];
  assert.deepEqual(byStage({ plan, stage_history: history }).code, [['c'], undefined]);
  // 早期回执没写是哪种实战，有发起的那一问作证也算。
  rows[0].runs = [run('r1', undefined)];
  assert.deepEqual(byStage({ plan }).code, [['c'], undefined]);
  assert.deepEqual(byStage({ plan, stage_history: [{ id: 'code', execution_turn_id: 'a' }] }).code, [['a', 'c'], 'a']);
});

test('接着上一答说时，题面用那一答自己的，不退回这个环节的默认开场', async () => {
  const { beforeAnswer } = await import('../src/product/reviewTurns.ts');
  const state = (index) => ({
    counterfactual_turns: [{ turn_id: 'a', stage_id: 'design', question: '先到这儿。最大一次流量是多少？' }],
    interview_session: { agenda: { index, plan: { stages: [{ id: 'design', minutes: 8, opening: '默认开场' }, { id: 'questions', minutes: 3, opening: '想问什么？' }] } } },
  });
  const openings = (index) => beforeAnswer(state(index), 'a').interview_session.agenda.plan.stages.map((s) => s.opening);
  assert.deepEqual(openings(1), ['先到这儿。最大一次流量是多少？', '想问什么？']);
  assert.deepEqual(openings(0), ['默认开场', '想问什么？'], '没换环节时，服务端给的就是对的');
});
