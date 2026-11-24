<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import {
  GitCompare,
  ShieldCheck,
  AlertTriangle,
  Sparkles,
  Send,
  Loader2,
  CheckCircle2,
  FlaskConical,
  Scale,
  Mic,
  MicOff,
  CornerDownRight,
} from 'lucide-vue-next'
import { api, type CounterfactualProbe, type VerificationResult, type WorkflowTraceStep } from '../api'

const props = defineProps<{
  missionId: string
  probes: CounterfactualProbe[]
  initialIndex: number
  passedProbes: string[]
}>()

const emit = defineEmits<{
  (e: 'navigate', tab: string): void
  (e: 'state-updated', trace?: WorkflowTraceStep[]): void
}>()

const activeIdx = ref(props.initialIndex || 0)
const viewMode = ref<'diff' | 'before' | 'after'>('diff')
const answerText = ref('')
const evaluating = ref(false)
const evalError = ref('')
const recording = ref(false)

// 多轮对话历史（当前探针）
interface TurnEntry {
  round: number
  question: string
  answer: string
  result: VerificationResult
}
const thread = ref<TurnEntry[]>([])
const activeQuestion = ref('')

const premiseCaseActive = ref(false)
const premiseProbe: CounterfactualProbe = {
  probe_id: 'cf-premise-pg-isolation',
  mutation_type: 'premise_trap',
  mutation_label: 'Critic-Verifier 纠错演练 · 错误前提反例',
  path: 'src/agent/worker_commit.py',
  symbol: 'dispatch_order_job',
  line_start: 1,
  line_end: 12,
  before_code:
    'async def dispatch_order_job(db, queue, order, request_id, fingerprint):\n' +
    '    existing = await db.find_receipt(order.mission_id, request_id)\n' +
    '    if existing:\n' +
    '        return existing.order_id\n' +
    '    db.add(order)\n' +
    '    await db.commit()',
  after_code:
    'async def dispatch_order_job(db, queue, order, request_id, fingerprint):\n' +
    '    # 反例测试：Read Committed 隔离级别下无法读取另一未提交事务的行\n' +
    '    db.add(order)\n' +
    '    await db.commit()',
  unified_diff:
    '--- a/src/agent/worker_commit.py\n' +
    '+++ b/src/agent/worker_commit.py (concurrency-premise-check)\n' +
    '@@ -1,6 +1,5 @@\n' +
    ' # PostgreSQL Read Committed 并发幂等场景\n' +
    '-# 并发请求 B 到达时，请求 A 正在事务中尚未 commit\n' +
    '+# 问：请求 B 如何在原事务提交前直接复用已生成的订单结果？',
  question:
    '【真实误判反例复现】在 PostgreSQL Read Committed 隔离级别下，请解释并发冲突请求如何在原事务提交前直接复用已生成的订单结果？（提示：你可以直接反驳题干前提不成立，现场检验两阶段对抗 Critic-Verifier！）',
  deterministic_oracle:
    'Read Committed 隔离级别下不可能在原事务提交前读取未提交行；唯一键冲突方需等待原事务提交后再回读结果（或回滚后自行插入）。',
  expected_reasoning_points: ['指出 Read Committed 下无法读取未提交事务', '说明唯一键冲突等待原事务提交后再回读结果'],
  skill_domain: 'permissions-recovery',
  ast_verified: true,
}

const currentProbe = computed<CounterfactualProbe | null>(() => {
  if (premiseCaseActive.value) return premiseProbe
  return props.probes[activeIdx.value] || null
})

function resetThread() {
  thread.value = []
  activeQuestion.value = currentProbe.value?.question || ''
  answerText.value = ''
  evalError.value = ''
}

const lastBoundProbeKey = ref('')

watch(
  () => `${props.initialIndex}::${props.probes[props.initialIndex]?.probe_id || ''}`,
  (newKey) => {
    if (newKey === lastBoundProbeKey.value) return
    lastBoundProbeKey.value = newKey
    activeIdx.value = props.initialIndex
    premiseCaseActive.value = false
    resetThread()
  },
  { immediate: true },
)

