import {
  Bone, CanvasTexture, DoubleSide, Float32BufferAttribute, LinearFilter, Mesh, MeshBasicMaterial, OrthographicCamera,
  PlaneGeometry, Scene, Skeleton, SkinnedMesh, SRGBColorSpace, TextureLoader, Uint16BufferAttribute, WebGLRenderer,
} from 'three'
import { HostMotion, type HostInput } from './motion'
import { faceSize, mouthPose, paintArticulation, presenters, type Portrait, type Presenter } from './orchardFace'

const width=1086,height=1448
const ramp=(low:number,high:number,n:number)=>{
  const x=Math.min(1,Math.max(0,(n-low)/(high-low)))
  return x*x*(3-2*x)
}
const square=(x:number)=>x*x

/** Front-projected relief. The head, nose, chin, collar and shoulders have different depths. */
function depth(p:Portrait,x:number,y:number) {
  const a=x-p.x
  const dome=142*Math.sqrt(Math.max(0,1-square(a/234)-square((y-p.eyeY+35)/291)))
  const nose=32*Math.exp(-square(a/35)-square((y-p.eyeY-79)/55))
  const chin=56*Math.exp(-square(a/123)-square((y-p.chin+48)/90))
  const neck=55*Math.exp(-square(a/130)-square((y-p.chin-30)/112))
  const jacket=ramp(p.chin,p.chin+213,y)*(71+55*Math.exp(-square(a/293)))
  const lock=-68*ramp(157,256,Math.abs(a))*(1-ramp(p.chin+60,p.chin+180,y))
  return dome+nose+chin+neck+jacket+lock
}

function model(p:Portrait) {
  const surface=new PlaneGeometry(width,height,105,142)
  const positions=surface.getAttribute('position')
  const joints:number[]=[],weights:number[]=[]
  for(let i=0;i<positions.count;i++){
    const x=positions.getX(i)+width/2, y=height/2-positions.getY(i)
    const lateral=Math.abs(x-p.x)
    positions.setXYZ(i,x-p.x,-y,depth(p,x,y))
    const head=1-ramp(p.chin-6,p.chin+97,y)
    const lock=ramp(163,249,lateral)*ramp(p.eyeY-268,p.eyeY+35,y)*(1-ramp(p.chin+12,p.chin+161,y))
    const jaw=ramp(p.mouth[1]-5,p.chin-8,y)*(1-ramp(63,143,lateral))*head
    joints.push(0,1,2,x<p.x?3:4)
    weights.push((1-head)*(1-lock),(head-jaw)*(1-lock),jaw*(1-lock),lock)
  }
  surface.setAttribute('skinIndex',new Uint16BufferAttribute(joints,4))
  surface.setAttribute('skinWeight',new Float32BufferAttribute(weights,4))
  surface.computeVertexNormals()
  return surface
}

function facialSurface(p:Portrait) {
  const skin=new PlaneGeometry(faceSize,faceSize,44,44)
  const vertices=skin.getAttribute('position')
  for(let i=0;i<vertices.count;i++){
    const x=vertices.getX(i)
    const y=faceSize/2-vertices.getY(i)+p.eyeY-90
    vertices.setXYZ(i,x,p.eyeY+58-y,depth(p,x+p.x,y)-8)
  }
  return skin
}

