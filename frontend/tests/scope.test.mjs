import test from 'node:test'
import assert from 'node:assert/strict'
import { assign, owns, reassign, sentences } from '../src/product/scope.ts'

test('认领一句只移动这一句', () => {
  const p = { contribution: '我负责评测。', exclusions: '', unstated: '缓存命中率九成；登录模块是AI写的' }
  assert.equal(assign(p, 'unstated', '缓存命中率九成', 'mine'), true)
  assert.equal(p.contribution, '我负责评测；缓存命中率九成')
  assert.deepEqual(sentences(p.unstated), ['登录模块是AI写的'])
})

test('划给别人写进本项目的限制', () => {
  const p = { contribution: '', shared: '我们搭了网关' }
  assign(p, 'shared', '我们搭了网关', 'others')
  assert.equal(p.exclusions, '我们搭了网关')
  assert.equal(p.shared, '')
})

test('目标栏装不下时原句不丢', () => {
  const p = { contribution: '', exclusions: '字'.repeat(498), unstated: '这句很重要' }
  assert.equal(assign(p, 'unstated', '这句很重要', 'others'), false)
  assert.equal(p.unstated, '这句很重要')
})

test('一次认领几条之后，仍能单条划走或放回', () => {
  const p = { contribution: '我负责评测。', exclusions: '', unstated: '缓存命中率九成；登录模块是AI写的。；写了压测脚本' }
  for (const line of sentences(p.unstated)) assert.ok(assign(p, 'unstated', line, 'mine'))
  assert.equal(p.unstated, '')
  assert.ok(['缓存命中率九成', '登录模块是AI写的。', '写了压测脚本'].every(line => owns(p, line)))
  assert.ok(reassign(p, '登录模块是AI写的。', 'others'))
  assert.ok(reassign(p, '写了压测脚本', 'unstated'))
  assert.deepEqual([p.contribution, p.exclusions, p.unstated], ['我负责评测。；缓存命中率九成', '登录模块是AI写的。', '写了压测脚本'].map((x, i) => i ? x : '我负责评测；缓存命中率九成'))
  assert.equal(owns(p, '写了压测脚本'), false)
})