const diffLines = computed(() => {
  const diff = currentProbe.value?.unified_diff || ''
  return diff.split('\n').map((line, i) => {
    let kind: 'meta' | 'add' | 'del' | 'ctx' = 'ctx'
    if (line.startsWith('---') || line.startsWith('+++') || line.startsWith('@@')) kind = 'meta'
    else if (line.startsWith('+')) kind = 'add'
    else if (line.startsWith('-')) kind = 'del'
    return { num: i + 1, text: line, kind }
  })
})

function toggleVoiceInput() {
  const SpeechRecognition = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition
  if (!SpeechRecognition) {
    evalError.value = '当前浏览器不支持 Web Speech 语音转文字，请使用 Chrome/Edge 或直接打字'
    return
  }
  const recog = new SpeechRecognition()
  recog.lang = 'zh-CN'
  recog.interimResults = false
  recording.value = true
  recog.onresult = (event: any) => {
    const transcript = event.results?.[0]?.[0]?.transcript || ''
    if (transcript) {
      answerText.value = answerText.value ? `${answerText.value}\n${transcript}` : transcript
    }
  }
  recog.onerror = () => {
    recording.value = false
  }
  recog.onend = () => {
    recording.value = false
  }
  recog.start()
}

function fillSampleAnswer() {
  if (!currentProbe.value) return
  if (premiseCaseActive.value) {
    answerText.value =
      '这个题干的前提在 PostgreSQL Read Committed 隔离级别下是不成立的。原事务未提交前，另一连接查不到未提交行（0 行）；并发冲突方会在唯一键上阻塞等待，等原事务提交后再回读原结果，若原事务回滚则由冲突方插入自己的结果。'
    return
  }
  answerText.value = currentProbe.value.deterministic_oracle
}

async function submitEvaluation() {
  if (!currentProbe.value || !answerText.value.trim()) return
  evaluating.value = true
  evalError.value = ''
  const qText = activeQuestion.value || currentProbe.value.question
  const aText = answerText.value.trim()
  try {
    const res = await api.evalCounterfactual({
      mission_id: props.missionId || null,
      probe_id: currentProbe.value.probe_id,
      skill_domain: currentProbe.value.skill_domain,
      question: qText,
      answer: aText,
      unified_diff: currentProbe.value.unified_diff,
      deterministic_oracle: currentProbe.value.deterministic_oracle,
      expected_reasoning_points: currentProbe.value.expected_reasoning_points,
      evidence_id: currentProbe.value.probe_id,
      history: thread.value.map((t) => ({ question: t.question, answer: t.answer })),
    })
    thread.value.push({ round: thread.value.length + 1, question: qText, answer: aText, result: res })
    answerText.value = ''
    emit('state-updated', res.workflow_trace)
  } catch (err: any) {
    evalError.value = err?.message || '评估失败'
  } finally {
    evaluating.value = false
  }
}

function continueFollowup(q: string) {
  activeQuestion.value = q
}

