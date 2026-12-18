import type { CameraFrame } from './geometry'

/** One bitmap in flight, no video recorder, no network peer and no background capture. */
export function inspectCamera(video:HTMLVideoElement, onFrame:(v:CameraFrame)=>void,
                              onState:(status:'starting'|'active'|'failed')=>void,
                              accepts:()=>boolean) {
  let worker:Worker|undefined
  let timer:ReturnType<typeof setTimeout>|undefined
  let watchdog:ReturnType<typeof setTimeout>|undefined
  let closed=false, generation=0, lastTime=-1
  function close(){
    if(closed)return
    closed=true
    clearTimeout(timer)
    clearTimeout(watchdog)
    worker?.terminate()
    worker=undefined
  }
  function failed(){
    if(closed)return
    close()
    onState('failed')
  }
  const later=()=>{ if (!closed) timer=setTimeout(()=>void capture(),145) }
  async function capture(){
    if(closed)return
    if(document.hidden || !accepts() || video.readyState<2 || video.currentTime===lastTime || !video.videoWidth){
      later()
      return
    }
    lastTime=video.currentTime
    const current=generation
    try {
      const width=Math.min(video.videoWidth,580)
      const frame=await createImageBitmap(video,{resizeWidth:width,resizeHeight:Math.round(video.videoHeight*width/video.videoWidth)})
      if(closed||!worker||!accepts()||current!==generation){frame.close();later();return}
      watchdog=setTimeout(failed,10000)
      worker.postMessage({frame,stamp:performance.now(),generation:current},[frame])
    } catch {failed()}
  }
  onState('starting')
  try{
    worker = new Worker(new URL('./vision.worker.ts',import.meta.url),{type:'module'})
    watchdog=setTimeout(failed,35000)
    worker.onerror=failed
    worker.onmessageerror=failed
    worker.onmessage=({data})=>{
      clearTimeout(watchdog)
      if(closed)return
      if(data.type==='unavailable'){failed();return}
      if(data.type==='ready')onState('active')
      if(data.type==='result' && accepts() && data.generation===generation)onFrame(data.value)
      later()
    }
  } catch { failed() }
  return {close, reset:()=>{generation++}}
}
