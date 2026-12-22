import test from 'node:test'
import assert from 'node:assert/strict'
import { assign, sentences } from '../src/product/scope.ts'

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
