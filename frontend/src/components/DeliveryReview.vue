<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { Activity, ArrowRight, ChevronDown, ChevronLeft, ChevronRight, Clock3, LockKeyhole, Trash2 } from 'lucide-vue-next'
import DeliveryRehearsal from './DeliveryRehearsal.vue'
import { changedEvent, clearReports, readReport } from '../delivery/journal'
import { channels, clockText, describe, practiceNote, targetFor, seriesPoints, type Channel } from '../delivery/insights'
import type { Band, DeliveryReport, Moment } from '../delivery/meter'

type Item={turn_id?:string;event_id?:string;stage_title?:string;question?:string;answer?:string}
const props=defineProps<{sessionId:string;items:Item[];open?:boolean;canRehearse?:boolean}>()
const revision=ref(0), expanded=ref(!!props.open),confirming=ref(false),problem=ref('')
const selected=ref(''), channel=ref<Channel>('pitch'),cursor=ref(0),compare=ref(false)
const practicing=ref(false)
const rehearsal=shallowRef<{id:string;report:DeliveryReport}>()
const rehearsed=computed(()=>rehearsal.value?.id===current.value?.id ? rehearsal.value?.report : undefined)
const showTake=ref(false)
const comparingTake=computed(()=>!!rehearsed.value && showTake.value)
function compareTake(report:DeliveryReport){
  if(!current.value)return
  rehearsal.value={id:current.value.id,report}
  practicing.value=false
  showTake.value=true
  compare.value=true
  showSeries('pitch')
}
const bump=()=>{revision.value++}
onMounted(()=>window.addEventListener(changedEvent,bump))
onBeforeUnmount(()=>window.removeEventListener(changedEvent,bump))
const rows=computed(()=>{
  void revision.value
  return props.items.flatMap((item,i)=>{
    const id=item.turn_id ?? item.event_id
    if(!id)return []
    const stored=readReport(props.sessionId,id)
    return stored?[{...stored,id,order:i+1,label:item.stage_title??'面试作答',question:item.question,answer:item.answer}]:[]
  })
})
const position=computed(()=>Math.max(0,rows.value.findIndex(t=>t.id===selected.value)))
const current=computed(()=>rows.value[position.value])
const r=computed<DeliveryReport|undefined>(()=>comparingTake.value?rehearsed.value:current.value?.report)
const previous=computed(()=>comparingTake.value?current.value:rows.value[position.value-1])
const peer=computed(()=>compare.value?previous.value?.report:undefined)
const length=computed(()=>Math.max(r.value?.seconds??0,peer.value?.seconds??0))
const chart=computed(()=>seriesPoints(r.value?.trace??[],channel.value,length.value,peer.value?.trace))
const value=computed(()=>!r.value || cursor.value>=r.value.seconds?undefined:
  chart.value.reduce((a,b)=>Math.abs(b.at-cursor.value)<Math.abs(a.at-cursor.value)?b:a,chart.value[0]))
