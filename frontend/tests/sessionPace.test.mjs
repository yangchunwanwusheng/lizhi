import test from 'node:test'
import assert from 'node:assert/strict'
import { paceHint, spokenControl, stepsFor } from '../src/delivery/pace.ts'
import { preferredVoice, soundChoicesFor } from '../src/questionVoice.ts'
import { mouthPose, presenters } from '../src/interviewer/orchardFace.ts'
import { targetFor } from '../src/delivery/insights.ts'

test('silence suggests an optional opening only after eight seconds, without a score',()=>{
  const start={seconds:7.9,voiced:0,units:0,pauses:0}
  assert.equal(paceHint(start),undefined)
  assert.equal(paceHint({...start,seconds:8}),'start')
  assert.equal(paceHint({...start,seconds:10,units:12}),undefined)
  const speech={seconds:15,lastVoice:10.9,voiced:4,units:18,pauses:0}
  assert.equal(paceHint(speech),undefined)
  assert.equal(paceHint({...speech,seconds:16}),'rest')
  assert.equal(paceHint({...speech,pauses:2}),'rest')
})

test('personal pace and gain changes wait for a break in speech and need a prior answer',()=>{
  const now={seconds:14,lastVoice:13,voiced:8,units:33,pauses:0,pace:302,level:-34}
  assert.equal(paceHint(now),undefined)
  assert.equal(paceHint({...now,previousPace:230}),'slow')
  assert.equal(paceHint({...now,previousLevel:-25}),'quiet')
  assert.equal(paceHint({...now,previousPace:230,lastVoice:13.98}),undefined)
  assert.equal(paceHint({...now,previousPace:230,units:2}),undefined)
  assert.match(targetFor({kind:'pause',at:2,change:1.4}),/结论/)
  assert.notDeepEqual(stepsFor('knowledge'),stepsFor('project'))
})
test('only stand-alone commands apply changes, a self-report offers choices',()=>{
  assert.equal(spokenControl('我有点紧张。'),'support')
  assert.equal(spokenControl('我想暂停一下'),'pause')
  assert.equal(spokenControl('能不能说慢一点？'),'slower')
  assert.equal(spokenControl('请把问题拆开'),'guide')
  for(const words of ['我有点紧张，但是能继续','我没有说我想暂停一下','他问能不能说慢一点','让模型一次问一点'])
    assert.equal(spokenControl(words),undefined)
})
test('the voice list has at most three timbres, no presenter dependency and handles missing models',()=>{
  const all={melo:true,english:true,native:true,neural:true}
  assert.deepEqual(soundChoicesFor(all).map(x=>x.key),['melo','neural','steady'])
  assert.deepEqual(soundChoicesFor({...all,melo:false}).map(x=>x.key),['native','neural','steady'])
  assert.deepEqual(soundChoicesFor({melo:false,neural:false,native:false,english:false}),[])
  assert.equal(preferredVoice(all).speed,'normal')
})
test('orchard hosts have separate artwork with closed, open and rounded mouth poses',()=>{
  assert.deepEqual(Object.keys(presenters),['lixia','wenzhi'])
  assert.notEqual(presenters.lixia.asset,presenters.wenzhi.asset)
  assert.equal(mouthPose({}).height,0)
  assert.equal(mouthPose({jawOpen:.15,viseme_PP:.96}).height,0)
  assert.ok(mouthPose({viseme_aa:.7}).height>15)
  assert.ok(mouthPose({viseme_O:.8}).round>.65)
})
