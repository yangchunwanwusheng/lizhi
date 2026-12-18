import test from 'node:test'
import assert from 'node:assert/strict'
import { vocabularyHints } from '../src/spokenVocabulary.ts'

test('a confirmed personal term can resolve adjacent homophones without changing the input',()=>{
  const speech='我只负责公担检索的效果评估'
  assert.deepEqual(vocabularyHints(speech,['我负责工单检索。']),[{start:4,heard:'公担',term:'工单'}])
  assert.deepEqual(vocabularyHints(speech,['我负责工单检索。','我负责公担检索。']),[])
  assert.deepEqual(vocabularyHints('公担',['工单检索']),[])
  assert.deepEqual(vocabularyHints(speech,['检索系统']),[])
  assert.deepEqual(vocabularyHints('我做了工单检索',['我做了工单检索']),[])
})
test('negation, numbers, tone changes and ambiguous spelling are left for manual review',()=>{
  assert.deepEqual(vocabularyHints('并布参与索引',['并不参与索引']),[])
  assert.deepEqual(vocabularyHints('合计有十个样本',['合计有时个样本']),[])
  assert.deepEqual(vocabularyHints('重视次数',['重试次数']),[])
  assert.deepEqual(vocabularyHints('公担检索',['工单检索','公单检索']),[])
  assert.deepEqual(vocabularyHints('检索'.repeat(650),['检索项目']),[])
})
