<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { api, type StudioReport } from '../api'
import { workbenchResultLabel, type WorkbenchHandback, type WorkbenchLineage } from '../workbench'

const props = defineProps<{
  report: StudioReport
  returnAnchor?: string
  openRepractice: (lineage: WorkbenchLineage) => Promise<void>
}>()
const emit = defineEmits<{ openResult: [id: string, anchor: string] }>()
const followups = ref<WorkbenchHandback[]>([])
const skipped = ref<WorkbenchHandback[]>([])
const busy = ref('')
const error = ref('')

const origins = computed(() => [
  ...[...props.report.turns, ...props.report.reference_evals].filter(turn => turn.turn_id).map(turn => ({
    id: 'turn-' + turn.turn_id, title: String(turn.question), answer: String(turn.answer),
    feedback: String(turn.summary || ''), detail: '', challengeId: '',
    lineage: { source_turn_id: String(turn.turn_id) },
  })),
  ...props.report.attempts.filter(attempt => attempt.record_id && attempt.entry_source !== 'report').map(attempt => ({
    id: 'attempt-' + attempt.record_id, title: String(attempt.title || attempt.task_id || '代码实战'), answer: '',
    feedback: String(attempt.feedback || ''), detail: attempt.passed ? '首次提交 · 通过' : '首次提交 · 未通过',
    challengeId: String(attempt.challenge_id || ''), lineage: { parent_attempt_id: String(attempt.record_id) },
  })),
  ...skipped.value.map(result => ({
    id: 'skip-' + result.record_id, title: result.title || result.challenge_brief || '面试实战', answer: '',
    feedback: result.reason || '', detail: '已跳过', challengeId: result.challenge_id, lineage: null,
  })),
])

async function loadFollowups() {
  try {
    const missionId = props.report.mission.id
    const [repractice, passedOver] = await Promise.all([
      api.workbenchSubmissions(missionId, { source_report_id: missionId }),
      api.workbenchSubmissions(missionId, { status: 'skipped', entry_source: 'interview' }),
    ])
    followups.value = repractice.submissions
    skipped.value = passedOver.submissions
    await focusOrigin()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '暂时无法读取复练结果'
  }
}

watch(() => props.report.mission.id, loadFollowups, { immediate: true })
watch(() => props.returnAnchor, focusOrigin, { immediate: true })

async function focusOrigin() {
  if (!props.returnAnchor) return
  await nextTick()
  document.getElementById(`wb-report-${props.returnAnchor}`)?.focus()
}

async function start(id: string, lineage: WorkbenchLineage) {
  if (busy.value) return
  busy.value = id
  error.value = ''
  try {
    await props.openRepractice({ ...lineage, source_report_id: props.report.mission.id, source_feedback_id: id })
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '暂时无法发起复练'
  } finally {
    busy.value = ''
  }
}
</script>

<template>
  <section v-if="origins.length" class="space-y-3">
    <h2 class="text-[14.5px] font-semibold">反馈复练</h2>
    <p v-if="error" role="alert" class="text-sm text-rose-300">{{ error }}</p>
    <article v-for="origin in origins" :id="`wb-report-${origin.id}`" :key="origin.id" tabindex="-1"
      class="space-y-2 rounded-md border border-white/10 bg-[#18181B] p-3 text-sm"
      :class="{ 'border-[#8B7CF6]': returnAnchor === origin.id }">
      <h3 class="font-medium">{{ origin.title }}</h3>
      <p v-if="origin.answer" class="whitespace-pre-line text-xs text-[#B0B0BA]">原回答 · {{ origin.answer }}</p>
      <p v-if="origin.detail || origin.feedback" class="text-xs text-[#B0B0BA]">{{ [origin.detail, origin.feedback].filter(Boolean).join(' · ') }}</p>
      <div class="flex flex-wrap gap-2">
        <button v-if="origin.lineage" type="button" class="btn-secondary rounded px-2 py-1 text-xs" :disabled="Boolean(busy)"
          @click="start(origin.id, origin.lineage)">
          {{ busy === origin.id ? '正在打开…' : '练习工单超时变体' }}
        </button>
        <button v-if="origin.challengeId" type="button" class="btn-secondary rounded px-2 py-1 text-xs"
          @click="emit('openResult', origin.challengeId, origin.id)">{{ origin.lineage ? '查看原提交' : '查看挑战' }}</button>
      </div>
      <ul v-if="followups.some(result => result.return_to.anchor === origin.id)" class="space-y-1 border-t border-white/10 pt-2">
        <template v-for="result in followups" :key="result.record_id">
          <li v-if="result.return_to.anchor === origin.id" class="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span>复练 · {{ workbenchResultLabel(result) }} · {{ new Date(result.created_at).toLocaleString() }}</span>
            <button type="button" class="btn-secondary rounded px-2 py-1" @click="emit('openResult', result.challenge_id, origin.id)">查看复练结果</button>
          </li>
        </template>
      </ul>
    </article>
  </section>
</template>
