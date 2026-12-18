<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { ArrowDownRight, ArrowUpRight, AudioLines, Braces, ChevronRight, FileText, ListChecks, Quote } from 'lucide-vue-next'
import { api, type StudioReport } from '../api'
import { readDraft, writeDraft } from '../interviewDrafts'
import ReviewAttempts from './ReviewAttempts.vue'
import VoiceInterview from './VoiceInterview.vue'

const props = defineProps<{
  report: StudioReport
  initialSessionId?: string
  focusTurnId?: string
}>()

const emit = defineEmits<{
  (e: 'open-lab', labId: string, turnId: string, sessionId: string): void
  (e: 'saved'): void
}>()

const selectedSession = ref(props.initialSessionId ?? '')
const selectedTurn = ref(props.focusTurnId ?? '')
const editing = ref(false)
const voiceEnabled = ref(false)
const voice = ref<InstanceType<typeof VoiceInterview> | null>(null)
const field = ref<HTMLTextAreaElement | null>(null)
const answer = ref('')
const saving = ref(false)
const status = ref('')
const error = ref('')
const original = computed(() => new Map(props.report.turns.map(turn => [turn.turn_id, turn])))
const rows = computed(() => (props.report.interview_review?.turns ?? []).flatMap(review => {
  const turn = original.value.get(review.turn_id)
  return turn ? [{ review, turn }] : []
}))
const sessions = computed(() => [...new Set([
  ...rows.value.map(({ turn }) => turn.session_id ?? 'untimed'),
  ...(props.initialSessionId ? [props.initialSessionId] : []),
])])
const visible = computed(() => rows.value.filter(({ turn }) =>
  !selectedSession.value || (turn.session_id ?? 'untimed') === selectedSession.value,
))
const active = computed(() => visible.value.find(({ review }) => review.turn_id === selectedTurn.value) ?? visible.value[0])
const draftKey = computed(() => `pp_review_draft:${props.report.mission.id}:${active.value?.review.turn_id ?? ''}`)
const practiceCount = computed(() => visible.value.reduce((count, { review }) => count + review.answers.length + review.attempts.length, 0))
const matchedQuotes = computed(() => (active.value?.turn.quote_alignments ?? []).filter(item =>
  item.covered && item.matched_quote && active.value?.turn.answer.includes(item.matched_quote),
))

watch(draftKey, key => {
  answer.value = readDraft(key)
  editing.value = Boolean(answer.value)
  voiceEnabled.value = false
  status.value = ''
  error.value = ''
}, { immediate: true })

function updateDraft(value: string) {
  answer.value = value.slice(0, 8000)
  writeDraft(draftKey.value, answer.value)
}

async function startPractice() {
  editing.value = true
  await nextTick()
  field.value?.focus()
}

async function savePractice() {
  const turnId = active.value?.review.turn_id
  if (!turnId || saving.value || answer.value.trim().length < 2) return
  if (voice.value?.prepareSubmit() === false) {
    voiceEnabled.value = true
    return
  }
  const key = draftKey.value
  saving.value = true
  status.value = ''
  error.value = ''
  try {
    await api.saveReviewAnswer(props.report.mission.id, turnId, answer.value)
    if (key === draftKey.value) {
      updateDraft('')
      voiceEnabled.value = false
      editing.value = false
      status.value = '复练已保存，可以与原答对照。'
    }
    emit('saved')
  } catch (cause) {
    if (key === draftKey.value) error.value = cause instanceof Error ? cause.message : '保存失败，请重试。'
  } finally {
    saving.value = false
  }
}

function toggleVoice() {
  if (voiceEnabled.value) voice.value?.stop()
  voiceEnabled.value = !voiceEnabled.value
}

const verdictLabels: Record<string, string> = {
  ungraded: '尚无语义评审',
  supported: '回答有依据',
  premise_corrected: '纠正题目前提',
  partial: '部分说明充分',
  contradicted: '回答与证据冲突',
  insufficient: '依据不足',
  prediction_correct: '预测正确',
  prediction_incorrect: '预测有误',
}

function verdictLabel(verdict?: string) {
  return (verdict && verdictLabels[verdict]) || '已记录'
}
</script>

