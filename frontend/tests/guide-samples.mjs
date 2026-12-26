// 固定样例：接口还没接好时，按约定字段造出答疑、提示、换档、案卷和面法的样子。只给测试脚本用，正式页面不引用。
// 内容都是编的，不是真实候选人的材料，也不是模型的输出。
const OPENING = '同一个下单请求连着来两次，你怎么保证只建一笔订单？';

export const APPROACHES = [
  { id: 'ap1', knob: 'one_question', line: '一次只问一件事，等你答完再问下一件', why: '两问连着来时，你只答了后一问', state: 'on',
    quotes: ['你刚才两个问题我只记得后面那个'], session_id: 'SID',
    trial: { wins: 2, ties: 1, losses: 0, before: '重复请求怎么处理，失败了怎么重试，超时又怎么算？', after: '先只说重复请求：第二次来的时候，你怎么认出它来过？' } },
  { id: 'ap2', knob: 'open_with', line: '先让你说思路，再往代码里问', why: '一上来问细节时，你会先停很久', state: 'on',
    quotes: ['我先说一下大概怎么想的吧'], session_id: 'SID',
    trial: { wins: 2, ties: 0, losses: 1, before: '你这张表的唯一索引建在哪几列上？', after: '先不看表，你打算靠什么认出这是同一笔下单？' } },
  { id: 'ap3', knob: 'hint_first', line: '答不上来时先给一条线索，不急着换题', why: '', state: 'off', quotes: ['给我一点提示我应该能想起来'], session_id: 'SID', trial: null },
  { id: 'ap4', knob: 'tone', line: '语气更直接一些', why: '两种问法比下来差不多，照旧更稳妥', state: 'rejected', quotes: [], session_id: 'SID' },
  { id: 'ap5', knob: 'lead', line: '先让你说结论，再问为什么', why: '你先铺垫背景时，结论常常没来得及说', state: 'trying', quotes: ['结论我放在最后说吧'], session_id: 'SID', trial: null,
    tryout: { notice: '', ask: false, tries: [] } },
  { id: 'ap6', knob: 'sketch', line: '先让你说清步骤，再往下问', why: '步骤没说完就被追问时，你会停下来', state: 'trying', quotes: ['我还是习惯先把步骤捋一遍'], session_id: 'OLD', trial: null,
    tryout: { notice: '这场先试一种新问法：先让你说清步骤，再往下问。试完由你定要不要留。', ask: true, tries: [{ session_id: 'SID', used: { asked: 3, clear: 2, half: 1, stuck: 0, unclear: 0 }, plain: { asked: 2, clear: 0, half: 1, stuck: 1, unclear: 0 } }] } },
];
/** 开场前和面试里给他看的那句，整句由服务给。 */
export const NOTICE = { id: 'ap6', line: '先让你说清步骤，再往下问', notice: '这场先试一种新问法：先让你说清步骤，再往下问。试完由你定要不要留。' };
/** 这一场试完的样子：两种问法各问了哪几问，答得怎么样。 */
export const TRYOUT = (state = 'trying', can = ['keep', 'drop']) => ({ id: 'ap6', line: '先让你说清步骤，再往下问', why: '步骤没说完就被追问时，你会停下来', quotes: ['我还是习惯先把步骤捋一遍'], state, can,
  used: { asked: 3, clear: 2, half: 1, stuck: 0, unclear: 0 }, plain: { asked: 2, clear: 0, half: 1, stuck: 1, unclear: 0 },
  rows: [
    { question: '一笔下单请求从进来到返回，你按顺序说说经过哪几步？', used: true, went: 'clear' },
    { question: '并发的两次请求同时到了，`create_order`里先发生什么、后发生什么？', used: false, went: 'half' },
    { question: '先把重试的步骤说一遍，再说哪一步可能重复。', used: true, went: 'clear' },
    { question: '为什么唯一索引能挡住重复写入，挡不住的是哪一种？', used: false, went: 'stuck' },
    { question: '你先说说补发消息分几步，我再往下问。', used: true, went: 'half' },
  ], note: '只有一场，问的也不多，只当参考。', verdict: '照新问法问的3问里，你有2问讲清了；照原来问的2问里，有1问没说上来。' });
