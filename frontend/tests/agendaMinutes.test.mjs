import test from 'node:test'
import assert from 'node:assert/strict'
import { splitMinutes } from '../src/product/agendaMinutes.ts'

const intro = (weight) => ({ weight, min_minutes: 3, max_minutes: 5 })
const plain = (...weights) => weights.map((weight) => ({ weight }))

test('自动分配时自我介绍保持三到五分钟，总时长不变', () => {
  for (const total of [15, 20, 30, 45, 60, 90]) {
    for (const others of [plain(6, 5, 3), plain(8, 9, 6, 5), plain(10, 3)]) {
      for (const weight of [1, 3, 6, 12]) {
        const parts = splitMinutes([intro(weight), ...others], total)
        assert.equal(parts.reduce((x, y) => x + y, 0), total)
        assert.ok(parts[0] >= 3 && parts[0] <= 5, JSON.stringify({ total, weight, parts }))
        assert.ok(parts.every((x) => Number.isInteger(x) && x >= 1))
      }
    }
  }
})

test('时间不够分时先保证每个环节都有一分钟', () => {
  // 与服务端 test_introduction_bounds_never_break_the_total 同一组数。
  assert.deepEqual(splitMinutes([intro(3), ...plain(6, 5)], 4), [2, 1, 1])
  assert.deepEqual(splitMinutes([intro(3), ...plain(6, 5)], 3), [1, 1, 1])
  assert.deepEqual(splitMinutes([intro(3)], 20), [20])
})

test('没有上下限的环节仍按权重分', () => {
  assert.deepEqual(splitMinutes(plain(1, 1, 2), 11), [3, 3, 5])
  // 自我介绍不在第一位也一样，其余环节的先后不变。
  const parts = splitMinutes([{ weight: 10 }, intro(1), { weight: 5 }], 30)
  assert.equal(parts[1], 3)
  assert.ok(parts[0] > parts[2])
})
