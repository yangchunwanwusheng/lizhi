/** All inputs are a single, echo-reduced block. No waveform, spectrum or speaker embedding is retained. */
export interface SoundFrame {
  db: number
  pitch?: number
  centroid?: number
  duration: number
}

const fftSize=512
const taper=Float32Array.from({length:fftSize},(_,i)=>.5-.5*Math.cos(2*Math.PI*i/(fftSize-1)))

/** Centre of magnitude in the 70–4000Hz band. For comparing timbre within the same microphone session. */
export function spectrumCenter(samples:Float32Array,rate:number) {
  if (samples.length<fftSize) return
  const re=new Float32Array(fftSize), im=new Float32Array(fftSize)
  const start=Math.floor((samples.length-fftSize)/2)
  for(let i=0,j=0;i<fftSize;i++){
    re[j]=samples[i+start]*taper[i]
    let bit=fftSize>>1
    while(bit && j&bit){j^=bit;bit>>=1}
    j^=bit
  }
  for(let n=2;n<=fftSize;n*=2) {
    const step=-2*Math.PI/n
    for(let k=0;k<n/2;k++){
      const u=Math.cos(k*step),v=Math.sin(k*step)
      for(let i=k;i<fftSize;i+=n){
        const j=i+n/2
        const a=re[j]*u-im[j]*v,b=re[j]*v+im[j]*u
        re[j]=re[i]-a;im[j]=im[i]-b
        re[i]+=a;im[i]+=b
      }
    }
  }
  let power=0,weighted=0
  for(let i=1;i<fftSize/2;i++){
    const hz=i*rate/fftSize
    if(hz<70 || hz>4000)continue
    const amplitude=Math.hypot(re[i],im[i])
    weighted+=amplitude*hz
    power+=amplitude
  }
  if(power>1e-5) return Math.round(weighted/power)
}

/** Normalized autocorrelation. Prefer the first strong peak to avoid octave-down errors. */
function fundamental(samples:Float32Array,rate:number,offset:number) {
  const stride=Math.max(1,Math.floor(rate/8000))
  const hz=rate/stride
  const len=Math.floor(samples.length/stride)
  const block=new Float32Array(len)
  for(let i=0;i<len;i++){
    for(let j=0;j<stride;j++)block[i]+=samples[i*stride+j]
    block[i]=block[i]/stride-offset
  }
  const low=Math.floor(hz/480),high=Math.min(Math.ceil(hz/65),Math.floor(len/2)-1)
  if(high<=low+2)return
  const scores=new Float32Array(high+2)
  let best=0
  for(let lag=low-1;lag<=high+1;lag++){
    let cor=0,power=0
    for(let i=lag;i<len;i++){
      const x=block[i],y=block[i-lag]
      cor+=x*y
      power+=x*x+y*y
    }
    scores[lag]=power>1e-8?2*cor/power:0
    best=Math.max(best,scores[lag])
  }
  for(let lag=low;lag<=high;lag++){
    const x=scores[lag-1],y=scores[lag],z=scores[lag+1]
    if(y<Math.max(.62,best*.9) || y<=x || y<z)continue
    const refined=lag+.5*(x-z)/(x-2*y+z)
    const value=hz/refined
    if(value>=65 && value<=480)return Math.round(value)
  }
}

export function soundFrame(samples:Float32Array, rate:number):SoundFrame {
  if(!samples.length || rate<8000)return {duration:0,db:-100}
  let sum=0,power=0
  for(const x of samples){ sum+=x; power+=x*x }
  const mean=sum/samples.length
  const energy=Math.max(0,power/samples.length-mean*mean)
  const db=Number.isFinite(energy)?Math.max(-100,10*Math.log10(energy)):-100
  const duration=samples.length/rate
  if (db < -48 || duration<.02) return {db,duration}
  const pitch=fundamental(samples,rate,mean)
  return {duration,db,pitch,centroid:pitch?spectrumCenter(samples,rate):undefined}
}

export function spokenUnits(text:string) {
  return text.match(/[\p{Script=Han}]|[A-Za-z]+(?:['-][A-Za-z]+)*|\d+(?:\.\d+)?/gu)?.length ?? 0
}
