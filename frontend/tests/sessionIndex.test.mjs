import test from 'node:test'
import assert from 'node:assert/strict'
import { SESSION_KINDS, sessionIndex } from '../src/product/sessionIndex.ts'

const role = { profile: { role: '后端开发' } }
const report = {
  turns: [{ turn_id: 't', session_id: 'orphan' }],
  interview_timelines: [
    { session_id: 'a', started_at: '2026-12-21T10:00:00Z', finished_at: '2026-12-21T10:30:00Z', plan: role },
    { session_id: 'b', finished_at: '2026-12-21T11:00:00Z', plan: { ...role, material: { rehearsal: { branch: true } } } },
    { session_id: 'c', plan: { ...role, context_selection: { mode: 'practice' } } },
  ],
}

test('自己起的标题顶替类型和岗位，场次编号和时间还在', () => {
  const plain = sessionIndex(report)
  assert.match(plain.at(-1).label, /^第1场 · 面试 · 后端开发 · 开始 /)
  const titled = sessionIndex({ ...report, session_titles: { a: '一面前测' } })
  assert.match(titled.at(-1).label, /^第1场 · 一面前测 · 开始 /)
  assert.equal(titled.at(-1).title, '一面前测')
  assert.deepEqual(titled.slice(0, -1), plain.slice(0, -1), '别的场次不受影响')
})

test('没有标题时按怎么开的来叫，早先的零散记录也有名字', () => {
  assert.deepEqual(sessionIndex(report).map(s => s.label.split(' · ')[1]), ['面试', '专项练习', '从原题再面', '面试'])
  assert.deepEqual(Object.keys(SESSION_KINDS).sort(), ['branch', 'challenge', 'continuation', 'interview', 'practice', 'rehearsal', 'sprint'])
})