/** The portraits have a frontal viewing range. The camera stays in place during the interview. */
export async function openOrchard(canvas:HTMLCanvasElement,signal:AbortSignal,sample:()=>HostInput,identity:Presenter) {
  signal.throwIfAborted()
  const p=presenters[identity]
  const map=await new TextureLoader().loadAsync(p.asset)
  if(signal.aborted){map.dispose();signal.throwIfAborted()}
  map.colorSpace=SRGBColorSpace
  const renderer=new WebGLRenderer({canvas,antialias:true,alpha:true,powerPreference:'low-power'})
  renderer.outputColorSpace=SRGBColorSpace
  const scene=new Scene(),camera=new OrthographicCamera(-490,490,34,-940,1,2200)
  camera.position.z=1090
  const material=new MeshBasicMaterial({map,transparent:true,alphaTest:.025,side:DoubleSide,depthWrite:false,toneMapped:false})
  // Feather just the outer garment seam at the boundary of a landscape frame.
  material.onBeforeCompile=shader=>{
    shader.fragmentShader=shader.fragmentShader.replace('#include <alphatest_fragment>',`
     float edge=min(vMapUv.x,1.-vMapUv.x);
     diffuseColor.a*=smoothstep(0.,.025,edge);
     #include <alphatest_fragment>`)
  }
  const figure=new SkinnedMesh(model(p),material)
  const spine=new Bone(),head=new Bone(),jaw=new Bone(),left=new Bone(),right=new Bone()
  head.position.set(0,-p.eyeY-58,10)
  jaw.position.set(0,p.eyeY+58-p.mouth[1],35)
  left.position.set(-188,92,-35)
  right.position.set(188,92,-35)
  head.add(jaw,left,right)
  spine.add(head)
  figure.add(spine)
  figure.bind(new Skeleton([spine,head,jaw,left,right]))
  figure.frustumCulled=false
  scene.add(figure)
  const faceMap=document.createElement('canvas')
  faceMap.width=faceMap.height=768
  const c=faceMap.getContext('2d')!
  const details=new CanvasTexture(faceMap)
  details.colorSpace=SRGBColorSpace
  details.generateMipmaps=false
  details.minFilter=LinearFilter
  const overlay=new Mesh(facialSurface(p),new MeshBasicMaterial({
    map:details,depthTest:false,depthWrite:false,transparent:true,toneMapped:false,side:DoubleSide,
  }))
  overlay.renderOrder=3
  head.add(overlay)
  const resize=()=>{
    const w=canvas.clientWidth,h=canvas.clientHeight
    if(!w||!h)return
    renderer.setPixelRatio(Math.min(2.2,Math.max(window.devicePixelRatio||1,1.2),1600/Math.max(w,h)))
    renderer.setSize(w,h,false)
    const view=Math.max(p.height,700*h/w)
    camera.left=-view*w/h/2
    camera.right=-camera.left
    camera.top=42
    camera.bottom=camera.top-view
    camera.updateProjectionMatrix()
  }
  const observer=new ResizeObserver(resize)
  observer.observe(canvas)
  resize()
  const motion=new HostMotion()
  const start=performance.now()
  let frame=0,last=start-40,trail=0,velocity=0,disposed=false
  const animate=(now:number)=>{
    if(disposed)return
    frame=requestAnimationFrame(animate)
    if(document.hidden||canvas.clientWidth===0||now-last<30)return
    const input=sample(),dt=Math.min(.07,(now-last)/1000)
    motion.update((now-start)/1000,dt,input)
    last=now
    const open=mouthPose(motion.weights).height/35
    const target=.58*motion.roll+motion.yaw*.38
    velocity+=((target-trail)*68-velocity*10)*dt
    trail+=velocity*dt
    spine.position.y=motion.breath*4.2
    spine.rotation.z=motion.roll*.14
    head.rotation.order='YXZ'
    head.rotation.set(motion.pitch*.82,motion.yaw*1.45,motion.roll*.84)
    head.position.y=-p.eyeY-58+motion.breath*1.5-motion.pitch*59
    jaw.rotation.x=.078*open
    left.rotation.z=trail-motion.roll*.44
    right.rotation.z=trail*.71-motion.roll*.32
    paintArticulation(c,p,motion)
    details.needsUpdate=true
    renderer.render(scene,camera)
  }
  function dispose(){
    if(disposed)return
    disposed=true
    observer.disconnect()
    cancelAnimationFrame(frame)
    figure.skeleton.dispose()
    figure.geometry.dispose()
    overlay.geometry.dispose()
    map.dispose()
    details.dispose()
    overlay.material.dispose()
    material.dispose()
    renderer.dispose()
    signal.removeEventListener('abort',dispose)
  }
  signal.addEventListener('abort',dispose,{once:true})
  try{animate(start)}catch(e){dispose();throw e}
  return dispose
}
