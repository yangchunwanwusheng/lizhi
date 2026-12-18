import test from 'node:test'
import assert from 'node:assert/strict'
import { ReplyOnset, shortReplyInWindow } from '../src/voiceFloor.ts'

test('only a timed short reply may yield the confirmation, never an arbitrary backchannel', () => {
  assert.equal(shortReplyInWindow('对', 6.55, .76, 6.21),true)
  assert.equal(shortReplyInWindow('对 对', 6.55, .8, 6.21),true)
  for(const text of ['对 呀', '对啊', '是 啊', '是的']) {
    assert.equal(shortReplyInWindow(text, 6.55, .8, 6.21),true)
    assert.equal(shortReplyInWindow(text, 6.00, .8, 6.21),false)
  }
  for(const text of ['嗯','[unk]','好的','对，也不是','啊','哦','呀','不对呀','是啊但是'])assert.equal(shortReplyInWindow(text, 6.55, 1, 6.21),false)
  assert.equal(shortReplyInWindow('对', 6.2, .9, 6.21),false)
  assert.equal(shortReplyInWindow('对', 10, .9, 6.21),false)
  assert.equal(shortReplyInWindow('对', 6.55, .53, 6.21),false)
})

test('partial words cannot move a pre-boundary onset forward until there is a new burst', ()=>{
  const cue=new ReplyOnset(2)
  const sound=new Float32Array(1024).fill(.017)
  cue.observe(sound,1.93)
  cue.observe(sound,2.06)
  assert.equal(cue.mayYield('对'),false)
  cue.observe(new Float32Array(1024),2.36)
  cue.observe(sound,2.40)
  assert.equal(cue.mayYield('嗯'),false)
  assert.equal(cue.mayYield('对'),false)
  // Two callbacks on one block cannot establish stability.
  assert.equal(cue.mayYield('对'),false)
  for(let i=1;i<6;i++){
    cue.observe(sound,2.40+.064*i)
    assert.equal(cue.mayYield('对'),false)
  }
  cue.observe(sound,2.784)
  assert.equal(cue.mayYield('对'),true)
  assert.equal(cue.mayYield('我不同意'),false)
  assert.equal(cue.mayYield('对'),false)
  cue.observe(sound,2.88)
  assert.equal(cue.mayYield('对'),false)
})

test('early guesses of yes can settle into a backchannel without interrupting playback',()=>{
  const cue=new ReplyOnset(6.21)
  const audio=new Float32Array(1024).fill(.017)
  for(const [t,word] of [[342,''],[470,'对'],[534,'对'],[598,'对'],[662,'对'],[726,'嗯'],[790,'是']]){
    cue.observe(audio,6.21+t/1000)
    assert.equal(cue.mayYield(word),false)
  }
  cue.observe(audio,7.08)
  assert.equal(cue.mayYield('对'),false)
  cue.observe(audio,7.208)
  assert.equal(cue.mayYield('对'),true)
})
