import type { DeliveryReport, Moment, MomentKind, Point } from './meter'

export type Channel=Exclude<keyof Point,'at'>
export const channels:Record<Channel,{name:string;unit:string;note:string}>={
  pitch:{name:'音高',unit:'Hz',note:'取有声片段中的基频。折线断开表示当时没有可用的音高。'},
  db:{name:'音量',unit:'dBFS',note:'麦克风输入电平，越接近0越响。不同设备或收音距离之间不宜直接比较。'},
  centroid:{name:'音色',unit:'Hz',note:'用频谱重心观察声音的明暗变化，读音和麦克风也会影响结果。'},
  face:{name:'表情',unit:'',note:'嘴角、眉部和头部朝向相对本题开头的变化幅度，用于定位表情动作，不代表情绪。'},
  body:{name:'动作',unit:'',note:'肩线倾斜、上身移位和手腕移动的相对幅度。数值只用于定位动作，镜头移动也会影响结果。'},
}
export function clockText(at:number) {
  return Math.floor(at/60).toString().padStart(2,'0')+':'+Math.floor(at%60).toString().padStart(2,'0')
}
const eventChannel:Record<MomentKind,Channel>={
  pause:'db',level:'db',pitch:'pitch',corners:'face',brows:'face',turn:'face',tilt:'body',shift:'body',hands:'body',
}
export function describe(moment:Moment) {
  const v=moment.change, up=v>0, n=Math.abs(v)
  const name:Record<MomentKind,string>={
    pause:`句间停顿约${n}秒`,
    level:`音量比本题中位数${up?'高':'低'}${n}分贝`,
    pitch:`音高比本题中位数${up?'高':'低'}${n}赫兹`,
    corners:up?'嘴角上扬幅度增加':'嘴角上扬幅度减小',
    brows:up?'眉部抬起':'眉部回落',
    turn:'头部朝向变化',
    tilt:`肩线角度变化约${n}°`,
    shift:'上身位置变化',
    hands:'手部连续移动',
  }
  return {...moment,channel:eventChannel[moment.kind],name:name[moment.kind]}
}

export function targetFor(e:Moment){
  const targets:Record<MomentKind,string>={
    pause:'先说一句结论，停一下，再补一条依据。想清楚再说，不必刻意消除停顿。',
    pitch:'挑一个关键词自然加重，随后回到平时的语调。对照两次回答，听起来是否更清楚？',
    level:'保持和麦克风的距离，把结论说完整，尤其留意句尾是否还能听清。',
    corners:'回想这一刻在讲什么。重练时让表情跟着内容自然变化，不需要一直微笑。',
    brows:'换一种更熟悉的说法再讲一遍。眉部动作用来定位片段，不需要刻意控制。',
    turn:'如果需要看笔记，读完关键词再回到镜头方向，试着完整讲一句。',
    tilt:'固定镜头位置，找到舒适的坐姿，再讲一遍同一个例子。',
    shift:'在镜头里给上身留一点活动空间，试着讲完一句再移动位置。',
    hands:'选一个步骤或数字配合手势，其他地方放松双手。确认动作在镜头范围内。',
  }
  return targets[e.kind]
}
export function practiceNote(r:DeliveryReport) {
  if(!r.pitch||r.voiced<1.5)return '可用声音较短。下次试着用两句话说明自己的工作和结果，再看变化。'
  if(r.pauses)return `这题有${r.pauses}处超过1.2秒的停顿，最长约${r.longest}秒。可以把“我做了什么”和“结果怎样”分成两句，试着把停顿放在两句之间。`
  if(r.level && r.level.high-r.level.low>14)return '这题的收音强弱有明显变化。可保持与麦克风的距离，再说一次关键结论，对照音量走势。'
  if(r.moments.some(e=>e.kind==='shift'||e.kind==='tilt'))return '试着在说结论时保持坐姿稳定，讲流程时再配合手势。可以对照时间轴，看动作出现在回答的哪一段。'
  if(r.moments.some(e=>e.kind==='hands'))return '可以把一次手势留给关键数字或步骤。再练一遍，对照手势和语音重音的时间点。'
  return '再试一次，先用一句话说结果，再解释过程。对照两次回答的音高和停顿，挑选自己更满意的表达方式。'
}
export function seriesPoints(trace:Point[], channel:Channel, seconds:number, comparison:Point[] = []) {
  const data=[...trace,...comparison].map(t=>t[channel]).filter((n):n is number=>n!=null && Number.isFinite(n))
  const width=Math.max(1,seconds)
  const low=data.length?Math.min(...data):0, high=data.length?Math.max(...data):1
  const minSpan=channel==='pitch'?28:channel==='db'?10:channel==='centroid'?90:12
  const span=Math.max(minSpan,high-low)
  const mid=(low+high)/2
  return trace.map(p=>{
    const value=p[channel]
    return {at:p.at,x:Math.min(1000,1000*(p.at+.5)/width),
      y:value==null?null:Math.round(51-(value-mid)*73/span),value}
  })
}
