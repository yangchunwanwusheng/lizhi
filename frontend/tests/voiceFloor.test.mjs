import test from 'node:test'
import assert from 'node:assert/strict'
import { VoiceFloor } from '../src/voiceFloor.ts'

test('heard question words keep playing until the candidate adds their explanation', () => {
  const f = new VoiceFloor()
  assert.equal(f.text('重试逻辑', '请说明这个重试逻辑'), false)
  assert.equal(f.text('重试逻辑是', '请说明这个重试逻辑'), false)
  assert.equal(f.text('重试逻辑对因为超时', '请说明这个重试逻辑'), true)
  assert.equal(f.text('重试逻辑因为超时', '请说明这个重试逻辑'), true)
  f.reset()
  assert.equal(f.text('等等', '如果对方说等等'), true)
})

test('a listener acknowledgement stays attached to earlier playback as the question moves on', () => {
  const floor = new VoiceFloor()
  assert.equal(floor.text('请求的状态', '先看请求的状态'), false)
  assert.equal(floor.text('请求的状态对', '先看请求的状态再看时间'), false)
  assert.equal(floor.text('请求的状态对但是回包丢了', '先看请求的状态再看时间'), true)
  floor.reset()
  assert.equal(floor.text('等等', '我们等等再看'), true)
})

test('a quiet explanation can take over from a continuer before a loudness gate', () => {
  const f = new VoiceFloor()
  assert.equal(f.text('嗯'), false)
  assert.equal(f.text('嗯对'), false)
  assert.equal(f.text('嗯对因为'), true)
  f.reset()
  assert.equal(f.text('在'), false)
  assert.equal(f.text('在对'), false)
  f.reset()
  assert.equal(f.text('您'), false)
  assert.equal(f.text('您跟'), true)
})

test('backchannels leave playback running, including when recognition extends a partial', () => {
  const f = new VoiceFloor()
  for (const text of ['嗯', '嗯哼', '哦对', '是的', '好的我在听', '嗯明白了']) assert.equal(f.text(text), false)
  assert.equal(f.text('嗯不是'), true)
})

test('an articulated interjection can take the floor before a partial transcript arrives', () => {
  const frames = [[.03,.04],[.06,.12],[.03,.05],[.06,.1],[.05,.1],[.05,.1]]
  const replay = f => frames.map(([r,z]) => f.audio(r,64,z))
  assert.deepEqual(replay(new VoiceFloor()), [false,false,false,false,false,true])
  const f = new VoiceFloor()
  f.text('嗯')
  assert.deepEqual(replay(f), [false,false,false,false,false,false])
  f.reset()
  assert.deepEqual(replay(f), [false,false,false,false,false,true])
})

test('a low-volume consonant between two voiced sounds supplies early evidence', () => {
  const floor = new VoiceFloor()
  const samples = [[.016,.06],[.009,.16],[.008,.12],[.022,.07]]
  const run = () => samples.map(([r,z]) => floor.audio(r,64,z))
  assert.deepEqual(run(), [false,false,false,true])
  assert.equal(floor.decision, 'syllable')
  floor.reset()
  assert.deepEqual(samples.map(([r,z]) => floor.audio(r,64,z,true)), [false,false,false,false])
  assert.equal(floor.text('等下，我还想补充'), true)
  floor.reset()
  assert.deepEqual([[.013,.026],[.008,.066],[.007,.141],[.023,.077]].map(([r,z]) => floor.audio(r,64,z)), [false,false,false,false])
  floor.reset()
  assert.deepEqual(samples.map(() => floor.audio(.021,64,.04)), [false,false,false,false])
  assert.equal(floor.text('可以的'), false)
  assert.equal(floor.text('可以可以'), false)
  assert.equal(floor.text('您继续'), false)
  assert.equal(floor.text('可以的，因为调用方有缓存'), true)
})

test('short uncertain words over a confirmation do not seize the floor', () => {
  for (const phrase of ['这类的', '对你的人', '对对', '一对', '是的呀', '对的话', '嗯', '有', '他就是']) {
    const floor = new VoiceFloor()
    assert.equal(floor.text(phrase, '', true), false, phrase)
  }
  for (const phrase of ['等一下', '我想补充', '不对', '我不同意', '为什么', '我的意思是会重试']) {
    const floor = new VoiceFloor()
    assert.equal(floor.text(phrase, '', true), true, phrase)
  }
  const floor = new VoiceFloor()
  assert.equal(floor.text('上一次', '', true), false)
  assert.equal(floor.text('上一次超时了', '', true), true)
  assert.equal(new VoiceFloor().text('上一次'), true)
})

test('a strong vowel releases into a consonant, while a fading hum keeps the floor', () => {
  const floor = new VoiceFloor()
  const run = z => [[.13,.023],[.09,.027],[.035,z]].map(([r,c]) => floor.audio(r,64,c))
  assert.deepEqual(run(.093), [false,false,true])
  floor.reset()
  assert.deepEqual(run(.025), [false,false,false])
  floor.reset()
  floor.text('嗯')
  assert.deepEqual(run(.093), [false,false,false])
})
