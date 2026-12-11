import test from 'node:test'
import assert from 'node:assert/strict'
import { VoiceFloor } from '../src/voiceFloor.ts'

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
