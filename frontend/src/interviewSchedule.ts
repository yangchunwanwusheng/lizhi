import type { InterviewProfile, StageChoice } from './api'

export function isPractice(id: string) {
  return id === 'code' || id === 'vibe'
}

/** 快练只沿用用户已选的实战方式，不把移除的环节加回来。 */
export function projectSchedule(stages: StageChoice[]) {
  const practical = stages.filter(s => isPractice(s.id))
  const questions = stages.some(s => s.id === 'questions')
  const minutes = practical.length > 1 ? 6 : 8
  return [
    { id: 'project', minutes: 20 - practical.length * minutes - (questions ? 2 : 0) },
    ...practical.map(s => ({ id: s.id, minutes })),
    ...(questions ? [{ id: 'questions', minutes: 2 }] : []),
  ]
}

/** 排除已移除的实战后按原有权重分配空出的分钟，保留用户设置的总时长。 */
export function withoutStages(stages: StageChoice[], removed: Set<string>) {
  const remaining = stages.filter(s => !removed.has(s.id))
  if (!remaining.length || remaining.length === stages.length) return remaining
  const sum = (items: StageChoice[]) => items.reduce((n, item) => n + item.minutes, 0)
  const total = sum(remaining)
  const extra = sum(stages) - total
  let used = 0
  let allocated = 0
  return remaining.map(s => {
    used += s.minutes
    const end = Math.round(extra * used / total)
    const minutes = s.minutes + end - allocated
    allocated = end
    return { id: s.id, minutes }
  })
}

export function planDraftKey(mission: string, scan?: string) {
  return 'pp_interview_draft:plan:' + JSON.stringify([mission, scan])
}

export interface ScheduleDraft {
  profile: InterviewProfile
  useScan: boolean
  target: number
  selected: StageChoice[]
  removed: string[]
}

export function readSchedule(value: string | null, initial: InterviewProfile): ScheduleDraft | undefined {
  if (!value) return
  let data
  try { data = JSON.parse(value) } catch { return }
  if (!data?.profile || typeof data.useScan !== 'boolean' || !Number.isInteger(data.target) ||
    data.target < 1 || data.target > 300 || !Array.isArray(data.selected) || !Array.isArray(data.removed)) return
  const profile = { ...initial }
  for (const key of Object.keys(initial) as (keyof InterviewProfile)[]) {
    if (typeof data.profile[key] !== typeof initial[key]) return
    Object.assign(profile, { [key]: data.profile[key] })
  }
  const selected: StageChoice[] = []
  for (const item of data.selected) {
    if (typeof item?.id !== 'string' || !Number.isInteger(item.minutes) || item.minutes < 1 ||
      item.minutes > 300 || selected.some(s => s.id === item.id)) return
    selected.push({ id: item.id, minutes: item.minutes })
  }
  return { profile, selected, target: data.target, useScan: data.useScan, removed: data.removed.filter(isPractice) }
}
