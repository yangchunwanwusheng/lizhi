import type { InterviewTurn } from './api'

// 只关联这次点击与落库的那一轮。授权、版本检查和防重仍在服务端。
export function submissionId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
}

export function hasSubmission(turns: InterviewTurn[], id: string, sessionId: string | undefined, revision: number | undefined) {
  return Boolean(sessionId && revision !== undefined && turns.some(t =>
    t.session_id === sessionId && t.session_revision === revision + 1 && t.client_submission_id === id,
  ))
}

export type ProjectDraft = {
  answer: string
  rule?: 'confirm' | 'correct'
  prediction: string
  topic: string
  confirmRun: boolean
  uncertain: string[]
}

export function remainingUncertain(value: unknown, answer: string): string[] {
  return Array.isArray(value) ? value.filter((s: unknown) =>
    typeof s === 'string' && s.length > 0 && s.length <= 32 && answer.includes(s)).slice(-6) : []
}

export function readProjectDraft(value: string | null): ProjectDraft {
  const empty: ProjectDraft = { answer: '', prediction: '', topic: '', confirmRun: false, uncertain: [] }
  if (!value) return empty
  let saved
  try { saved = JSON.parse(value) } catch { return empty }
  if (!saved || typeof saved.answer !== 'string') return empty
  const answer = saved.answer
  return {
    answer,
    rule: saved.rule === 'confirm' || saved.rule === 'correct' ? saved.rule : undefined,
    prediction: typeof saved.prediction === 'string' && saved.prediction.length <= 120 ? saved.prediction : '',
    topic: typeof saved.topic === 'string' ? saved.topic : '',
    // 刷新可以带回预测值。运行和邀请的授权不能由缓存代替。
    confirmRun: saved.confirmRun === true,
    uncertain: remainingUncertain(saved.uncertain, answer),
  }
}