export const LEARNING = {
  tryout: { state: 'none', tryout: TRYOUT() },
  running: { state: 'running', step: 'trying', found: [], kept: [], dropped: [] },
  done: { state: 'done', found: [{ id: 'ap1' }, { id: 'ap2' }, { id: 'ap4' }], kept: [{ id: 'ap1' }, { id: 'ap2' }],
    dropped: [{ line: '语气更直接一些', why: '两种问法比下来差不多，照旧更稳妥' }, { line: '反问环节留短一点', why: '反问时间是留给你的，不能缩短' }], noted: [{ id: 'note:1', line: '记下了你说的“我更习惯先画图再讲”，下一场面试官看得到。' }], trying: [{ id: 'ap5', line: '先让你说结论，再问为什么' }] },
  failed: { state: 'failed', reason: '这一场只答了一问，看不出习惯。', found: [], kept: [], dropped: [] },
  none: { state: 'none' },
};
export const CASEFILE = () => ({ budget: { limit: 6000, used: 2380 }, groups: [
  { kind: 'resume', title: '简历', items: [
    { id: 'c1', title: '实习：订单中台', text: '负责下单接口的重复请求处理，用请求号去重，压测下重复建单从每千次3笔降到0笔。和一位后端同学一起完成，消息补发由对方负责。上线后跟了两周的告警，补了三条边界用例。', source: '简历第1页', state: 'on', at: '2026-12-20T03:00:00Z', editable: true },
    { id: 'c2', title: '技能', text: 'Python、FastAPI、PostgreSQL、Redis', source: '简历第1页', state: 'on', at: '2026-12-20T03:00:00Z', editable: true } ] },
  { kind: 'employer', title: '意向公司', items: [
    { id: 'c3', title: '云上仓储', text: '做仓储调度系统，团队二十人左右。', source: { label: '公司官网', url: 'https://example.com/about' }, state: 'on', at: '2026-12-21T03:00:00Z', editable: true } ] },
  { kind: 'posting', title: '招聘信息', items: [
    { id: 'c4', title: '后端开发工程师', text: '岗位职责：负责异步任务调度，处理重试、超时和重复消息。\n任职要求：熟悉一种后端语言，理解数据库事务和消息队列。', source: '你贴的原文', state: 'on', at: '2026-12-21T03:00:00Z', editable: true } ] },
  { kind: 'repository', title: '开源项目', items: [
    { id: 'c5', title: 'order-helper', text: '你做的部分：请求去重和重试。看了18个文件，能问到的有app/retry.py和app/orders.py。', source: { label: 'github.com/someone/order-helper', url: 'https://github.com/someone/order-helper' }, state: 'on', at: '2026-12-22T03:00:00Z', editable: false },
    { id: 'c6', title: 'old-crawler', text: '早期的爬虫练习。', source: 'github.com/someone/old-crawler', state: 'muted', at: '2026-12-22T03:00:00Z', editable: false } ] },
  { kind: 'past', title: '往期面试', items: [
    { id: 'past', title: '把往期面试带给面试官', text: '打开后，下一问起会按相关程度带上你以前讲过的内容。', source: {}, state: 'muted', at: '', editable: false, actions: ['mute', 'use'] },
    ...Array.from({ length: 6 }, (_, n) => ({ id: 'past:' + n, title: ['超时以后怎么决定要不要重试？', '重复请求怎么认出来？', '压测是怎么做的？'][n % 3], text: '第' + (n + 1) + '段原话：先看错误能不能恢复，再看试过几次。', source: { label: '往期面试' }, state: 'muted', at: n < 4 ? '2026-12-22T03:00:00Z' : '2026-12-20T03:00:00Z', editable: true, actions: ['use', 'correct', 'forget'], ...(n === 1 ? { note: '当时没讲清' } : {}) })),
    { id: 'gap:1', title: '以前想错的一处', text: '你以为：超时一定没成功\n实际上：可能已经成功，只是没回来', source: { label: '重试' }, state: 'muted', at: '2026-12-22T04:00:00Z', editable: false, actions: ['mute', 'use'] },
    { id: 'c7', title: '上一场没说清的重试条件', text: '你说“超时就重试”，没说重试几次、什么时候放弃。', source: '第1场第4问', state: 'on', at: '2026-12-23T03:00:00Z', editable: false } ] },
  { kind: 'persona', title: '画像', items: [
    { id: 'n0', title: '写给面试官的话', text: '我说话慢，别急着打断我。', source: { label: '你写的' }, state: 'next', note: '这一场已经开始，从下一场起用。', at: '2026-12-24T03:00:00Z', editable: true, actions: ['mute', 'use', 'correct', 'forget'] },
    { id: 'c8', title: '讲之前要先想一会', text: '你说过“给我十秒想一下”。', source: '你自己说的', state: 'on', at: '2026-12-23T03:00:00Z', editable: true },
    { id: 'c9', title: '不熟悉前端', text: '', source: '第1场第2问', state: 'withdrawn', at: '2026-12-23T03:00:00Z', editable: false } ] },
] });

