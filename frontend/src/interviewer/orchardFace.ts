import type { HostMotion } from './motion'

/** Art direction coordinates on the 1086 × 1448 original paintings, in pixels. */
export const presenters = {
  lixia: {
    name:'荔夏', asset:'/interviewer/lixia.png', x:554, eyeY:463, chin:696,
    mouth:[557,605,51], eyes:[[461,464,55,23],[649,461,54,23]],
    lid:['#f7c4b3','#df967e','#914938'],lip:['#c56055','#ef907d','#ffb19b'], bloom:'#ffbdba',
    pin:[313,248],height:1042,
  },
  wenzhi: {
    name:'闻枝',asset:'/interviewer/wenzhi.png',x:549,eyeY:360,chin:606,
    mouth:[551,510,56],eyes:[[464,361,49,16],[629,359,47,16]],
    lid:['#edbca4','#ce8d72','#965b4d'],lip:['#ae6654','#da8b77','#efad92'],bloom:'#81cfc4',
    pin:[715,234],height:932,
  },
} as const
export type Presenter=keyof typeof presenters
export type Portrait=typeof presenters[Presenter]
export const faceSize=410
const clamp=(n:number)=>Math.max(0,Math.min(1,n))

/** Independent eyelids and lip / oral-cavity drawing. This material is projected onto the curved face mesh. */
export function mouthPose(w:Record<string,number>){
  const v=(name:string)=>w['viseme_'+name]||0
  const round=clamp(v('O')+v('U')+.48*v('RR')+.35*v('CH'))
  const wide=clamp(v('I')+v('E')+v('SS')*.64)
  const seal=clamp(v('PP')*1.7)
  const height=(1-seal)*Math.min(30, (w.jawOpen||0)*84+v('aa')*35+v('O')*32+v('U')*19+wide*14
    +v('FF')*8+v('kk')*19+v('nn')*11+v('CH')*15+v('DD')*11+v('TH')*12+v('RR')*12)
  return {round,wide,height,teeth:clamp(.4*wide+v('FF')+v('TH'))}
}

export function paintArticulation(c:CanvasRenderingContext2D,p:Portrait,motion:HostMotion) {
  c.setTransform(1,0,0,1,0,0)
  c.clearRect(0,0,c.canvas.width,c.canvas.height)
  const scale=c.canvas.width/faceSize
  c.setTransform(scale,0,0,scale,(faceSize/2-p.x)*scale,(90-p.eyeY)*scale)
  const blink=clamp((motion.weights.eyeBlinkLeft||0)*1.28)
  const gaze=motion.gazeX
  for(const [i,eye] of p.eyes.entries()){
    const [x,y,w,h]=eye
    c.save()
    c.translate(x,y)
    c.scale(i===0?-1:1,1)
    if(blink>.02) {
      // Two arcs trace the upper lid down to meet the lower lid at the lash line.
      const arch=-h*1.25+blink*h*2.20
      const end=h*(.14+blink*.41)
      const tone=c.createLinearGradient(0,-h*1.32,0,h)
      tone.addColorStop(0,p.lid[2]+'30')
      tone.addColorStop(.17,p.lid[1])
      tone.addColorStop(.50,p.lid[0])
      tone.addColorStop(.88,p.lid[0])
      tone.addColorStop(1,p.lid[1])
      c.beginPath()
      c.moveTo(-w,end)
      c.bezierCurveTo(-w*.56,arch,w*.34,arch,w*.99,-h*.19)
      c.bezierCurveTo(w*1.22,-h*1.38,-w*.48,-h*1.95,-w,end)
      c.closePath()
      c.fillStyle=tone
      c.fill()
      c.beginPath()
      c.moveTo(-w,end)
      c.bezierCurveTo(-w*.56,arch,w*.34,arch,w*1.05,-h*.21)
      c.lineTo(w*1.18,-h*.49)
      c.bezierCurveTo(w*.48,arch+7,-w*.55,arch+3,-w,end)
      c.fillStyle='#401c20'
      c.fill()
      c.beginPath()
      c.moveTo(-w*.75,h*.14)
      c.quadraticCurveTo(-w*.15,-h*1.23,w*.73,-h*.48)
      c.strokeStyle=p.lid[2]+'8c';c.lineWidth=1.6;c.stroke()
      c.beginPath()
      c.moveTo(.68*w,.19*h)
      c.quadraticCurveTo(w*.89,h*.08,w*1.04,-h*.49)
      c.lineTo(w*.91,-h*.1)
      c.fillStyle='#573130';c.fill()
    }
    if(blink<.32){
      c.fillStyle='#fff5cfbf'
      c.beginPath()
      c.ellipse(-12+gaze*60*(i?1:-1),3+motion.gazeY*20,2.3,1.35,.12,0,2*Math.PI)
      c.fill()
    }
    c.restore()
  }
  const {height:g,round:r,wide,teeth}=mouthPose(motion.weights)
  if(g<.75)return
  const [x,y,span]=p.mouth
  c.translate(x,y)
  const w=span*(.94-r*.40+wide*.045)
  const edge=-4+r*3
  const y1=-g*.27-1
  const y2=g*.80+1
  // The upper lip follows the painted seam. The surrounding skin remains untouched.
  c.globalAlpha=clamp(g/3.5)
  c.beginPath()
  c.moveTo(-w,edge)
  c.bezierCurveTo(-w*.57,y1-5,-10,y1-10,0,y1-6)
  c.bezierCurveTo(10,y1-10,w*.57,y1-5,w,edge)
  c.bezierCurveTo(w*.55,y2+17,-w*.55,y2+17,-w,edge)
  const lip=c.createLinearGradient(0,y1-6,0,y2+9)
  lip.addColorStop(0,p.lip[1]);lip.addColorStop(.22,p.lip[0]);lip.addColorStop(.82,p.lip[1]);lip.addColorStop(1,p.lip[2]+'aa')
  c.save();c.globalAlpha*=.72;c.fillStyle=lip;c.fill();c.restore()
  const shape=new Path2D()
  shape.moveTo(-w,edge)
  shape.bezierCurveTo(-w*.65,y1,w*.65,y1,w,edge)
  shape.bezierCurveTo(w*.54,y2*1.31,-w*.54,y2*1.31,-w,edge)
  const inside=c.createLinearGradient(0,y1,0,y2)
  inside.addColorStop(0,'#46151d');inside.addColorStop(1,'#a94245')
  c.fillStyle=inside;c.fill(shape)
  c.strokeStyle='#762b2b';c.lineWidth=1.45;c.stroke(shape)
  c.save()
  c.clip(shape)
  const depth=Math.max(-1,Math.min(5.5+teeth*3,g*.39+teeth*3)-r*6.7)
  c.beginPath();c.moveTo(-w*.85,y1-7);c.lineTo(w*.85,y1-7)
  c.lineTo(w*.71,y1+depth-2);c.quadraticCurveTo(0,y1+depth+4,-w*.71,y1+depth-2)
  c.closePath();c.fillStyle='#ffede1';c.fill()
  c.beginPath();c.ellipse(0,y2+1,w*.67,g*.32,0,0,2*Math.PI);c.fillStyle='#e18480';c.fill()
  c.restore()
  c.fillStyle='#fff0dc99';c.beginPath();c.ellipse(-3,y2+4,7.8,1.1,-.015,0,2*Math.PI);c.fill()
}
