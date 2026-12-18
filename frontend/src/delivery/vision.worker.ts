import { FaceLandmarker, PoseLandmarker } from '@mediapipe/tasks-vision'
import wasmLoaderPath from '@mediapipe/tasks-vision/vision_wasm_module_internal.js?url'
import wasmBinaryPath from '@mediapipe/tasks-vision/vision_wasm_module_internal.wasm?url'
import { observeBody, observeFace } from './geometry'

const local = (file:string) => new URL(file, self.location.origin).href
const runtime={wasmLoaderPath:local(wasmLoaderPath),wasmBinaryPath:local(wasmBinaryPath)}
let face:FaceLandmarker|undefined, body:PoseLandmarker|undefined
let failed=false

async function prepare() {
  face=await FaceLandmarker.createFromOptions(runtime,{
    baseOptions:{modelAssetPath:local('/observations/face_landmarker.task'),delegate:'CPU'},
    runningMode:'VIDEO',numFaces:2,outputFaceBlendshapes:true,
  })
  // Each task consumes ModuleFactory. A distinct ESM URL initializes the pose factory
  // independently while the browser reuses the same downloaded loader and WASM.
  const poseRuntime = {...runtime, wasmLoaderPath:runtime.wasmLoaderPath+'#pose'}
  body=await PoseLandmarker.createFromOptions(poseRuntime,{
    baseOptions:{modelAssetPath:local('/observations/pose_landmarker_lite.task'),delegate:'CPU'},
    runningMode:'VIDEO',numPoses:1,outputSegmentationMasks:false,
  })
  self.postMessage({type:'ready'})
}
function fail() {
  if(failed)return
  failed=true
  self.postMessage({type:'unavailable'})
}
self.onmessage=({data}:MessageEvent<{frame:ImageBitmap;stamp:number;generation:number}>)=>{
  const {frame,stamp,generation}=data
  try {
    if(!face||!body||failed)return
    const aspect=frame.width/frame.height
    const f=face.detectForVideo(frame,stamp)
    const expression=observeFace(f.faceLandmarks,f.faceBlendshapes[0]?.categories??[],aspect)
    const value=expression.status==='ready' ? observeBody(expression,body.detectForVideo(frame,stamp).landmarks,aspect) : expression
    self.postMessage({type:'result',value,generation})
  } catch { fail() }
  finally { frame.close() }
}
void prepare().catch(fail)
