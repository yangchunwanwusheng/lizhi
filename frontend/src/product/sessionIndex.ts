import type { StudioReport } from '../api'

type Timeline = StudioReport['interview_timelines'][number]

function description(t?: Timeline) {
  const plan = t?.plan
  const rehearsal = plan?.material?.rehearsal
  if (rehearsal) return rehearsal.branch ? '从原题再面' : '原题加练'
  if (plan?.context_selection?.mode === 'practice') return '专项练习'
  if (plan?.context_selection?.mode === 'continuation') return '下一面'
  if (plan?.live?.kind === 'sprint') return '单轮专项'
  if (plan?.live?.kind === 'challenge') return '项目快问'
  return '面试'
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

/** 同一投递先按完整时间线编号，过滤只影响可选范围。孤立的历史答题记录仍可回看。 */
export function sessionIndex(report?: StudioReport) {
  const timeline = new Map((report?.interview_timelines || []).map(s => [s.session_id, s]))
  const ids = new Set(timeline.keys())
  for (const turn of report?.turns || []) if (turn.session_id) ids.add(turn.session_id)
  return Array.from(ids, (sid, index) => {
    const entry = timeline.get(sid)
    const label = [
      '第' + (index + 1) + '场', description(entry), entry?.plan?.profile?.role, timeLabel(entry),
    ].filter(Boolean).join(' · ')
    return { sid, label, eligible: !!entry?.finished_at && !entry.plan?.material?.rehearsal }
  }).reverse()
}
