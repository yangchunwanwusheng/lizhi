/** Optional prompts during a practice answer. Do not infer mental state or rank people. */
export type PaceHint='start'|'rest'|'slow'|'quiet'
export interface PaceSample {
  seconds:number
  lastVoice?:number
  pauses:number
  units:number
  voiced:number
  pace?:number
  previousPace?:number
  previousLevel?:number
  level?:number
}
export function paceHint(sample:PaceSample):PaceHint|undefined {
  if(sample.seconds>=8 && sample.lastVoice==null && sample.units===0)return 'start'
  if(sample.lastVoice==null || sample.voiced<1)return
  const gap=sample.seconds-sample.lastVoice
  if(gap>=5 || (sample.pauses>=2 && gap>=1.4))return 'rest'
  // Do not put up a prompt while a sentence is in progress.
  if(sample.units<16||sample.seconds<7||gap<.65)return
  if(sample.previousPace && sample.pace && sample.pace>sample.previousPace*1.25)return 'slow'
  if(sample.previousLevel!=null && sample.level!=null && sample.level<sample.previousLevel-8)return 'quiet'
}
export const hintCopy:Record<PaceHint,string>={
  start:'还在组织思路？可以先从一个具体例子开始。',
  rest:'可以留一点时间，想好下一句再继续。',
  slow:'这次比上一题说得快。试试先说一句结论，停一下再举例。',
  quiet:'收音比上一题轻了些，可以先确认一下麦克风的距离。',
}
export function spokenControl(text:string):'support'|'pause'|'slower'|'guide'|undefined{
  const s=text.replace(/[\s，。！、？,.?!]/gu,'')
  if(/^(?:我有点紧张|我现在有点紧张|感觉有点紧张|我有些紧张)$/.test(s))return 'support'
  if(/^(?:我想缓一缓|我有点紧张让我缓一缓|让我先缓一缓|我想暂停一下|请暂停面试)$/.test(s))return 'pause'
  if(/^(?:请说慢一点|能不能说慢一点|请慢一点再说一遍|慢点再说一遍|说慢一点)$/.test(s))return 'slower'
  if(/^(?:请把问题拆开|能不能一步一步问|一次问一点|可以一步一步问吗)$/.test(s))return 'guide'
}
const defaultSteps=['先说你的判断','补一个亲自做过的例子','说明你怎么知道结果成立']
const stageSteps:Record<string,string[]>={
  intro:['挑一件与岗位有关的事','只说你亲自做的那一步','说清结果和你的贡献'],
  resume:['交代当时要解决的问题','说说你为什么这样选','说明交付后发生了什么'],
  project:['先定位本题对应的代码','说出这次输入下的预期','指出你想核对的依据'],
  knowledge:['先说一个具体条件','说明它会带来什么后果','想想怎样核对这个后果'],
  design:['先讲一个实际请求','沿着请求说清主要步骤','想想其中一步失败会怎样'],
  code:['说出你要验证的行为','选一个便于说明的输入','说明你准备怎么核对结果'],
  vibe:['先划清你负责的部分','交代哪些交给了助手','说说你怎样验收'],
  match:['挑一项岗位要求','对应到自己的经历','补充能说明结果的依据'],
  questions:['挑一个最想了解的方面','说明为什么在意','整理成一个具体问题'],
}
export function stepsFor(stage:string){return stageSteps[stage]||defaultSteps}
