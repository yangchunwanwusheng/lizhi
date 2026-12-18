import { soundFrame, spokenUnits } from './voice.ts'
import type { CameraFrame } from './geometry.ts'

export type Span={from:number;to:number;index:number;length:number}
export type MomentKind='pause'|'pitch'|'level'|'corners'|'brows'|'turn'|'tilt'|'shift'|'hands'
export type Moment={at:number;kind:MomentKind;change:number}
export type Band={low:number;mid:number;high:number}
export type Point={at:number;pitch?:number;db?:number;centroid?:number;face?:number;body?:number}
export interface DeliveryReport {
  seconds:number
  voiced:number
  pitch?:Band
  level?:Band
  centroid?:Band
  pace?:number
  units:number
  pauses:number
  longest:number
  camera?:{frames:number;face:number;shoulders:number;hands:number;multiple:number}
  moments:Moment[]
  trace:Point[]
  spans?:Span[]
  clipped:boolean
}
export const round=(n:number)=>Math.round(n*10)/10
function quantile(a:number[],p:number) {return a[Math.round((a.length-1)*p)]}
function band(a:number[]):Band|undefined {
  if (a.length<5) return
  const sorted=a.slice().sort((a,b)=>a-b)
  return {low:quantile(sorted,.1),mid:quantile(sorted,.5),high:quantile(sorted,.9)}
}
function median(a:number[]) {
  if(a.length)return quantile(a.slice().sort((a,b)=>a-b),.5)
}
function column(){
  return {pitch:[] as number[],db:[] as number[],centroid:[] as number[],face:[] as number[],body:[] as number[]}
}
type Motion='corners'|'brows'|'turn'|'tilt'|'shift'|'hands'

/** One confirmed answer. Time advances on the user's microphone clock only, outside playback and submission. */
export class DeliveryMeter {
  seconds=0
  voiced=0
  db=-100
  pitch?:number
  units=0
  lastCamera?:CameraFrame['status']
  visibleHands=false
  visibleShoulders=false
  visibleFace=false
  private paused=false
  private start?:number
  private end?:number
  private lastVoice?:number
  private segmentStart?:number
  private segments:{from:number;to:number;text:string}[]=[]
  private voicedRun=0
  private pendingPitch?:number
  private cells:ReturnType<typeof column>[]=[]
  private pitchValues:number[]=[]
  private levels:number[]=[]
  private spectra:number[]=[]
  private moments:Moment[]=[]
  private pauses=0
  private longest=0
  private cameraEnabled=false
  private camera={frames:0,face:0,shoulders:0,hands:0,multiple:0}
  private reference:CameraFrame[]=[]
  private previousHands?:{at:number;points:NonNullable<CameraFrame['hands']>}
  private runs=new Map<Motion,{active:boolean;steps:number;last:number}>()
  private maxSeconds=1200