<template>
  <section class="space-y-4" aria-labelledby="interview-review-heading">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 id="interview-review-heading" class="text-lg font-semibold text-[#F3F1FB]">逐题复盘</h2>
        <p class="mt-1 text-sm text-[#A8A5B4]">{{ visible.length }} 道已答问题 · {{ practiceCount }} 次复练</p>
      </div>
      <label v-if="sessions.length > 1" class="flex items-center gap-2 text-xs text-[#B5B1C1]">
        面试场次
        <select v-model="selectedSession" :disabled="saving" class="rounded-lg border border-white/15 bg-[#17161E] px-3 py-2 text-sm text-[#F3F1FB]">
          <option value="">本任务全部回答</option>
          <option v-for="(session, n) in sessions" :key="session" :value="session">
            {{ session === 'untimed' ? '未计时回答' : `面试场次 ${sessions.slice(0, n + 1).filter(id => id !== 'untimed').length}` }}
          </option>
        </select>
      </label>
    </div>

    <div v-if="!active" class="rounded-xl border border-dashed border-white/15 p-6 text-sm text-[#B5B1C1]">
      {{ selectedSession ? '本场还没有面试回答。' : '完成一道面试题后，这里会显示你的回答、依据和复练入口。' }}
    </div>
    <div v-else class="grid items-start gap-4 lg:grid-cols-[minmax(12rem,16rem)_minmax(0,1fr)]">
      <label class="block rounded-xl border border-white/10 bg-[#17161E] p-3 text-sm text-[#B5B1C1] lg:hidden">
        选择问题
        <select :value="active.review.turn_id" :disabled="saving" class="mt-2 block w-full rounded-md bg-[#201D2A] p-2 text-[#F3F1FB]"
          @change="selectedTurn = ($event.target as HTMLSelectElement).value">
          <option v-for="({ turn }, index) in visible" :key="turn.turn_id" :value="turn.turn_id">
            {{ index + 1 }}. {{ turn.question }}
          </option>
        </select>
      </label>
      <nav aria-label="面试问题" class="hidden max-h-[34rem] space-y-1 overflow-y-auto rounded-xl border border-white/10 bg-[#17161E] p-2 lg:sticky lg:top-4 lg:block">
        <button v-for="({ review, turn }, index) in visible" :key="turn.turn_id" type="button" :disabled="saving"
          :aria-current="active.review.turn_id === turn.turn_id ? 'true' : undefined"
          :class="active.review.turn_id === turn.turn_id ? 'border-[#8B7CF6]/40 bg-[#28223C]' : 'border-transparent hover:bg-white/5'"
          class="flex w-full items-start gap-2 rounded-lg border p-3 text-left" @click="selectedTurn = turn.turn_id">
          <span class="mt-0.5 shrink-0 font-mono text-xs text-[#B5A8FA]">{{ index + 1 }}</span>
          <span class="min-w-0 grow">
            <span class="line-clamp-2 break-words text-sm font-medium text-[#F3F1FB]">{{ turn.question }}</span>
            <span class="mt-1 block text-xs text-[#B5B1C1]">{{ review.answers.length + review.attempts.length }} 次复练</span>
          </span>
          <ChevronRight class="mt-0.5 h-4 w-4 shrink-0 text-[#B5A8FA]" />
        </button>
      </nav>

      <article :id="`review-${active.review.turn_id}`" :key="active.review.turn_id" tabindex="-1"
        class="min-w-0 rounded-2xl border border-[#6552A1]/45 bg-[#191720] shadow-[0_14px_48px_#08070e50]">
        <header class="rounded-t-2xl border-b border-white/10 bg-gradient-to-br from-[#292239] to-[#1B1825] px-5 py-5 sm:px-7">
          <span class="inline-flex items-center gap-1.5 rounded-full bg-[#B4A0FA]/15 px-2.5 py-1 text-xs font-medium text-[#D7CBFF]">
            <ListChecks class="h-3.5 w-3.5" /> {{ verdictLabel(active.turn.verdict) }}
          </span>
          <h3 class="mt-3 break-words text-lg font-semibold leading-relaxed text-[#F4F1FE] sm:text-xl">{{ active.turn.question }}</h3>
          <p v-if="active.turn.summary" class="mt-2 break-words text-sm leading-relaxed text-[#CEC8DD]">{{ active.turn.summary }}</p>
        </header>

        <div class="space-y-5 p-5 sm:px-7">
          <details :open="focusTurnId === active.review.turn_id" class="rounded-xl border border-white/10 bg-[#14131B] p-4">
            <summary class="cursor-pointer text-sm font-semibold text-[#E3D9FF]">查看当时的回答和依据</summary>
            <blockquote class="mt-3 flex gap-2 border-l-2 border-[#9B86F5] pl-3 text-sm leading-relaxed text-[#E2DEEA]">
              <Quote class="mt-1 h-4 w-4 shrink-0 text-[#AA97FA]" />
              <span class="min-w-0 whitespace-pre-wrap break-words">{{ active.turn.answer }}</span>
            </blockquote>
            <ul v-if="matchedQuotes.length" class="mt-3 space-y-2 text-xs text-[#BFB8CE]">
              <li v-for="(item, index) in matchedQuotes" :key="index">
                {{ item.claim }} <q class="text-[#DED2FC]">{{ item.matched_quote }}</q>
              </li>
            </ul>
            <p v-if="active.turn.uncertainty" class="mt-3 text-xs text-[#B5B1C1]">{{ active.turn.uncertainty }}</p>
            <ul v-if="active.turn.reference_points?.length" aria-label="参考要点" class="mt-3 list-inside list-disc space-y-1 text-xs leading-relaxed text-[#CCC4DA]">
              <li v-for="(point, index) in active.turn.reference_points" :key="index">{{ point }}</li>
            </ul>
            <details v-for="(source, index) in active.review.sources" :key="index" class="mt-3 rounded-lg border border-white/10 p-3 text-xs">
              <summary class="cursor-pointer break-all font-mono text-[#D7CBFF]">{{ source.path }}<span v-if="source.line_start"> · L{{ source.line_start }}–L{{ source.line_end }}</span></summary>
              <p class="mt-2 text-[#C9C3D4]">{{ source.claim ?? '原题代码（AST 格式化）' }}</p>
              <pre class="my-2 max-h-64 overflow-auto rounded bg-black/30 p-3"><code>{{ source.excerpt }}</code></pre>
              <a v-if="source.url" :href="source.url" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-1 underline">
                查看固定版本源码 <ArrowUpRight class="h-3 w-3" />
              </a>
            </details>
            <details v-if="active.review.source_diff" class="mt-3 text-xs">
              <summary class="cursor-pointer text-[#D7CBFF]">查看原题代码差异</summary>
              <pre class="mt-2 max-h-72 overflow-auto rounded bg-black/30 p-3"><code>{{ active.review.source_diff }}</code></pre>
            </details>
          </details>

          <div v-if="active.turn.gaps?.length || active.turn.strengths?.length" class="grid gap-3 text-sm sm:grid-cols-2">
            <div v-if="active.turn.strengths?.length" class="min-w-0 rounded-xl bg-emerald-300/[0.07] p-3">
              <p class="font-medium text-[#9FE6C5]">回答亮点</p>
              <ul class="mt-2 list-inside list-disc break-words text-[#DED9E8]"><li v-for="(item, n) in active.turn.strengths" :key="n">{{ item }}</li></ul>
            </div>
            <div v-if="active.turn.gaps?.length" class="min-w-0 rounded-xl bg-amber-300/[0.07] p-3">
              <p class="font-medium text-[#F1D193]">可以补充</p>
              <ul class="mt-2 list-inside list-disc break-words text-[#DED9E8]"><li v-for="(item, n) in active.turn.gaps" :key="n">{{ item }}</li></ul>
            </div>
          </div>

          <section class="space-y-3 border-t border-white/10 pt-4">
            <h4 class="text-base font-semibold text-[#F3F1FB]">下一步练习</h4>
            <p v-if="active.turn.next_step" class="break-words text-sm text-[#D0C5EB]">{{ active.turn.next_step }}</p>
            <div class="flex flex-wrap gap-2">
              <button type="button" class="inline-flex items-center gap-2 rounded-lg btn-primary px-4 py-2 text-sm" @click="startPractice">
                <FileText class="h-4 w-4" /> 复练表达
              </button>
              <details v-if="active.review.lab_choices.length" class="min-w-0 grow rounded-lg border border-white/10 bg-[#14131B] px-3 py-2">
                <summary class="cursor-pointer text-sm text-[#D7CBFF]">选择实战题</summary>
                <button v-for="lab in active.review.lab_choices" :key="lab.id" type="button" :disabled="saving"
                  class="mt-2 flex w-full items-center gap-2 rounded-lg bg-white/5 p-2.5 text-left text-xs text-[#E2DEEF] hover:bg-white/10"
                  @click="emit('open-lab', lab.id, active.review.turn_id, selectedSession)">
                  <Braces class="h-4 w-4 shrink-0 text-[#BDABF8]" />
                  <span class="min-w-0 grow break-words">{{ lab.independent ? '复测题' : '实战练习' }} · {{ lab.title }}</span>
                  <ArrowDownRight class="h-4 w-4 shrink-0" />
                </button>
              </details>
            </div>
            <form v-if="editing" class="space-y-3 rounded-xl border border-[#7661B1]/55 bg-[#211D30] p-4" @submit.prevent="savePractice">
              <label for="review-answer" class="block whitespace-pre-wrap break-words text-sm leading-relaxed text-[#EEE8F8]">{{ active.review.practice_prompt }}</label>
              <textarea id="review-answer" ref="field" :value="answer" :disabled="saving" maxlength="8000" rows="4"
                class="w-full rounded-lg border border-white/15 bg-[#14121C] p-3 text-sm text-[#F3F1FB]" @input="updateDraft(($event.target as HTMLTextAreaElement).value)" />
              <VoiceInterview :mission-id="report.mission.id" v-show="voiceEnabled" ref="voice" practice :question="active.review.practice_prompt" :scope="draftKey" :disabled="false"
                :busy="saving" :can-submit="answer.trim().length >= 2"
                @append="text => updateDraft([answer, text].filter(Boolean).join('\n'))" @submit="savePractice" />
              <div class="flex flex-wrap gap-2">
                <button type="submit" :disabled="saving || answer.trim().length < 2"
                  class="rounded-lg btn-primary px-3 py-2 text-xs disabled:opacity-50">{{ saving ? '保存中' : '保存自查回答' }}</button>
                <button type="button" :disabled="saving" class="inline-flex items-center gap-2 rounded-lg btn-secondary px-3 py-2 text-xs"
                  @click="toggleVoice"><AudioLines class="h-4 w-4" /> {{ voiceEnabled ? '收起本地语音' : '使用本地语音' }}</button>
              </div>
              <p v-if="error" class="text-xs text-[#FFAFB2]" role="alert">{{ error }}</p>
            </form>
            <p v-if="status" class="text-xs text-[#A3E6C7]" role="status">{{ status }}</p>
          </section>

          <section v-if="active.review.answers.length || active.review.attempts.length" class="space-y-3 border-t border-white/10 pt-4">
            <h4 class="text-base font-semibold text-[#F3F1FB]">本题复练记录</h4>
            <details v-for="(practice, n) in active.review.answers" :key="practice.id" :open="n === active.review.answers.length - 1"
              class="rounded-xl border border-white/10 bg-[#14131B] p-4 text-sm">
              <summary class="cursor-pointer font-medium text-[#E3D9FF]">表达复练 {{ n + 1 }} · 自查</summary>
              <p class="my-3 whitespace-pre-wrap break-words text-xs leading-relaxed text-[#B5B1C1]">{{ practice.question }}</p>
              <div class="grid gap-3 sm:grid-cols-2">
                <div class="min-w-0 rounded-lg bg-white/[0.04] p-3"><p class="mb-1 text-xs text-[#B5B1C1]">面试原答</p><p class="whitespace-pre-wrap break-words">{{ active.turn.answer }}</p></div>
                <div class="min-w-0 rounded-lg bg-[#B4A0FA]/10 p-3"><p class="mb-1 text-xs text-[#D7CBFF]">本次作答</p><p class="whitespace-pre-wrap break-words">{{ practice.answer }}</p></div>
              </div>
            </details>
            <ReviewAttempts :attempts="active.review.attempts" />
          </section>
        </div>
      </article>
    </div>
  </section>
</template>
