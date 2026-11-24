<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import {
  GitCompare,
  ShieldCheck,
  AlertTriangle,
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
  mutation_label: '错误前提反例 · PG Read Committed',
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

const verdictMeta: Record<string, { label: string; dot: string; text: string }> = {
  premise_corrected: { label: '前提纠错通过 (Premise Corrected)', dot: 'bg-[#9D8DF8]', text: 'text-[#C4B5FD]' },
  supported: { label: '因果推演充分 (Supported)', dot: 'bg-[#34D399]', text: 'text-[#6EE7B7]' },
  partial: { label: '部分覆盖 (Partial)', dot: 'bg-[#EAB308]', text: 'text-[#FDE047]' },
  contradicted: { label: '与代码因果矛盾', dot: 'bg-[#F43F5E]', text: 'text-[#FDA4AF]' },
  insufficient: { label: '尚缺关键推演依据', dot: 'bg-[#71717A]', text: 'text-[#A1A1AA]' },
}
</script>

<template>
  <div class="space-y-5">
    <!-- Top Probe Selector Strip -->
    <div class="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-white/[0.07]">
      <div class="flex flex-wrap items-center gap-1.5">
        <button
          v-for="(p, idx) in props.probes"
          :key="p.probe_id"
          @click="activeIdx = idx; premiseCaseActive = false; resetThread()"
          class="inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs transition cursor-pointer"
          :class="
            !premiseCaseActive && activeIdx === idx
              ? 'border-white/[0.18] bg-white/[0.08] text-[#ECECEF] font-medium'
              : 'border-white/[0.07] bg-[#141416] text-[#8E8E98] hover:text-[#ECECEF]'
          "
        >
          <CheckCircle2 v-if="props.passedProbes.includes(p.probe_id)" class="h-3.5 w-3.5 text-[#34D399]" />
          <span>探针 {{ idx + 1 }} · {{ p.mutation_label }}</span>
        </button>
        <button
          @click="premiseCaseActive = true; resetThread()"
          class="inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs transition cursor-pointer"
          :class="
            premiseCaseActive
              ? 'border-[#7C6AF6]/60 bg-[#7C6AF6]/15 text-[#ECECEF] font-medium'
              : 'border-white/[0.07] bg-[#141416] text-[#A1A1AA] hover:border-white/[0.15] hover:text-[#ECECEF]'
          "
        >
          <Scale class="h-3.5 w-3.5 text-[#9D8DF8]" />
          <span>实测 Critic-Verifier 错误前提反例</span>
        </button>
      </div>
      <span class="font-mono text-[11px] text-[#63636C]">2-Stage Adversarial Critic</span>
    </div>

    <div v-if="!currentProbe" class="rounded-lg border border-dashed border-white/[0.1] bg-[#141416] p-12 text-center space-y-3">
      <GitCompare class="mx-auto h-7 w-7 text-[#52525B]" />
      <p class="text-[13px] text-[#9A9AA3]">尚未生成反事实代码探针，请先在「60 秒极速体检」扫描项目。</p>
      <button @click="emit('navigate', 'quickscan')" class="rounded-md bg-[#ECECEF] px-3.5 py-1.5 text-xs font-medium text-[#0E0E10] hover:bg-white cursor-pointer">
        前往极速体检
      </button>
    </div>

    <!-- Split Pane Code Diff + Multi-Turn Review -->
    <div v-else class="grid gap-5 lg:grid-cols-12 items-start">
      <!-- Left Pane: Linear-style Monochrome Diff Viewer -->
      <div class="lg:col-span-6 rounded-lg border border-white/[0.08] bg-[#111113] overflow-hidden lg:sticky lg:top-16">
        <div class="flex items-center justify-between border-b border-white/[0.07] bg-[#161618] px-3.5 py-2">
          <div class="flex items-center gap-2 min-w-0">
            <GitCompare class="h-3.5 w-3.5 shrink-0 text-[#9D8DF8]" />
            <span class="truncate font-mono text-xs text-[#D4D4D8]">
              {{ currentProbe.path }} <span class="text-[#52525B]">::</span> {{ currentProbe.symbol }}
            </span>
          </div>
          <div class="flex rounded border border-white/[0.08] bg-[#0E0E10] p-0.5 text-[11px]">
            <button
              v-for="mode in (['diff', 'before', 'after'] as const)"
              :key="mode"
              @click="viewMode = mode"
              class="rounded px-2 py-0.5 transition cursor-pointer"
              :class="viewMode === mode ? 'bg-white/[0.1] text-[#ECECEF] font-medium' : 'text-[#71717A] hover:text-[#D4D4D8]'"
            >
              {{ mode === 'diff' ? 'Diff' : mode === 'before' ? '原代码' : '变异后' }}
            </button>
          </div>
        </div>

        <div class="px-3.5 py-1.5 border-b border-white/[0.06] bg-[#141416] flex items-center justify-between text-[11px]">
          <span class="text-[#A1A1AA] flex items-center gap-2">
            <span>{{ currentProbe.mutation_label }}</span>
            <span v-if="currentProbe.ast_verified" class="rounded border border-white/[0.08] bg-white/[0.03] px-1.5 py-0.2 font-mono text-[10px] text-[#9D8DF8]">
              AST Verified
            </span>
          </span>
          <span class="font-mono text-[#63636C]">L{{ currentProbe.line_start }}-{{ currentProbe.line_end }}</span>
        </div>

        <div v-if="viewMode === 'diff'" class="overflow-x-auto p-3 font-mono text-xs leading-6 bg-[#0B0B0D]">
          <div
            v-for="ln in diffLines"
            :key="ln.num"
            class="flex px-2 rounded-xs"
            :class="{
              'bg-[#F43F5E]/10 text-[#FECDD3]': ln.kind === 'del',
              'bg-[#34D399]/10 text-[#A7F3D0]': ln.kind === 'add',
              'text-[#9D8DF8]/90': ln.kind === 'meta',
              'text-[#A1A1AA]': ln.kind === 'ctx',
            }"
          >
            <span class="w-7 shrink-0 select-none text-[#52525B] tabular-nums">{{ ln.num }}</span>
            <span class="whitespace-pre">{{ ln.text }}</span>
          </div>
        </div>
        <pre v-else-if="viewMode === 'before'" class="overflow-x-auto p-4 font-mono text-xs leading-6 text-[#C4C4CC] bg-[#0B0B0D]"><code>{{ currentProbe.before_code }}</code></pre>
        <pre v-else class="overflow-x-auto p-4 font-mono text-xs leading-6 text-[#E4E4E7] bg-[#0B0B0D]"><code>{{ currentProbe.after_code }}</code></pre>
      </div>

      <!-- Right Pane: Multi-Turn Conversation + Critic-Verifier Review -->
      <div class="lg:col-span-6 space-y-4">
        <div
          v-for="turn in thread"
          :key="turn.round"
          class="rounded-lg border border-white/[0.08] bg-[#161618] p-4 space-y-3.5"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="font-mono text-[11px] text-[#71717A]">ROUND {{ turn.round }} · VERDICT</span>
            <span
              class="inline-flex items-center gap-1.5 rounded border border-white/[0.09] bg-[#1C1C20] px-2 py-0.5 text-xs font-medium"
              :class="verdictMeta[turn.result.verdict]?.text || 'text-[#A1A1AA]'"
            >
              <span class="h-1.5 w-1.5 rounded-full" :class="verdictMeta[turn.result.verdict]?.dot || 'bg-[#71717A]'"></span>
              <span>{{ verdictMeta[turn.result.verdict]?.label || turn.result.verdict }}</span>
            </span>
          </div>

          <div class="rounded-md bg-[#0B0B0D] border border-white/[0.06] p-3 text-xs space-y-1.5">
            <div class="text-[#8E8E98]">问：{{ turn.question }}</div>
            <div class="text-[#D4D4D8]">答：{{ turn.answer }}</div>
          </div>

          <p class="text-[13px] leading-relaxed text-[#ECECEF]">{{ turn.result.summary }}</p>

          <div
            v-if="turn.result.rejected_false_gaps.length"
            class="rounded-md border border-[#7C6AF6]/35 bg-[#7C6AF6]/[0.07] p-3 space-y-1"
          >
            <div class="flex items-center gap-1.5 text-xs font-medium text-[#C4B5FD]">
              <ShieldCheck class="h-3.5 w-3.5 text-[#9D8DF8]" />
              <span>Critic-Verifier 拦截了 {{ turn.result.rejected_false_gaps.length }} 条伪缺口</span>
            </div>
            <div v-for="(item, i) in turn.result.rejected_false_gaps" :key="i" class="text-xs text-[#D4D4D8]">
              <span class="line-through text-[#71717A]">{{ item.gap }}</span>
              <span class="ml-1.5 text-[#C4B5FD]">→ {{ item.reason }}</span>
            </div>
          </div>

          <div class="grid gap-3 sm:grid-cols-2">
            <div class="rounded-md border border-white/[0.07] bg-[#121214] p-3 space-y-1.5">
              <div class="flex items-center gap-1.5 text-xs font-medium text-[#34D399]">
                <CheckCircle2 class="h-3.5 w-3.5" /> 亮点
              </div>
              <ul v-if="turn.result.strengths.length" class="space-y-1 text-xs text-[#A1A1AA] leading-relaxed">
                <li v-for="(s, i) in turn.result.strengths" :key="i">• {{ s }}</li>
              </ul>
              <p v-else class="text-xs text-[#52525B]">—</p>
            </div>
            <div class="rounded-md border border-white/[0.07] bg-[#121214] p-3 space-y-1.5">
              <div class="flex items-center gap-1.5 text-xs font-medium text-[#EAB308]">
                <AlertTriangle class="h-3.5 w-3.5" /> 实质缺口
              </div>
              <ul v-if="turn.result.gaps.length" class="space-y-1 text-xs text-[#A1A1AA] leading-relaxed">
                <li v-for="(g, i) in turn.result.gaps" :key="i">• {{ g }}</li>
              </ul>
              <p v-else class="text-xs text-[#34D399]">零实质遗漏！</p>
            </div>
          </div>

          <div
            v-if="turn.result.followup_question"
            class="flex flex-wrap items-center justify-between gap-2.5 rounded-md border border-white/[0.08] bg-[#121214] p-3"
          >
            <div class="text-xs text-[#D4D4D8] leading-relaxed flex-1">
              <span class="font-medium text-[#9D8DF8]">下一轮递进追问：</span>
              {{ turn.result.followup_question }}
            </div>
            <button
              @click="continueFollowup(turn.result.followup_question!)"
              class="inline-flex shrink-0 items-center gap-1 rounded-md border border-white/[0.12] bg-[#1C1C20] px-2.5 py-1 text-xs font-medium text-[#ECECEF] hover:bg-white/[0.09] cursor-pointer"
            >
              <CornerDownRight class="h-3.5 w-3.5 text-[#9D8DF8]" />
              <span>继续第 {{ turn.round + 1 }} 轮</span>
            </button>
          </div>
        </div>

        <!-- Active Composer -->
        <div class="rounded-lg border border-white/[0.09] bg-[#161618] p-4 space-y-3.5">
          <div class="flex items-center justify-between gap-2">
            <span class="font-mono text-[11px] font-medium text-[#9D8DF8]">
              当前第 {{ thread.length + 1 }} 轮反事实追问
            </span>
            <div class="flex items-center gap-2">
              <button
                @click="toggleVoiceInput"
                class="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] transition cursor-pointer"
                :class="recording ? 'border-[#F43F5E]/60 bg-[#F43F5E]/15 text-[#FDA4AF]' : 'border-white/[0.08] bg-[#1C1C20] text-[#9A9AA3] hover:text-[#ECECEF]'"
              >
                <MicOff v-if="recording" class="h-3 w-3" />
                <Mic v-else class="h-3 w-3" />
                <span>{{ recording ? '聆听中...' : '语音口述' }}</span>
              </button>
              <button
                @click="fillSampleAnswer"
                class="rounded-md border border-white/[0.08] bg-[#1C1C20] px-2 py-1 text-[11px] text-[#A1A1AA] hover:text-[#ECECEF] cursor-pointer"
              >
                填入示范回答
              </button>
            </div>
          </div>

          <p class="whitespace-pre-line text-[13.5px] leading-relaxed text-[#ECECEF] font-medium">
            {{ activeQuestion || currentProbe.question }}
          </p>

          <textarea
            v-model="answerText"
            rows="4"
            placeholder="基于左侧 AST Diff 推导故障后果、边界条件与兜底方案（提交后自动落库并同步更新 BORA 3.0 与图谱）..."
            class="w-full rounded-md border border-white/[0.08] bg-[#0B0B0D] px-3.5 py-2.5 text-[13px] text-[#ECECEF] placeholder-[#52525B] focus:border-[#7C6AF6]/70 focus:outline-none"
          />

          <div class="flex flex-wrap items-center justify-between gap-2">
            <span v-if="evalError" class="text-xs text-[#F43F5E]">{{ evalError }}</span>
            <span v-else class="text-[11px] text-[#63636C]">两阶段独立对抗 Critic-Verifier 核验 · 同步写入证据账本</span>
            <div class="flex items-center gap-2">
              <button
                @click="emit('navigate', 'labs')"
                class="inline-flex items-center gap-1 rounded-md border border-white/[0.09] bg-[#1C1C20] px-3 py-1.5 text-xs text-[#D4D4D8] hover:border-white/[0.18] cursor-pointer"
              >
                <FlaskConical class="h-3.5 w-3.5 text-[#34D399]" />
                <span>沙盒实战</span>
              </button>
              <button
                @click="submitEvaluation"
                :disabled="evaluating || !answerText.trim()"
                class="inline-flex items-center gap-1.5 rounded-md bg-[#ECECEF] px-4 py-1.5 text-xs font-semibold text-[#0E0E10] hover:bg-white disabled:opacity-50 transition cursor-pointer"
              >
                <Loader2 v-if="evaluating" class="h-3.5 w-3.5 animate-spin" />
                <Send v-else class="h-3.5 w-3.5" />
                <span>{{ evaluating ? '两阶段双审中...' : '提交并双审' }}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
