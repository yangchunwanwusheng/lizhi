import type { StudioReport } from '../api'

type Timeline = StudioReport['interview_timelines'][number]

/** 这一场是怎么开的。投递列表用后端给的种类取同一份叫法。 */
export const SESSION_KINDS = {
  interview: '面试', rehearsal: '原题加练', branch: '从原题再面', practice: '专项练习',
  continuation: '下一面', sprint: '单轮专项', challenge: '项目快问',
}

function kindOf(t?: Timeline): keyof typeof SESSION_KINDS {
  const plan = t?.plan
  const rehearsal = plan?.material?.rehearsal
  if (rehearsal) return rehearsal.branch ? 'branch' : 'rehearsal'
  const mode = plan?.context_selection?.mode
  if (mode === 'practice' || mode === 'continuation') return mode
  const format = plan?.live?.kind
  return format === 'sprint' || format === 'challenge' ? format : 'interview'
}

function timeLabel(t?: Timeline) {
  for (const [label, stamp] of [['开始', t?.started_at], ['结束', t?.finished_at]]) {
    if (!stamp) continue
    const date = new Date(stamp)
    if (!Number.isFinite(date.getTime())) continue
    return label + ' ' + date.toLocaleString('zh-CN', {
      month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
    })
  }
  return ''
}

/** 同一投递先按完整时间线编号，过滤只影响可选范围。孤立的历史答题记录仍可回看。自己起的标题顶替类型和岗位。 */
export function sessionIndex(report?: StudioReport) {
  const timeline = new Map((report?.interview_timelines || []).map(s => [s.session_id, s]))
  const ids = new Set(timeline.keys())
  for (const turn of report?.turns || []) if (turn.session_id) ids.add(turn.session_id)
  return Array.from(ids, (sid, index) => {
    const entry = timeline.get(sid)
    const title = report?.session_titles?.[sid] || ''
    const label = [
      '第' + (index + 1) + '场', ...(title ? [title] : [SESSION_KINDS[kindOf(entry)], entry?.plan?.profile?.role]), timeLabel(entry),
    ].filter(Boolean).join(' · ')
    return { sid, label, title, eligible: !!entry?.finished_at && !entry.plan?.material?.rehearsal }
  }).reverse()
}
