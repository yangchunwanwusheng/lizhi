import test from 'node:test'
import assert from 'node:assert/strict'
import { sayQuestion, voiceFor, planUtterance, auditionText } from '../src/questionVoice.ts'

test('English and Mandarin questions use the installed voices, respecting a manual choice', () => {
  const both = {native:true,english:true,neural:true}
  assert.equal(voiceFor('What happens on a timeout?', 'auto', both), 'english')
  assert.equal(voiceFor('API超时后会发生什么？', 'auto', both), 'native')
  assert.equal(voiceFor('What did you test?', 'neural', both), 'neural')
  assert.equal(voiceFor('What did you test?', 'auto', {...both,english:false}), 'native')
  assert.equal(voiceFor('指标是什么？', 'auto', {...both,native:false}), 'neural')
  const local={...both,melo:true}
  assert.equal(voiceFor('我们从项目聊起吧。','auto',local),'melo')
  assert.equal(voiceFor('长题'.repeat(132),'auto',local),'melo')
  assert.equal(voiceFor('核对一下，是这样吗？','auto',local),'melo')
  assert.equal(voiceFor('核对一下，是这样吗？','steady',local),'steady')
  assert.equal(voiceFor('Who prepared the data?','auto',local),'english')
  assert.equal(sayQuestion('Agent 应用开发中的重试', 'melo'),'智能体应用开发中的重新尝试')
})

test('technical terms are read out on the Mandarin track only, preserving literal code', () => {
  const raw = '你说Top-5的Recall@5是82.5%，API返回了什么？`API = 12%2`'
  assert.equal(sayQuestion(raw, 'native'),'你说前5位的召回率是百分之82.5，A P I返回了什么？`API = 12%2`')
  assert.equal(sayQuestion(raw, 'english'),raw)
  for (const voice of ['melo', 'neural', 'steady']) {
    assert.equal(sayQuestion('这60%是Hit Rate@5还是Recall@5？', voice), '这百分之60是前5位的命中率还是前5位的召回率？')
    assert.equal(sayQuestion('Top 10的Precision @ 10和HitRate@5是否一致？', voice), '前10位的精确率和前5位的命中率是否一致？')
    assert.equal(sayQuestion('请看`Hit Rate@5`以及model_precision@5字段',voice), '请看`Hit Rate@5`以及model_precision@5字段')
  }
  assert.equal(sayQuestion('Which HTTP status?', 'neural'),'Which HTTP status?')
  assert.equal(sayQuestion('重试时 `重试` 如何返回？', 'neural'),'重新尝试时 `重试` 如何返回？')
  assert.equal(sayQuestion('判断USER_ID与top10name的区别', 'native'),'判断USER_ID与top10name的区别')
})

test('split long Chinese synthesis without creating or moving the confirmation window', () => {
  const intro = '你刚才提到，' + '检索结果按顺序展示。'.repeat(25) + '对吗？'
  const question = '如果是，' + '请分析重试条件，说明原因。'.repeat(47)
  for (const voice of ['melo', 'neural', 'steady']) {
    const {chunks, confirmationChunks} = planUtterance([intro, question], voice)
    assert.ok(confirmationChunks > 1 && chunks.length > confirmationChunks + 1)
    assert.ok(chunks.every(x => x.trim() && [...x].length <= 240))
    assert.equal(chunks.slice(0,confirmationChunks).join(''),sayQuestion(intro,voice))
    assert.equal(chunks.slice(confirmationChunks).join(''),sayQuestion(question,voice))
    const plain = planUtterance(['先看'+'从'.repeat(236)+'🔎'+'问'.repeat(40)],voice)
    assert.equal(plain.chunks.length,2)
    assert.equal(plain.confirmationChunks,0)
    assert.ok(plain.chunks.every(x=>x.isWellFormed()))
    const split = planUtterance(['问'.repeat(239)+'🔍回答'],voice)
    assert.ok(split.chunks.every(x=>x.isWellFormed()))
    assert.equal(planUtterance(['继续？'],voice).chunks.length,1)
    assert.equal(auditionText(voice), '你好，咱们先从你最熟悉的项目聊起吧。')
  }
  assert.equal(planUtterance([intro,question],'native').confirmationChunks,1)
  assert.equal(planUtterance([intro],'native').chunks.length,1)
  assert.match(auditionText('english'),/^What /)
})