const verdictMeta: Record<string, { label: string; cls: string }> = {
  premise_corrected: { label: '前提纠错通过 (Premise Corrected)', cls: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/40' },
  supported: { label: '因果推演充分 (Supported)', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' },
  partial: { label: '部分覆盖 (Partial)', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/40' },
  contradicted: { label: '与代码因果矛盾', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/40' },
  insufficient: { label: '尚缺关键推演依据', cls: 'bg-slate-500/15 text-slate-300 border-slate-500/40' },
}
</script>

<template>
  <div class="space-y-5">
    <!-- Top Probe Selector Bar -->
    <div class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800/80 bg-[#101521] px-4 py-3">
      <div class="flex flex-wrap items-center gap-2">
        <button
          v-for="(p, idx) in props.probes"
          :key="p.probe_id"
          @click="activeIdx = idx; premiseCaseActive = false; resetThread()"
          class="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition cursor-pointer"
          :class="
            !premiseCaseActive && activeIdx === idx
              ? 'border-indigo-400/60 bg-indigo-500/20 text-indigo-200'
              : 'border-slate-700/80 bg-slate-900/70 text-slate-400 hover:text-slate-200'
          "
        >
          <CheckCircle2 v-if="props.passedProbes.includes(p.probe_id)" class="h-3.5 w-3.5 text-emerald-400" />
          <span>探针 {{ idx + 1 }} · {{ p.mutation_label }}</span>
        </button>
        <button
          @click="premiseCaseActive = true; resetThread()"
          class="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition cursor-pointer"
          :class="
            premiseCaseActive
              ? 'border-cyan-400/60 bg-cyan-500/20 text-cyan-200'
              : 'border-slate-700/80 bg-slate-900/70 text-cyan-300/80 hover:border-cyan-500/40'
          "
        >
          <Scale class="h-3.5 w-3.5" />
          <span>实测 Critic-Verifier 错误前提反例</span>
        </button>
      </div>
      <span class="text-xs font-mono text-slate-500">2-Stage Adversarial Critic · 多轮自适应追问</span>
    </div>

    <div v-if="!currentProbe" class="rounded-2xl border border-dashed border-slate-800 bg-[#101521] p-12 text-center space-y-3">
      <GitCompare class="mx-auto h-10 w-10 text-slate-600" />
      <p class="text-sm text-slate-300">尚未生成反事实代码探针，请先在「60 秒极速体检」扫描一个项目。</p>
      <button @click="emit('navigate', 'quickscan')" class="rounded-lg bg-indigo-500 px-4 py-2 text-xs font-semibold text-white cursor-pointer">
        前往 60 秒体检
      </button>
    </div>

    <!-- Split Pane Interview Studio -->
    <div v-else class="grid gap-5 lg:grid-cols-12">
      <!-- Left Pane: AST Git Diff Viewer -->
      <div class="lg:col-span-6 flex flex-col rounded-2xl border border-slate-800 bg-[#0D111A] overflow-hidden shadow-xl self-start sticky top-28">
        <div class="flex items-center justify-between border-b border-slate-800/90 bg-slate-900/70 px-4 py-2.5">
          <div class="flex items-center gap-2 min-w-0">
            <GitCompare class="h-4 w-4 shrink-0 text-rose-400" />
            <span class="truncate font-mono text-xs text-slate-200">
              {{ currentProbe.path }} :: {{ currentProbe.symbol }}
            </span>
          </div>
          <div class="flex rounded-lg border border-slate-700/80 bg-slate-950 p-0.5 text-[11px]">
            <button
              v-for="mode in (['diff', 'before', 'after'] as const)"
              :key="mode"
              @click="viewMode = mode"
              class="rounded-md px-2 py-0.5 font-medium transition cursor-pointer"
              :class="viewMode === mode ? 'bg-indigo-500 text-white' : 'text-slate-400 hover:text-slate-200'"
            >
              {{ mode === 'diff' ? '红绿 Diff' : mode === 'before' ? '原代码' : '变异后' }}
            </button>
          </div>
        </div>

        <div class="px-4 py-2 border-b border-slate-800/60 bg-amber-500/5 flex items-center justify-between text-xs">
          <span class="text-amber-300 font-medium">
            {{ currentProbe.mutation_label }}
            <span v-if="currentProbe.ast_verified" class="ml-1.5 rounded bg-indigo-500/20 px-1.5 py-0.5 text-[10px] font-mono text-indigo-300">AST Verified</span>
          </span>
          <span class="font-mono text-slate-500">L{{ currentProbe.line_start }}-L{{ currentProbe.line_end }}</span>
        </div>

        <div v-if="viewMode === 'diff'" class="overflow-x-auto p-3 font-mono text-xs leading-6">
          <div
            v-for="ln in diffLines"
            :key="ln.num"
            class="flex px-2 rounded"
            :class="{
              'bg-rose-500/15 text-rose-200': ln.kind === 'del',
              'bg-emerald-500/15 text-emerald-200': ln.kind === 'add',
              'text-indigo-300/80 bg-indigo-500/5': ln.kind === 'meta',
              'text-slate-300': ln.kind === 'ctx',
            }"
          >
            <span class="w-7 shrink-0 select-none text-slate-600">{{ ln.num }}</span>
            <span class="whitespace-pre">{{ ln.text }}</span>
          </div>
        </div>
        <pre v-else-if="viewMode === 'before'" class="overflow-x-auto p-4 font-mono text-xs leading-6 text-slate-300"><code>{{ currentProbe.before_code }}</code></pre>
        <pre v-else class="overflow-x-auto p-4 font-mono text-xs leading-6 text-amber-200/90"><code>{{ currentProbe.after_code }}</code></pre>
      </div>

      <!-- Right Pane: Multi-Turn Conversation + Critic-Verifier Cards -->
      <div class="lg:col-span-6 space-y-4">
        <!-- Past Rounds Transcript -->
        <div
          v-for="turn in thread"
          :key="turn.round"
          class="rounded-2xl border border-slate-800 bg-[#101521] p-5 space-y-3.5"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="text-xs font-mono text-slate-400">第 {{ turn.round }} 轮复盘</span>
            <span
              class="inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-0.5 text-xs font-semibold"
              :class="verdictMeta[turn.result.verdict]?.cls || verdictMeta.insufficient.cls"
            >
              <ShieldCheck class="h-3.5 w-3.5" />
              <span>{{ verdictMeta[turn.result.verdict]?.label || turn.result.verdict }}</span>
            </span>
          </div>

          <div class="rounded-xl bg-[#090C12] border border-slate-800/80 p-3 text-xs text-slate-300 space-y-1.5">
            <div class="text-indigo-300 font-medium">问：{{ turn.question }}</div>
            <div class="text-slate-200">答：{{ turn.answer }}</div>
          </div>

          <p class="text-sm leading-relaxed text-slate-200">{{ turn.result.summary }}</p>

          <div
            v-if="turn.result.rejected_false_gaps.length"
            class="rounded-xl border border-cyan-500/30 bg-cyan-500/10 p-3 space-y-1"
          >
            <div class="flex items-center gap-1.5 text-xs font-semibold text-cyan-300">
              <ShieldCheck class="h-4 w-4" />
              <span>对抗 Critic-Verifier 拦截了 {{ turn.result.rejected_false_gaps.length }} 条误报缺口</span>
            </div>
            <div v-for="(item, i) in turn.result.rejected_false_gaps" :key="i" class="text-xs text-cyan-100/90">
              <span class="line-through text-slate-400">{{ item.gap }}</span>
              <span class="ml-1.5 text-cyan-300">→ {{ item.reason }}</span>
            </div>
          </div>

          <div class="grid gap-3 sm:grid-cols-2">
            <div class="rounded-xl border border-emerald-500/20 bg-emerald-500/5 p-3 space-y-1">
              <div class="flex items-center gap-1 text-xs font-semibold text-emerald-300">
                <CheckCircle2 class="h-3.5 w-3.5" /> 亮点
              </div>
              <ul v-if="turn.result.strengths.length" class="space-y-1 text-xs text-slate-300">
                <li v-for="(s, i) in turn.result.strengths" :key="i">• {{ s }}</li>
              </ul>
              <p v-else class="text-xs text-slate-500">—</p>
            </div>
            <div class="rounded-xl border border-amber-500/20 bg-amber-500/5 p-3 space-y-1">
              <div class="flex items-center gap-1 text-xs font-semibold text-amber-300">
                <AlertTriangle class="h-3.5 w-3.5" /> 实质缺口
              </div>
              <ul v-if="turn.result.gaps.length" class="space-y-1 text-xs text-slate-300">
                <li v-for="(g, i) in turn.result.gaps" :key="i">• {{ g }}</li>
              </ul>
              <p v-else class="text-xs text-emerald-300">零实质遗漏！</p>
            </div>
          </div>

          <!-- Next-Turn Dynamic Follow-up Prompt -->
          <div
            v-if="turn.result.followup_question"
            class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-indigo-500/30 bg-indigo-500/10 p-3"
          >
            <div class="text-xs text-indigo-100">
              <span class="font-semibold text-cyan-300">下一轮递进追问：</span>
              {{ turn.result.followup_question }}
            </div>
            <button
              @click="continueFollowup(turn.result.followup_question!)"
              class="inline-flex shrink-0 items-center gap-1 rounded-lg bg-indigo-500 px-3 py-1 text-xs font-semibold text-white hover:bg-indigo-400 cursor-pointer"
            >
              <CornerDownRight class="h-3.5 w-3.5" />
              <span>继续第 {{ turn.round + 1 }} 轮</span>
            </button>
          </div>
        </div>

        <!-- Active Question Composer -->
        <div class="rounded-2xl border border-indigo-500/30 bg-[#101521] p-5 space-y-4">
          <div class="flex items-center justify-between">
            <span class="inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-300">
              <Sparkles class="h-3.5 w-3.5" />
              <span>当前第 {{ thread.length + 1 }} 轮反事实追问</span>
            </span>
            <div class="flex items-center gap-3">
              <button
                @click="toggleVoiceInput"
                class="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs transition cursor-pointer"
                :class="recording ? 'border-rose-500 bg-rose-500/20 text-rose-300' : 'border-slate-700 text-slate-300 hover:border-slate-500'"
              >
                <MicOff v-if="recording" class="h-3.5 w-3.5" />
                <Mic v-else class="h-3.5 w-3.5" />
                <span>{{ recording ? '聆听中...' : '语音口述' }}</span>
              </button>
              <button
                @click="fillSampleAnswer"
                class="text-xs text-cyan-400 hover:text-cyan-300 underline underline-offset-4 cursor-pointer"
              >
                填入示范回答
              </button>
            </div>
          </div>

          <p class="whitespace-pre-line text-sm leading-relaxed text-white font-medium">
            {{ activeQuestion || currentProbe.question }}
          </p>

          <textarea
            v-model="answerText"
            rows="4"
            placeholder="基于左侧 AST Diff 推导故障后果、边界条件与兜底方案（结果自动落库并同步更新 BORA 3.0 与图谱）..."
            class="w-full rounded-xl border border-slate-700/80 bg-[#090C12] px-4 py-3 text-sm text-slate-100 placeholder-slate-500 focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500/50"
          />

          <div class="flex items-center justify-between gap-2">
            <span v-if="evalError" class="text-xs text-rose-400">{{ evalError }}</span>
            <span v-else class="text-xs text-slate-500">提交后触发两阶段独立对抗 Critic-Verifier，结果实时同步 BORA 与图谱</span>
            <div class="flex items-center gap-2">
              <button
                @click="emit('navigate', 'labs')"
                class="inline-flex items-center gap-1 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20 cursor-pointer"
              >
                <FlaskConical class="h-3.5 w-3.5" />
                <span>沙盒实战</span>
              </button>
              <button
                @click="submitEvaluation"
                :disabled="evaluating || !answerText.trim()"
                class="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-indigo-500 to-cyan-500 px-5 py-2 text-sm font-semibold text-white shadow-lg shadow-indigo-500/20 hover:brightness-110 disabled:opacity-50 cursor-pointer"
              >
                <Loader2 v-if="evaluating" class="h-4 w-4 animate-spin" />
                <Send v-else class="h-4 w-4" />
                <span>{{ evaluating ? '两阶段双审中...' : '提交并双审' }}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
