// 复盘页的合成场次。在一份真实返回上改写，文字和评语都是编的，只用来检查页面怎么摆。
const stages = [['intro', '自我介绍', 150], ['project', '源码推演', 460], ['knowledge', '接口与并发', 320], ['code', '独立编程', 600],
  ['resume', '项目追问', 250], ['design', '系统设计', 0], ['questions', '候选人反问', 70]];
const talk = [
  ['intro', '先用一分钟介绍你自己，再说说订单助手里你负责哪一块。', '我负责订单工具的超时重试和幂等处理，队友做的是对话和前端。', 'clear'],
  ['project', '看下面的`dispatch_order_job`。消息已经发出去了，数据库却没提交成功，收到消息的一方会遇到什么？', '应该会查不到这笔订单，然后报错。具体我没测过。', 'partial'],
  ['project', '消息队列不参加数据库事务，你说的事务管得到它吗？', '这个我不太确定，可能管不到。', 'unsure'],
  ['knowledge', '同一条消息同时到达两个实例，哪些结果可能不同？', '两个实例都会先查一次，都没查到就都去写。加了唯一索引，后写的会失败，再回读第一条的结果。', 'clear'],
  ['code', '同一个请求号重复投递时只执行一次，参数不同要报冲突。你怎么写？', '我用字典记录请求号和参数指纹，命中且一致就返回旧结果。', 'partial'],
  ['resume', '“重复请求只创建一笔订单”，这个结论是怎么验证的？', '我写了个脚本连续发两次同样的请求，数据库里只有一条。没有并发测过。', 'partial'],
  ['questions', '你有什么想问我的吗？', '新人入职后前三个月一般做什么？'],
];
const source = `def handle(store, request_id, payload):
    seen = store.get(request_id)
    if seen and seen.fingerprint == hash_payload(payload):
        return seen.result
    store[request_id] = Record(hash_payload(payload), run(payload))
    return store[request_id].result`;
const notes = { clear: '说清了做法，也说了为什么这么选。', partial: '方向对，但没说怎么证明它成立。', unsure: '这一问没有给出判断。' };
export const id = (n, kind) => (kind + n).padEnd(32, '0');
export const sid = id(1, 'b'), older = id(2, 'b');

