import type { InterviewTurn } from './api'

// 只有服务端回执和原轮次相符才能并排展示。一次训练通过不代表原仓库通过。
export function returnedEvidence(turn: InterviewTurn | undefined, turns: InterviewTurn[]) {
  if (!turn?.session_id) return
  const review = turn.challenge_receipt ? undefined : turn.previous_assessment_review
  const owner = review
    ? turns.find(t => t.turn_id === review.turn_id && t.session_id === turn.session_id)
    : turn
  const receipt = owner?.challenge_receipt
  if (!owner || !receipt?.attempt_id || (receipt.session_id && receipt.session_id !== turn.session_id)) return
  if (review && review.receipt_id !== receipt.attempt_id) return

  const sameScope = owner.assessment_snapshot?.startsWith('suite:') && receipt.run_snapshot?.startsWith('suite:')
    ? owner.assessment_snapshot === receipt.run_snapshot : undefined
  const focused = receipt.focused_case
  const observation = receipt.focus_test ?? (receipt.observations?.length === 1 ? receipt.observations[0] : undefined)
  const verified = sameScope && typeof receipt.suite_passed === 'boolean' &&
    (review?.prior_verdict === 'supported' || review?.prior_verdict === 'contradicted')
  const decision = review && (verified || review.change === 'unresolved') ? review.change : undefined
  const title = decision === 'retract' ? '面试官已撤回原判' : decision === 'confirm' ? '面试官维持原判'
    : review || sameScope === false ? '原判未决' : '已回到面试'
  const scope = sameScope === false ? '源码或检查条件已变，这次运行不能用来改判。'
    : sameScope === true ? '与原判使用同一份源码和检查条件。' : '这次结果只对应本次提交。'
  const status = typeof receipt.suite_passed === 'boolean'
    ? (receipt.suite_passed ? '全部通过' : '有检查未通过')
    : observation ? (observation.passed ? '通过' : '未通过') : ''
  const prior = review?.prior_verdict
  let reason = decision ? review?.reason : undefined
  if (prior === 'supported' || prior === 'contradicted') {
    const premise = prior === 'supported' ? '我原先认同你的预测' : '我原先认为你的预测和源码不符'
    if (decision === 'retract') reason = premise + '，原样运行推翻了我的判断。'
    if (decision === 'confirm') reason = premise + '，原样运行证实了这一点。'
  }
  const comparison = focused || (observation?.expected_preview != null && observation.actual_preview != null
    ? { call: observation.name, predicted: observation.expected_preview } : undefined)
  return { owner, receipt, decision, title, scope, focused, observation, status, reason, comparison,
    rationale: decision && review?.reason !== reason ? review?.reason : undefined }
}

// 只将与服务端投递序列完全一致的那一行替换为表格。其他题面原样保留。
export function deliveryQuestion(question: string, turn?: InterviewTurn) {
  const decision = turn?.evidence_decision
  const records = decision?.deliveries
  if (decision?.action !== 'retry_probe' || !records?.length || turn?.verify_prompt?.question !== question) return
  const [context, sequence, prompt, extra] = question.split('\n')
  if (!prompt || extra !== undefined || sequence !== records.map(row => '(' + row.join(', ') + ')').join(' → ')) return
  return {
    context: context.replace(/按（任务，请求ID，内容指纹）依次送入：$/, ''),
    prompt: prompt.replace(/也可以直接解释，或更正我的理解。$/, ''),
    records, corrected: decision.origin === 'candidate',
  }
}