  private bucket(){
    return this.cells[Math.floor(this.seconds)]??=column()
  }
  private add(kind:MomentKind,at:number,change:number) {
    if(this.moments.length<240)this.moments.push({kind,at:round(at),change:round(change)})
  }
  private pulse(kind:Motion,amount:number,threshold:number){
    const r=this.runs.get(kind)??{active:false,steps:0,last:-10}
    if(Math.abs(amount)<threshold*.65) r.active=false
    r.steps=Math.abs(amount)>=threshold?r.steps+1:0
    if(!r.active && r.steps>=2 && this.seconds-r.last>1.4){
      this.add(kind,this.seconds,amount)
      r.active=true
      r.last=this.seconds
    }
    this.runs.set(kind,r)
  }
  interrupt(){
    this.paused=true
    this.voicedRun=0
    this.lastVoice=undefined
    this.segmentStart=undefined
    this.pendingPitch=undefined
    this.previousHands=undefined
    this.pitch=undefined
    this.db=-100
    this.runs.clear()
  }
  transcript(text:string){
    if(this.paused||this.seconds>=this.maxSeconds)return
    this.units+=spokenUnits(text)
    if(this.segmentStart!=null&&this.lastVoice!=null&&this.segments.length<100){
      this.segments.push({text,from:round(this.segmentStart),to:round(this.lastVoice)})
    }
    this.segmentStart=undefined
  }
  audio(samples:Float32Array,rate:number) {
    if(this.seconds>=this.maxSeconds)return
    const f=soundFrame(samples,rate)
    if(!f.duration)return
    this.paused=false
    this.db=Math.round(f.db)
    const at=this.seconds
    this.seconds+=f.duration
    // Require a short run of periodic sound. Ignore isolated clicks and unvoiced noise.
    if(!f.pitch) {
      this.voicedRun=0
      if(this.lastVoice==null||at-this.lastVoice>.24)this.pitch=undefined
      return
    }
    if(this.pendingPitch!=null&&Math.abs(Math.log2(f.pitch/this.pendingPitch))>.55)this.voicedRun=0
    this.pendingPitch=f.pitch
    this.voicedRun+=f.duration
    if(this.voicedRun<.09)return
    const onset=at-Math.min(at,this.voicedRun-f.duration)
    if(this.lastVoice!=null && onset-this.lastVoice>=1.2) {
      const pause=onset-this.lastVoice
      this.add('pause',this.lastVoice,pause)
      this.pauses++
      this.longest=Math.max(this.longest,pause)
    }
    this.segmentStart??=onset
    this.start??=onset
    this.lastVoice=this.end=this.seconds
    this.voiced+=f.duration
    this.pitch=f.pitch
    const cell=this.bucket()
    cell.pitch.push(f.pitch)
    cell.db.push(this.db)
    this.pitchValues.push(f.pitch)
    this.levels.push(this.db)
    if(f.centroid){cell.centroid.push(f.centroid);this.spectra.push(f.centroid)}
  }

  enableCamera(){this.cameraEnabled=true}
  picture(frame:CameraFrame){
    if(this.paused||this.seconds>=this.maxSeconds)return
    this.cameraEnabled=true
    this.lastCamera=frame.status
    this.camera.frames++
    this.visibleFace=['ready','no-pose'].includes(frame.status)
    this.visibleShoulders=this.visibleFace&&frame.shoulder!=null
    this.visibleHands=this.visibleShoulders&&!!frame.hands?.length
    if(frame.status==='multiple')this.camera.multiple++
    if(!this.visibleFace) {
      this.previousHands=undefined
      this.runs.clear()
      return
    }
    this.camera.face++
    if(this.visibleShoulders)this.camera.shoulders++
    if(this.visibleHands)this.camera.hands++
    if (this.reference.length<5){
      // Calibrate from valid frames of this person in this answer, never from a population norm.
      this.reference.push({...frame,hands:undefined})
      return
    }
    const ref=(field:keyof CameraFrame) => median(this.reference.map(r=>r[field]).filter((v):v is number=>typeof v==='number'))
    const cell=this.bucket()
    for(const key of ['brows','corners'] as const) {
      const initial=ref(key),now=frame[key]
      if (initial==null||now==null)continue
      const delta=now-initial
      this.pulse(key,delta,key==='corners'?.25:.20)
      cell.face.push(Math.abs(delta))
    }
    const baseTurn=ref('turn')
    if(frame.turn!=null && baseTurn!=null){
      const turn=frame.turn-baseTurn
      this.pulse('turn',turn,.17)
      cell.face.push(Math.abs(turn))
    }
    if(!this.visibleShoulders) {this.previousHands=undefined;return}
    // Shoulders may enter the camera view after the face.
    if(frame.shoulderX==null||frame.shoulderY==null||!frame.width)return
    if(ref('shoulder')==null)this.reference.push({...frame,hands:undefined})
    const tilt=frame.shoulder!-ref('shoulder')!
    const shift=Math.hypot(frame.shoulderX!-ref('shoulderX')!,frame.shoulderY!-ref('shoulderY')!)/frame.width!
    this.pulse('tilt',tilt,8)
    this.pulse('shift',shift,.17)
    cell.body.push(Math.max(Math.abs(tilt)/45,shift))
    let motion=0
    const previous=this.previousHands
    if(previous && this.seconds-previous.at<=.68){
      for(const h of frame.hands??[]){
        const earlier=previous.points.find(p=>p.side===h.side)
        if(earlier)motion=Math.max(motion,Math.hypot(h.x-earlier.x,h.y-earlier.y))
      }
    }
    this.pulse('hands',motion,.09)
    if(motion>0)cell.body.push(motion)
    this.previousHands={at:this.seconds,points:frame.hands??[]}
  }