/** 一场问答齐全、有结论的面试，加上更早的一场。times把每一问重复几遍，tail接在问题和回答后面。 */
export function fullReport(base, { times = 1, tail = '' } = {}) {
  const data = structuredClone(base), line = data.interview_timelines[0];
  const spread = talk.flatMap((row) => Array.from({ length: times }, () => row));
  const rows = (list, session, kind) => list.map(([stage, question, answer], i) => ({
    turn_id: id(i + 1, kind), session_id: session, stage_id: stage, stage_title: stages.find((s) => s[0] === stage)[1], host: '技术面试官',
    question: question + tail, answer: answer + tail, followup_question: list[i + 1]?.[1] || '', next_action: list[i + 1] ? 'clarify' : 'finish',
    answer_position: stage === 'questions' ? null : i + 1, interaction_mode: 'text', decision: { intent: stage === 'questions' ? 'ask_employer' : 'ask', reason: '还没说怎么验证。' },
    ...(stage === 'questions' ? { reply_source: 'unknown', followup_topic: 'onboarding' } : {}),
  }));
  const now = rows(spread, sid, 'a'), past = rows(talk.slice(0, 3), older, 'd');
  const code = now.find((t) => t.stage_id === 'code'), origin = now[now.indexOf(code) - 1];
  const receipt = { attempt_id: id(1, 'e'), session_id: sid, mode: 'code', question: code.question, passed: false };
  origin.challenge_receipt = receipt;
  Object.assign(code, { parent_turn_id: origin.turn_id, return_receipt_id: receipt.attempt_id });
  const attempt = { id: receipt.attempt_id, title: '处理作业重复投递与冲突', task_id: 'dup-jobs', execution: 'completed', passed: false, passed_count: 5, total_count: 7,
    feedback: '参数不同时没有报冲突。', review_phase: 'practice', submitted_source: source, entry_source: 'interview', challenge_turn_id: origin.turn_id, challenge_receipt: receipt,
    tests: [{ name: '同号不同参要报冲突', passed: false, expected_preview: 'Conflict', actual_preview: '{"order": 2}' }],
    human_post_edit_diff: '@@ -3,2 +3,2 @@\n-    if seen and seen.fingerprint == hash_payload(payload):\n+    if seen:' };
  const review = (t) => ({ turn_id: t.turn_id, source_diff: null, sources: [], practice_prompt: t.question, answers: [], attempts: t === origin ? [attempt] : [], elective_retests: [], lab_choices: [] });
  data.turns = [...past, ...now];
  data.interview_review = { turns: data.turns.map(review), other_attempts: [] };
  const plan = { ...line.plan, stages: stages.map(([key, title]) => ({ id: key, title, minutes: 5, opening: '' })) };
  const entry = (session, hour, history) => ({ ...line, plan, session_id: session, events: [], stage_history: history,
    started_at: `2026-12-2${hour}:00:00Z`, finished_at: `2026-12-2${hour}:40:00Z` });
  data.interview_timelines = [entry(older, '1T03', []), entry(sid, '2T05', stages.filter((s) => s[2]).map(([key, , seconds]) => ({ id: key, seconds, turns: 1, status: 'completed' })))];
  const reading = Object.values(data.session_readings)[0];
  data.session_readings = { [older]: { ...reading, evidence: {}, next_practice: undefined },
    [sid]: { ...reading, next_practice: undefined, evidence: Object.fromEntries(now.map((t) => [t.turn_id, { history: [], code: [], project: { name: '订单助手', position: 0, ownership: 'confirmed', duty: '超时重试和幂等处理', corrected: false } }])) } };
  const at = (t) => ({ turn_id: t.turn_id, quote: t.answer, offset: 0, stage: t.stage_id });
  const point = (stage, kind, note, practice = '', say = '') => { const t = now.findLast((row) => row.stage_id === stage); return { ...at(t), excerpt: t.answer.slice(0, 40), kind, note, practice, know: '', say, variant: '' }; };
  const conclusion = (level, headline, basis, clear, partial, unsure) => ({ level, headline, basis, counts: { clear, partial, missing: 0, unsure, void: 0 } });
  data.session_feedback = [
    { session_id: older, version: 'feedback-v2', failures: [], turns: [], points: [], conclusion: conclusion('short', '只有2问能评，还看不出能不能过', '能评的2问里：1问讲清了，1问缺关键一步。', 1, 1, 0) },
    { session_id: sid, version: 'feedback-v2', failures: [], conclusion: conclusion('close', '有机会过，但有几处会被追住', '能评的6问里：2问讲清了，3问缺关键一步，1问没答出来。', 2, 3, 1),
      turns: now.filter((t) => t.stage_id !== 'questions').map((t) => { const grade = talk.find((row) => t.question.startsWith(row[1]))[3]; return { ...at(t), grade, skill: 'tools', note: notes[grade] }; }),
      points: [point('project', 'gap', '发消息和写库是两个系统，一个事务管不住。', '画出两种先后顺序，各写一句失败时会怎样。', '事务只管数据库。我会把待发消息和订单一起落库，再由后台任务发出。'),
        point('resume', 'gap', '只在前后两次请求时验证过，没有同时发过。', '用两个线程同时发同一个请求号。'),
        point('knowledge', 'keep', '把先查再写的空当说清楚了。')] }];
  data.session_notes = [oldNotes(now)];
  data.session_markdown = { [sid]: '# 面试复盘', [older]: '# 面试复盘' };
  return data;
}
/** 旧版教练建议。新结论在的时候它不该出现。 */
const oldNotes = (now) => ({ session_id: sid, schema_version: 'episode_review-v7', reviewed_turns: now.map((t) => t.turn_id), related_turns: [],
  strength_turn: now[3].turn_id, strength_quote: '再回读第一条的结果。', strength: '把冲突之后怎么办也说了。', priority_turn: now[1].turn_id,
  priority: '先说清为什么查不到，再说怎么处理。', next_step: '在提交前暂停一秒，重放一次。', example: null });
/** 只有当时教练建议的旧场次。 */
export function oldReport(base) {
  return { ...fullReport(base), session_feedback: [] };
}
/** 连时间线和环节都没有的早期记录。 */
export function earlyReport(base) {
  const data = fullReport(base);
  const turns = data.turns.filter((t) => t.session_id === sid).slice(0, 3)
    .map(({ turn_id, session_id, question, answer, followup_question }) => ({ turn_id, session_id, question, answer, followup_question, summary: '方向对，验证方法还可以再具体。' }));
  return { ...data, turns, interview_timelines: [], session_feedback: [], session_notes: [], session_readings: {}, interview_review: { turns: [], other_attempts: [] } };
}
