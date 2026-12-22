import test from 'node:test'
import assert from 'node:assert/strict'
import { focusList, focusTradeoff, toggleFocus } from '../src/product/focus.ts'

test('第二项不覆盖第一项，再点一次取消', () => {
  let value = toggleFocus(toggleFocus('', '熟悉向量检索'), '了解幂等重试')
  assert.deepEqual(focusList(value), ['熟悉向量检索', '了解幂等重试'])
  value = toggleFocus(value, '熟悉向量检索')
  assert.deepEqual(focusList(value), ['了解幂等重试'])
})

test('最多五项', () => {
  const value = 'abcdef'.split('').reduce((all, c) => toggleFocus(all, '要求' + c), '')
  assert.equal(focusList(value).length, 5)
})

test('没排进环节的重点列出来', () => {
  assert.deepEqual(focusTradeoff('熟悉向量检索\n了解幂等重试', ['熟悉向量检索']),
    { covered: ['熟悉向量检索'], deferred: ['了解幂等重试'] })
})
