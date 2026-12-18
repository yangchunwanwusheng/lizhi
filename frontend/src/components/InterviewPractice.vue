<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowLeft, Braces, Check, Loader2, Sparkles, Undo2 } from 'lucide-vue-next'
import { api, type CodingAdvice, type InterviewSession } from '../api'

const props = defineProps<{
  missionId: string
  session: InterviewSession
  source: string
  running: boolean
  refresh: () => Promise<void>
  leave: () => Promise<void>
}>()
const emit = defineEmits<{ apply: [source: string]; busy: [value: boolean]; assisted: [] }>()
const challenge = computed(() => props.session.challenge!)
const vibe = computed(() => challenge.value.mode === 'vibe')
const prompt = ref('')
const response = ref<CodingAdvice>()
const busy = ref(false)
const issue = ref('')
const target = ref('')
const applied = ref(false)
const confirmLeave = ref(false)
const promptBox = ref<HTMLTextAreaElement>()
const assistantOpen = ref(false)
async function ask() {
  if (busy.value || props.running || !prompt.value.trim()) return
  busy.value = true
  emit('busy', true)
  issue.value = ''
  response.value = undefined
  target.value = props.source
  applied.value = false
  try {
    response.value = await api.codingHelp(props.missionId, {
      challenge_id: challenge.value.id, source: props.source, prompt: prompt.value.trim(),
      expected_revision: props.session.revision,
    })
    emit('assisted')
  } catch (e) {
    issue.value = e instanceof Error ? e.message : '协作暂时不可用，请核对连接。'
  } finally {
    await props.refresh()
    busy.value = false
    emit('busy',false)
  }
}
function includeFeedback() {
  const reason = response.value?.code_issue
  if (!reason) return
  const correction='上次建议未通过本题校验。'+reason+'请根据允许的调用范围重新给出完整实现。'
  if (!prompt.value.includes(correction)) {
    if (prompt.value.length + correction.length + 1 > 1200) {
      issue.value='请先精简原要求，便于加入校验意见。'
      return
    }
    prompt.value+='\n'+correction
  }
  promptBox.value?.focus()
}
function use() {
  if (!response.value?.proposed_code || props.running) return
  if (props.source !== (applied.value ? response.value.proposed_code : target.value)) {
    issue.value = '编辑器内容已变化，请手动合并，或基于新版本再次请求。'
    return
  }
  emit('apply', applied.value ? target.value : response.value.proposed_code)
  applied.value = !applied.value
  issue.value = ''
}
async function skip() {
  if (busy.value || props.running) return
  busy.value = true
  emit('busy', true)
  try { await props.leave() }
  catch (e) { issue.value = e instanceof Error ? e.message : '暂时无法回到面试。' }
  finally { busy.value=false; emit('busy',false) }
}
</script>

<template>
  <aside class="sheet practice">
    <h2><component :is="vibe ? Sparkles : Braces"/>{{vibe?'Vibe Coding':'代码实战'}}</h2>
    <p>原场已暂停。先运行测试，确认后再提交。返回时面试官会引用这次结果。</p>
    <button v-if="vibe" class="toggle-ai btn-secondary" :aria-expanded="assistantOpen" @click="assistantOpen=!assistantOpen">
      <Sparkles/>{{assistantOpen?'收起编码助手':'展开编码助手'}}
    </button>
    <div v-if="vibe" class="assistant" :class="{ expanded: assistantOpen }">
      <label for="ask-ai">编码助手</label>
      <textarea id="ask-ai" ref="promptBox" v-model="prompt" :disabled="busy" maxlength="1200" rows="4" placeholder="说明你的目标和约束，或让助手检查一处边界…"/>
      <small>请求会发送当前代码和题面，记录为有辅助。建议经你确认后才写入编辑器。</small>
      <button class="btn-primary" @click="ask" :disabled="busy || running || prompt.trim().length<2 || source.length>12000">
        <Loader2 v-if="busy" class="animate-spin"/><Sparkles v-else/>{{busy?'正在处理…':'请求编码建议'}}
      </button>
      <small v-if="source.length>12000">协作草稿上限12000字，请精简后再试。</small>
      <article v-if="response">
        <p>{{response.explanation}}</p>
        <template v-if="response.code_issue">
          <p role="alert" class="text-warning">未采用建议代码。{{response.code_issue}}</p>
          <button class="btn-secondary mt-2" @click="includeFeedback">将校验意见填入要求</button>
        </template>
        <template v-if="response.proposed_code">
          <details><summary>查看建议代码</summary><pre>{{response.proposed_code}}</pre></details>
          <button class="btn-secondary" @click="use" :disabled="busy||running">
            <component :is="applied?Undo2:Check"/>{{applied?'撤销本次应用':'采用建议代码'}}
          </button>
        </template>
      </article>
    </div>
    <p v-else>你可以独立完成，也可以查看题目提示。提示使用情况会随提交一同记录。</p>
    <p v-if="issue" class="text-warning" role="alert">{{issue}}</p>
    <div class="leave">
      <template v-if="confirmLeave">
        <p>离开后本次草稿不会作为提交，仍可口头作答。</p>
        <button class="btn-secondary" @click="skip" :disabled="running || busy">确认返回</button>
        <button class="ml-2" @click="confirmLeave=false">继续实战</button>
      </template>
      <button class="btn-secondary" v-else :disabled="busy || running" @click="confirmLeave=true"><ArrowLeft/>不提交，回到面试</button>
    </div>
  </aside>
</template>
<style scoped>
.practice{display:flex;flex-direction:column;gap:14px;min-height:0;min-width:0;padding:19px;overflow:auto;font-size:14px;overflow-wrap:anywhere}
.practice>*{flex-shrink:0}
h2{display:flex;gap:8px;align-items:center;color:var(--color-brand);font-size:17px;font-weight:620}
svg{width:17px;height:17px}
p,small{font-size:13px;line-height:1.75;white-space:pre-wrap}small{font-size:12px;color:var(--color-muted)}
label{border-top:1px solid var(--color-line);padding-top:16px;font-weight:600}
.practice .toggle-ai{display:none}
.assistant{display:flex;flex-direction:column;gap:12px}
textarea{width:100%;padding:10px;resize:vertical;line-height:1.7;border:1px solid var(--color-edge);border-radius:9px}
summary{color:var(--color-brand);margin:10px 0;font-size:13px}
pre{overflow:auto;padding:9px;background:#f5f8f7;max-height:300px;font-size:12px}
.leave{margin-top:auto;border-top:1px solid var(--color-line);padding-top:15px;font-size:13px}
.leave p{margin-bottom:9px}
@media(max-width:1000px),(max-height:620px){
  .practice{flex:none;gap:9px;padding:14px}
  .practice .toggle-ai{display:inline-flex}
  .assistant:not(.expanded){display:none}
  .leave{border:0;padding-top:0}
}
</style>
