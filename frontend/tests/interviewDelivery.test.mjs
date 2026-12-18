import test from 'node:test'
import assert from 'node:assert/strict'
import { soundFrame, spokenUnits } from '../src/delivery/voice.ts'
import { DeliveryMeter } from '../src/delivery/meter.ts'
import { observeFace, observeBody } from '../src/delivery/geometry.ts'

const rate=16000
const tone=(hz,level=.12)=>Float32Array.from({length:1024},(_,i)=>level*Math.sin(2*Math.PI*i*hz/rate))
const frames=(meter,sound,n)=>{for(let i=0;i<n;i++)meter.audio(sound,rate)}

test('tracks fundamental frequency, level and spectral changes without inventing a voice in silence or noise',()=>{
  for (const hz of [76,100,148,220,320,421]){
    const frame=soundFrame(tone(hz),rate)
    assert.ok(Math.abs(frame.pitch-hz)<3,hz+' Hz -> '+frame.pitch)
    assert.ok(Math.abs(frame.db+21.43)<.2)
    if(hz>=100)assert.ok(Math.abs(frame.centroid-hz)<14)
  }
  let seed=7
  const noise=Float32Array.from(tone(120),()=>{seed=(1664525*seed+1013904223)>>>0;return (seed/2**32-.5)*.2})
  for(const frame of [noise,tone(0),tone(170,.0001),new Float32Array(1024).fill(.03)]) {
    assert.equal(soundFrame(frame,rate).pitch,undefined)
  }
  assert.equal(spokenUnits('看 50 条 HTTP 请求'),6)
})
test('only gaps bounded by candidate speech count as pauses, never host playback or idle tails',()=>{
  const m=new DeliveryMeter()
  frames(m,tone(0),40)
  frames(m,tone(145),40)
  frames(m,tone(0),25)
  frames(m,tone(222,.03),30)
  m.transcript('我先验证这个假设。')
  m.interrupt()
  frames(m,tone(0),35)
  frames(m,tone(178),40)
  frames(m,tone(0),60)
  const r=m.snapshot()
  assert.equal(r.pauses,1)
  assert.ok(Math.abs(r.longest-1.6)<=.1)
  assert.equal(r.pitch.low,145)
  assert.equal(r.pitch.high,222)
  assert.ok(r.level.high-r.level.low>=11)
  assert.ok(r.moments.some(t=>t.kind==='pause'))
  assert.ok(!JSON.stringify(r).includes('验证'))
  assert.equal(r.camera,undefined)
})
test('face or body out of frame remains missing, multiple faces suppress observation',()=>{
  const face=Array.from({length:478},()=>({x:.5,y:.4}))
  face[33]={x:.36,y:.4};face[263]={x:.62,y:.4}
  assert.equal(observeFace([],[],1).status,'no-face')
  assert.equal(observeFace([face,face],[],1).status,'multiple')
  const f=observeFace([face],[],1)
  assert.equal(f.corners,undefined)
  assert.equal(observeBody(f,[],1).status,'no-pose')
  const pose=Array.from({length:33},()=>({x:.5,y:.6,visibility:0}))
  pose[11]={x:.36,y:.55,visibility:.92};pose[12]={x:.62,y:.56,visibility:.97}
  assert.equal(observeBody(f,[pose],1).hands.length,0)
  assert.equal(observeBody({status:'multiple'},[pose],1).hands,undefined)
})
test('a brief detection glitch gives no movement event, repeated local changes are time indexed',()=>{
  const m=new DeliveryMeter()
  const observe=(i)=>{frames(m,tone(0),4);m.picture({status:'ready',corners:i*.52,brows:i*.35,turn:i*.19,
     shoulderX:.5+i*.1,shoulderY:.6,width:.35,shoulder:i*13,hands:[{side:16,x:i*.4,y:0}]})}
  for(let i=0;i<6;i++)observe(0)
  observe(1)
  assert.equal(m.snapshot().moments.length,0)
  observe(0);observe(.5);observe(1);observe(1)
  const r=m.snapshot()
  assert.ok(r.camera.face>=10)
  for(const name of ['corners','brows','turn','tilt','shift','hands']) assert.ok(r.moments.some(m=>m.kind===name),name)
  assert.ok(r.moments.every(m=>m.at>=0&&m.at<=r.seconds))
  assert.equal(r.pitch,undefined)
  assert.doesNotMatch(JSON.stringify(r),/landmarks|samples|shoulderX|wrist|embedding|identity|emotion/)
})

test('a wrist at the frame edge does not imply a hand gesture without visible fingers',()=>{
  const body=Array.from({length:33},()=>({x:.4,y:.4,visibility:.02}))
  body[11]={x:.3,y:.55,visibility:.95}
  body[12]={x:.7,y:.54,visibility:.96}
  body[15]={x:.02,y:.49,visibility:.88}
  assert.deepEqual(observeBody({status:'ready'},[body],4/3).hands,[])
  body[17]={x:.24,y:.44,visibility:.72}
  body[19]={x:.26,y:.46,visibility:.80}
  assert.equal(observeBody({status:'ready'},[body],4/3).hands.length,1)
  assert.equal(observeBody({status:'ready'},[body,body],4/3).status,'multiple')
})

test('only exact and unique transcript fragments can be located, and the local report stores coordinates only',()=>{
  const meter=new DeliveryMeter()
  const text='这个模型已经离线复测过了'
  frames(meter,tone(180),32)
  meter.transcript(text)
  assert.equal(meter.snapshot().spans.length,0)
  assert.equal(meter.snapshot(text+text).spans.length,0)
  assert.equal(meter.snapshot('这个模型还没有离线复测').spans.length,0)
  const r=meter.snapshot('前言。'+text)
  assert.equal(r.spans[0].index,3)
  assert.equal(r.spans[0].length,text.length)
  assert.ok(r.spans[0].to<=r.seconds)
  assert.ok(!JSON.stringify(r).includes('离线复测'))
})

test('the two traces use the same time and vertical scale and preserve missing measurements',async()=>{
  const {seriesPoints}=await import('../src/delivery/insights.ts')
  const older=[{at:0,pitch:90},{at:1,pitch:130},{at:2,pitch:102}]
  const latest=[{at:0,pitch:144},{at:1,pitch:130},{at:2}]
  const a=seriesPoints(older,'pitch',5,latest),b=seriesPoints(latest,'pitch',5,older)
  assert.equal(a[1].y,b[1].y)
  assert.equal(a[1].x,b[1].x)
  assert.equal(b[2].y,null)
  assert.ok(b[0].y<a[0].y)
})