const CHECK = { id: 'k1', kind: 'fails', text: '金额是0也会去请求下单接口', quote: '金额是0的时候也会照样去请求下单接口', when: ['amount是0'], observed: '返回None，没有调用post_order', scene: '金额填0再下单', outcome: '直接返回空，没有去请求下单接口', duel_id: 'd1', board_id: 'b1', entry: 'create_order', altered: false, turn_id: 's1' };
/** 旁边那一小行：正在听、正在跑、跑完了还没说。 */
export const PROGRESS = { items: [{ id: 'k1', text: CHECK.text, entry: 'create_order', altered: false, turn_id: 's1', state: 'running' }], listening: false, most: 2 };
/** 复盘时再读同一份进度：k9派去跑了，没有结论。 */
export const SENT = { items: [...['k1', 'k2', 'k3'].map((id) => ({ id, text: CHECK.text, turn_id: 's1', state: 'told' })), { id: 'k9', text: '判断反过来以后，第一次失败就不会再重试', turn_id: 's1', state: 'told' }], listening: false, most: 2 };
export const REPORT_CHECKS = (turn) => [
  { ...CHECK, turn_id: turn, told: true, verdict: 'right', said: '前面先判断了金额，是0就提前返回了。', answer_turn: turn },
  { ...CHECK, id: 'k2', kind: 'holds', text: '同一个请求号来第二次会返回旧订单', quote: '同一个请求号再来一次，返回的还是旧订单', when: [], observed: '', scene: '', outcome: '', turn_id: turn, told: true, verdict: '', said: '', answer_turn: '' },
  { ...CHECK, id: 'k3', kind: 'partial', altered: true, text: '超时都会重试', quote: '超时了都会再试一次', when: ['已经试了3次'], observed: '抛出TimeoutError', scene: '已经试过3次再超时', outcome: '不再重试，直接报错。前后返回的是' + Array.from({ length: 24 }, (_, n) => '第' + (n + 1) + '次等了' + (n + 1) * 2 + '秒').join('、'), turn_id: turn, told: false, verdict: '', said: '', answer_turn: '' },
];