const events=computed(()=>r.value?.moments.map(describe)??[])
const visibleEvents=computed(()=>events.value.filter(e=>e.channel===channel.value))
const choices=computed(()=> (Object.keys(channels) as Channel[]).filter(c=> r.value?.camera||!['face','body'].includes(c)))
function line(points:ReturnType<typeof seriesPoints>){
  let connected=false
  return points.map(p=>{
    if(p.y==null){connected=false;return ''}
    const op=connected?'L':'M'
    connected=true
    return op+p.x+' '+p.y
  }).join(' ')
}
const path=computed(()=>line(chart.value))
const peerPath=computed(()=>peer.value?line(seriesPoints(peer.value.trace,channel.value,length.value,r.value?.trace)):'')
const lastEvent=shallowRef<Moment>()
const time=computed(()=>lastEvent.value?.at??value.value?.at??cursor.value)
watch(length,span=>{cursor.value=Math.min(cursor.value,Math.max(0,Math.ceil(span)-1))})
const mark=computed(()=>Math.max(0,Math.min(100,100*(lastEvent.value?.at??((value.value?.at??cursor.value)+.5))/Math.max(1,length.value))))
const fragment=computed(()=>{
  const span=r.value?.spans?.find(s=>s.from<=time.value+.5&&s.to>=time.value)
  const answer=current.value?.answer
  return span && answer ? answer.slice(span.index,span.index+span.length) : ''
})
function focusMoment(m:Moment) {
  channel.value=describe(m).channel
  cursor.value=Math.floor(m.at)
  lastEvent.value=m
}
function showSeries(key:Channel){
  channel.value=key
  lastEvent.value=undefined
  cursor.value=chart.value.find(p=>p.value!=null)?.at??0
}
function seek(event:Event) {
  lastEvent.value=undefined
  cursor.value=Number((event.target as HTMLInputElement).value)
}
function pick(id:string) {selected.value=id}
watch(()=>current.value?.id,id=>{
  if(!id){practicing.value=false;rehearsal.value=undefined;return}
  practicing.value=false
  showTake.value=false
  if(!r.value)return
  selected.value=id
  confirming.value=false
  if(position.value===0)compare.value=false
  showSeries(r.value.pitch?'pitch':r.value.camera?'face':'db')
},{immediate:true})
function erase(){
  rehearsal.value=undefined
  try{clearReports(props.sessionId)}catch{problem.value='浏览器未允许清除，请检查本机存储权限。'}
  confirming.value=false
}
function metric(b?:Band){return b?.mid??'—'}
function span(b?:Band){return b?`主要范围 ${b.low}–${b.high}`:'可用声音较短'}
function coverage(n:number,frames:number){return frames?Math.round(n/frames*100)+'%':'未采到'}
function figures(v:DeliveryReport){
  return [
    {title:'音高中位数',value:metric(v.pitch),unit:'Hz',hint:span(v.pitch)},
    {title:'音量中位数',value:metric(v.level),unit:'dBFS',hint:span(v.level)},
    {title:'估计语速',value:v.pace??'—',unit:'字/分',hint:v.pace?'按听写估算':'需要较完整的一句话'},
    {title:'句间停顿',value:v.pitch?v.pauses:'—',unit:'次',hint:v.longest?'最长 '+v.longest+'秒':'间隔至少1.2秒'},
  ]
}
</script>
<template>
  <section class="delivery-review" v-if="rows.length" aria-label="临场复盘">
    <div class="review-head">
      <button class="review-toggle" :aria-expanded="expanded" @click="expanded=!expanded">
        <Activity/><b>临场复盘</b><span>{{rows.length}}次作答</span><ChevronDown :class="{reverse:expanded}"/>
      </button>
      <span class="local"><LockKeyhole/>仅本机 · 不计分</span>
    </div>
    <div v-if="expanded && current && r" class="review-main">
      <div class="review-select">
        <div class="pager" v-if="rows.length>1">
          <button title="上一条作答" aria-label="上一条临场记录" :disabled="position===0" @click="pick(rows[position-1].id)"><ChevronLeft/></button>
          <select v-model="selected" aria-label="选择要复盘的作答">
            <option v-for="(row,i) in rows" :value="row.id" :key="row.id">{{i+1}} · {{row.label}}</option>
          </select>
          <button title="下一条作答" aria-label="下一条临场记录" :disabled="position===rows.length-1" @click="pick(rows[position+1].id)"><ChevronRight/></button>
        </div>
        <strong v-else>{{current.label}}</strong>
        <span><Clock3/>作答时段 {{r.seconds}}秒</span>
        <label v-if="previous"><input v-model="compare" type="checkbox"/>{{comparingTake?'对照面试原答':'对照上次作答'}}</label>
        <button v-if="canRehearse" class="retry-local" @click="practicing=true">再练本题</button>
      </div>
      <p class="review-question">{{current.question}}</p>
      <DeliveryRehearsal :goal="lastEvent?targetFor(lastEvent):practiceNote(r)" v-if="practicing && canRehearse" :session-id="sessionId" :turn-id="current.id" :question="current.question"
        @complete="compareTake" @cancel="practicing=false"/>
      <div class="retry-tabs" v-if="rehearsed">
        <button :aria-pressed="!comparingTake" @click="showTake=false;compare=false;showSeries('pitch')">面试原答</button>
        <button :aria-pressed="comparingTake" @click="showTake=true;compare=true;showSeries('pitch')">本地重练</button>
        <small>重练不会改写原答，刷新后清除。</small>
      </div>
      <div class="metrics">
        <div v-for="(item,i) in figures(r)" :key="item.title">
          <span>{{item.title}}</span>
          <div><strong>{{item.value}}</strong><small>{{item.unit}}</small></div>
          <small v-if="compare && previous">{{comparingTake?'原答':'上次'}} {{figures(previous.report)[i].value}} {{item.unit}}</small>
          <small v-else>{{item.hint}}</small>
        </div>
      </div>
      <div class="plot-box">
        <div class="plot-head">
          <div class="channels" aria-label="选择变化指标" role="group">
            <button v-for="c in choices" :key="c" :aria-pressed="channel===c" @click="showSeries(c)">{{channels[c].name}}</button>
          </div>
          <output><b>{{clockText(time)}}</b> · {{value?.value==null?'无样本':value.value+' '+channels[channel].unit}}</output>
        </div>
        <div v-if="chart.some(p=>p.value!=null)" class="chart-area">
          <div class="drawing">
            <svg class="plot" viewBox="0 0 1000 100" preserveAspectRatio="none" role="img" :aria-label="channels[channel].name+'变化图'">
              <path class="guides" d="M0 15H1000 M0 50H1000 M0 85H1000" vector-effect="non-scaling-stroke"/>
              <path v-if="peerPath" :d="peerPath" class="peer-line" vector-effect="non-scaling-stroke"/>
              <path :d="path" class="chart-line" vector-effect="non-scaling-stroke"/>
              <template v-for="p in chart" :key="p.at"><circle v-if="p.y!=null" :cx="p.x" :cy="p.y" r="2.7"/></template>
            </svg>
            <i class="cursor" :style="{left:mark+'%'}"></i>
            <i v-if="value?.y!=null" class="cursor-dot" :style="{top:value.y+'%',left:(value.x/10)+'%'}"></i>
            <i class="flag" v-for="(e,i) in visibleEvents" :key="i" :style="{left:Math.min(99,e.at/length*100)+'%'}"/>
            <input type="range" :min="0" :max="Math.max(1,Math.ceil(length)-1)" :value="cursor" @input="seek" aria-label="定位到本题作答的秒数"/>
          </div>
          <div class="plot-caption"><span>00:00</span><span>{{peerPath?(comparingTake?'实线为重练，虚线为面试原答':'实线为本次，虚线为上次作答'):'拖动查看每秒变化'}}</span><span>{{clockText(length)}}</span></div>
        </div>
        <p v-else class="missing">这段没有足够的{{channels[channel].name}}数据，暂不绘制曲线。</p>
        <p class="metric-note" v-if="fragment">这段听写与提交内容一致 · 「{{fragment}}」</p>
        <p class="metric-note">{{channels[channel].note}}</p>
      </div>
      <div v-if="r.camera" class="coverage">
        <b>画面覆盖</b><span>面部 {{coverage(r.camera.face,r.camera.frames)}}</span>
        <span>双肩 {{coverage(r.camera.shoulders,r.camera.frames)}}</span><span>手部 {{coverage(r.camera.hands,r.camera.frames)}}</span>
        <small v-if="r.camera.multiple">多人同框的{{r.camera.multiple}}帧已排除。</small>
        <small v-if="!r.camera.hands">没有可用的手部画面，无法判断手势。</small>
      </div>
      <div v-if="events.length" class="moments">
        <h4>值得回看的时刻</h4>
        <div class="moment-list">
          <button v-for="(e,i) in events" :key="i" :aria-pressed="lastEvent===e" @click="focusMoment(e)">
            <span>{{clockText(e.at)}}</span>{{e.name}}<ArrowRight/>
          </button>
        </div>
      </div>
      <p class="practice-tip">{{lastEvent?targetFor(lastEvent):practiceNote(r)}}
        <button v-if="lastEvent && canRehearse" class="target-retry" @click="practicing=true">带着这个目标重练</button>
      </p>
      <div class="review-notes">
        <span>只看本题的作答时段。主要范围为第10至90百分位。未保存音视频，不推断情绪或能力。</span>
        <span v-if="r.clipped">本题只分析了前20分钟。</span>
        <span v-if="current.volatile">浏览器存储不可用。刷新后这条摘要会消失。</span>
        <button v-if="!confirming" class="erase" @click="confirming=true"><Trash2/>清除本场摘要</button>
        <div v-else class="confirm-erase">
          仅清除此标签页的临场摘要，已提交的回答仍保留。
          <button @click="confirming=false">取消</button>
          <button class="erase" @click="erase">确认清除</button>
        </div>
        <span v-if="problem" role="alert">{{problem}}</span>
      </div>
    </div>
  </section>
</template>
<style scoped src="./deliveryReview.css"></style>
