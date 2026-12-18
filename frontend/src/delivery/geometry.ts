/** Reduced one-frame observations. Only these scalar values may leave the worker. */
export type CameraStatus = 'ready' | 'no-face' | 'multiple' | 'small' | 'no-pose'
export interface CameraFrame {
  status:CameraStatus
  corners?:number
  brows?:number
  turn?:number
  tilt?:number
  shoulder?:number
  shoulderX?:number
  shoulderY?:number
  width?:number
  hands?:Array<{side:number;x:number;y:number}>
}
interface Point {x:number;y:number;visibility?:number}
interface Shape {categoryName:string;score:number}
const inside=(p:Point|undefined):p is Point=>!!p && Number.isFinite(p.x+p.y) && p.x>=0 && p.x<=1 && p.y>=0 && p.y<=1
const visible=(p:Point|undefined):p is Point=>inside(p) && (p.visibility??1)>=.6
const center=(l:Point,r:Point)=>({x:(l.x+r.x)/2,y:(l.y+r.y)/2})
const angle=(l:Point,r:Point,aspect:number)=>Math.atan2(r.y-l.y,(r.x-l.x)*aspect)*180/Math.PI

export function observeFace(faces:Point[][],expressions:Shape[],aspect:number):CameraFrame {
  if(faces.length>1)return {status:'multiple'}
  if(!faces.length)return {status:'no-face'}
  const face=faces[0],l=face[33],r=face[263],nose=face[1]
  if(!inside(l)||!inside(r)||!inside(nose)||Math.abs(r.x-l.x)<.055)return {status:'small'}
  const width=Math.abs(r.x-l.x)
  const turn=(nose.x-center(l,r).x)/width
  const scores=new Map(expressions.map(x=>[x.categoryName,x.score]))
  function score(...keys:string[]) {
    const values=keys.map(k=>scores.get(k)).filter((s):s is number=>s!=null&&Number.isFinite(s))
    if(values.length===keys.length)return values.reduce((a,b)=>a+b,0)/keys.length
  }
  return {
    status:'ready', turn, tilt:l.x<r.x?angle(l,r,aspect):angle(r,l,aspect),
    corners:score('mouthSmileLeft','mouthSmileRight'), brows:score('browInnerUp','browOuterUpLeft','browOuterUpRight'),
  }
}

export function observeBody(frame:CameraFrame,poses:Point[][],aspect:number):CameraFrame {
  if(frame.status!=='ready')return frame
  if(poses.length>1)return {status:'multiple'}
  const pose=poses[0]
  if(!pose || !visible(pose[11]) || !visible(pose[12]))return {...frame,status:'no-pose'}
  const [l,r]=[pose[11],pose[12]].sort((a,b)=>a.x-b.x)
  const width=r.x-l.x
  if(width<.10)return {...frame,status:'no-pose'}
  const middle=center(l,r)
  const hands=[]
  for(const side of [15,16]){
    const wrist=pose[side]
    const fingers=[pose[side+2],pose[side+4],pose[side+6]].filter(visible)
    if(visible(wrist) && fingers.length>=2)hands.push({side,x:(wrist.x-middle.x)/width,y:(wrist.y-middle.y)/(width*aspect)})
  }
  return {...frame,shoulder:angle(l,r,aspect),shoulderX:middle.x,shoulderY:middle.y/aspect,width,hands}
}