const REFS = [{ id: 'c1', kind: 'resume', title: '实习：订单中台' }, { id: 'c7', kind: 'past', title: '上一场没说清的重试条件' }];
/** 把一场真实的离线面试改成某一幕。只改答问记录和场次上的新字段，其余照旧。 */
export function stage(state, scene) {
  const session = state.interview_session, base = session?.agenda;
  if (!base || !scene) return state;
  // 开场留在自我介绍，其余几幕放到第二段。
  const at = { ...base, index: scene === 'opening' ? 0 : Math.min(1, base.plan.stages.length - 1) };
  const here = at.plan.stages[at.index].id;
  const row = (id, extra) => ({ turn_id: id, session_id: session.session_id, mission_id: state.mission?.id, stage_id: here, probe_id: 'stage-' + here, question: OPENING, answer: '',
    followup_question: '', next_action: 'clarify', verdict: 'partial', premise_status: 'none', summary: '', strengths: [], gaps: [], evidence_ids: [], quote_alignments: [], rejected_false_gaps: [], uncertainty: '', next_step: '', ...extra });
  const said = row('s1', { question: '先介绍一下你做过的订单项目。', answer: '我在订单中台实习，负责下单接口的重复请求处理。因为用户会连点两次，所以我用请求号先查一遍，处理过就返回旧结果。压测里重复建单从每千次3笔降到了0笔。', followup_question: OPENING, decision: { case_refs: REFS } });
  const stuck = row('s2', { control: true, control_label: '说不上来', control_text: '这个一下想不起来。', followup_question: '先不管并发。第二次请求到的时候，你手上有什么东西能认出它和第一次是同一笔？', decision: { help: { level: 1, asked: false }, reply: '先不管并发。', case_refs: REFS } });
  const third = row('s3', { answer: '用请求号，建个唯一索引，第二次插入会失败，我就把第一次的结果查出来返回。', question: stuck.followup_question, assisted: { level: 1 }, followup_question: '如果第一次还没写完，第二次就来查了，你会返回什么？', decision: { tempo: { gear: 'deep', why: '这一块你讲得具体', changed: true }, case_refs: REFS.slice(0, 1) } });
  const control = (id, extra) => row(id, { control: true, next_action: 'control', ...extra });
  const scenes = {
    opening: [],
    question: [said],
    hint: [said, stuck],
    worked: [said, stuck, control('s4', { next_action: 'clarify', question: stuck.followup_question, control_label: '直接讲给我听', followup_question: '好比取快递：柜子只认取件码，同一个码来第二次，柜门不会再开一回，只告诉你已经取走。请求号就是取件码，先占住这个号的人才去建单。换成退款接口，你会拿什么当这个码？', decision: { reply: '好比取快递：柜子只认取件码，同一个码来第二次，柜门不会再开一回，只告诉你已经取走。请求号就是取件码，先占住这个号的人才去建单。', help: { level: 3, asked: true } } })],
    explain: [said, control('s4', { control_label: '你们团队多大？', control_text: '你们团队多大？', followup_question: '招聘信息里写的是二十人左右，做仓储调度。更细的分工材料里没写，面试时可以直接问对方。回到刚才那题，' + OPENING, decision: { reply: '招聘信息里写的是二十人左右，做仓储调度。更细的分工材料里没写，面试时可以直接问对方。', explain: { kind: 'employer', source: 'material' } } })],
    deep: [said, stuck, third],
    told: [said, row('s4', { answer: '金额是0的时候也会照样去请求下单接口。', live_check: CHECK, decision: { intent: 'ask' }, followup_question: '回头说一句，刚才你说“金额是0也会去请求下单接口”。我真跑了一下，金额填0再下单，直接返回空，没有去请求下单接口。你看看是哪一步让它这样的？' })],
    goodbye: [said, row('s4', { answer: '没有别的问题了。', next_action: 'finish', followup_question: '今天就聊到这里，谢谢你的时间。' })],
    holds: [said, row('s4', { answer: '同一个请求号再来一次，返回的还是旧订单。', live_check: { ...CHECK, id: 'k2', kind: 'holds', text: '同一个请求号来第二次会返回旧订单', quote: '同一个请求号再来一次，返回的还是旧订单', when: [], observed: '', scene: '', outcome: '' }, followup_question: '刚才你说“同一个请求号来第二次会返回旧订单”，我跑了一下，确实是这样。如果第一次还没写完，第二次就来查了，你会返回什么？' })],
  };
  const rows = scenes[scene === 'paused' || scene === 'back' ? 'deep' : scene];
  return {
    ...state,
    counterfactual_turns: [...state.counterfactual_turns.filter((t) => t.session_id !== session.session_id), ...rows],
    interview_session: { ...session, agenda: at, status: scene === 'paused' ? 'paused' : session.status,
      tempo: { gear: rows.includes(third) ? 'deep' : 'steady', why: '' },
      tryout: NOTICE,
      approaches: APPROACHES.filter((a) => a.state === 'on').map(({ id, line }) => ({ id, line })),
      replans: rows.includes(third) ? [{ at: 420, stage_id: here, why: '自我介绍说得清楚', changes: [{ id: 'design', title: '系统设计', from: 6, to: 9 }] }] : [],
      outlook: { index: at.index, total: at.plan.stages.length, minutes_left: 14, next: at.plan.stages[at.index + 1]?.title || null } },
  };
}