  recent(seconds=15) {
    const start=Math.max(0,Math.floor(this.seconds)-seconds+1)
    return Array.from({length:Math.floor(this.seconds)-start+1},(_,i)=>this.point(start+i))
  }
  private point(at:number):Point{
    const c=this.cells[at]
    if(!c)return {at}
    return {at,pitch:median(c.pitch),db:median(c.db),centroid:median(c.centroid),
      face:c.face.length?Math.round(Math.max(...c.face)*100):undefined,
      body:c.body.length?Math.round(Math.max(...c.body)*100):undefined}
  }
  /** Store character positions only for exact, unique segments in the submitted answer. */
  private aligned(answer:string):Span[] {
    let offset=0
    const spans:Span[]=[]
    for(const {text,from,to} of this.segments){
      const index=answer.indexOf(text)
      if(text.length<4||index<offset||index!==answer.lastIndexOf(text))continue
      spans.push({from,to,index,length:text.length})
      offset=index+text.length
    }
    return spans
  }
  latestMoment(){return this.moments.at(-1)}
  pacing(previous?:DeliveryReport){
    const duration=(this.end??0)-(this.start??0)
    return {
      seconds:this.seconds,lastVoice:this.lastVoice,voiced:this.voiced,pauses:this.pauses,units:this.units,
      pace:duration>=3?Math.round(60*this.units/duration):undefined, previousPace:previous?.pace,
      level:median(this.levels.slice(-60)),previousLevel:previous?.level?.mid,
    }
  }
  snapshot(answer=''):DeliveryReport|undefined {
    if(this.seconds<.5 && !this.camera.frames)return
    const duration=(this.end??0)-(this.start??0)
    const pitch=band(this.pitchValues),level=band(this.levels)
    const trace=this.recent(this.maxSeconds+2)
    const moments=this.moments.slice()
    const pitched=trace.filter(p=>p.pitch!=null)
    if(pitched.length>=4){
      for(const kind of ['pitch','level'] as const){
        const mid=kind==='level'?level?.mid:pitch?.mid
        if(!mid)continue
        const changes=pitched.map(point=>({at:point.at,change:round((kind==='level'?point.db!:point.pitch!)-mid)}))
        const biggest=changes.sort((a,b)=>Math.abs(b.change)-Math.abs(a.change))[0]
        if(Math.abs(biggest.change)>=(kind==='level'?6:mid*.16))moments.push({kind,...biggest})
      }
    }
    return {
      seconds:round(this.seconds),voiced:round(this.voiced),units:this.units,
      pitch,level,centroid:band(this.spectra),
      pace:duration>=3 && this.units>=5?Math.round(this.units/duration*60):undefined,
      pauses:this.pauses,longest:round(this.longest),
      camera:this.cameraEnabled && this.camera.frames?{...this.camera}:undefined,
      spans:this.aligned(answer),
      trace:trace.filter((_,i)=>i%Math.ceil(trace.length/180)===0),
      moments:moments.sort((a,b)=>a.at-b.at),
      clipped:this.seconds>=this.maxSeconds,
    }
  }
}
