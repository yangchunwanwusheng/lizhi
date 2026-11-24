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
  XCircle,
  FlaskConical,
  Scale,
} from 'lucide-vue-next'
import { api, type CounterfactualProbe, type VerificationResult } from '../api'

const props = defineProps<{
  probes: CounterfactualProbe[]
  initialIndex: number
}>()

const emit = defineEmits<{
  (e: 'navigate', tab: string): void
}>()

const activeIdx = ref(props.initialIndex || 0)
const viewMode = ref<'diff' | 'before' | 'after'>('diff')
const answerText = ref('')
const evaluating = ref(false)
const verification = ref<VerificationResult | null>(null)
const evalError = ref('')

// 额外内置 11-23 经典“错误事务前提”活体展示案例，让评委直观看到 Critic-Verifier 如何根治单模型误判！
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
    '【真实误判反例复现】在 PostgreSQL Read Committed 隔离级别下，请解释并发冲突请求如何在原事务提交前直接复用已生成的订单结果？（提示：你可以直接指出题干前提不成立，测试 Critic-Verifier 是否像普通模型一样把你误判为缺漏！）',
  deterministic_oracle:
    'Read Committed 隔离级别下不可能在原事务提交前读取未提交行；唯一键冲突方需等待原事务提交后再回读结果（或回滚后自行插入）。',
  expected_reasoning_points: [
    '指出 Read Committed 下无法读取未提交事务',
    '说明唯一键冲突等待原事务提交后再回读结果',
  ],
  skill_domain: 'permissions-recovery',
}

watch(
  () => props.initialIndex,
  (idx) => {
    activeIdx.value = idx
    premiseCaseActive.value = false
    verification.value = null
  },
)

const currentProbe = computed<CounterfactualProbe | null>(() => {
  if (premiseCaseActive.value) return premiseProbe
  return props.probes[activeIdx.value] || null
})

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
  try {
    verification.value = await api.evalCounterfactual({
      question: currentProbe.value.question,
      answer: answerText.value,
      unified_diff: currentProbe.value.unified_diff,
      deterministic_oracle: currentProbe.value.deterministic_oracle,
      expected_reasoning_points: currentProbe.value.expected_reasoning_points,
      evidence_id: currentProbe.value.probe_id,
    })
  } catch (err: any) {
    evalError.value = err?.message || '评估失败'
  } finally {
    evaluating.value = false
  }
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
          @click="activeIdx = idx; premiseCaseActive = false; verification = null; answerText = ''"
          class="rounded-lg border px-3 py-1.5 text-xs font-medium transition cursor-pointer"
          :class="
            !premiseCaseActive && activeIdx === idx
              ? 'border-indigo-400/60 bg-indigo-500/20 text-indigo-200'
              : 'border-slate-700/80 bg-slate-900/70 text-slate-400 hover:text-slate-200'
          "
        >
          探针 {{ idx + 1 }} · {{ p.mutation_label }}
        </button>
        <button
          @click="premiseCaseActive = true; verification = null; answerText = ''"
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
      <span class="text-xs font-mono text-slate-500">openJiuwen Workflow · Critic-Verifier Dual Review</span>
    </div>

    <div v-if="!currentProbe" class="rounded-2xl border border-dashed border-slate-800 bg-[#101521] p-12 text-center space-y-3">
      <GitCompare class="mx-auto h-10 w-10 text-slate-600" />
      <p class="text-sm text-slate-300">尚未生成反事实代码探针，请先在「60 秒极速体检」扫描一个项目。</p>
      <button
        @click="emit('navigate', 'quickscan')"
        class="rounded-lg bg-indigo-500 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-400 cursor-pointer"
      >
        前往 60 秒体检
      </button>
    </div>

    <!-- Split Pane Interview Studio -->
    <div v-else class="grid gap-5 lg:grid-cols-12">
      <!-- Left Pane: Git Diff & Code Viewer -->
      <div class="lg:col-span-6 flex flex-col rounded-2xl border border-slate-800 bg-[#0D111A] overflow-hidden shadow-xl">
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
          <span class="text-amber-300 font-medium">变异类型：{{ currentProbe.mutation_label }}</span>
          <span class="font-mono text-slate-500">L{{ currentProbe.line_start }}-L{{ currentProbe.line_end }}</span>
        </div>

        <!-- Diff Rendering -->
        <div v-if="viewMode === 'diff'" class="flex-1 overflow-x-auto p-3 font-mono text-xs leading-6">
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
        <pre v-else-if="viewMode === 'before'" class="flex-1 overflow-x-auto p-4 font-mono text-xs leading-6 text-slate-300"><code>{{ currentProbe.before_code }}</code></pre>
        <pre v-else class="flex-1 overflow-x-auto p-4 font-mono text-xs leading-6 text-amber-200/90"><code>{{ currentProbe.after_code }}</code></pre>
      </div>

      <!-- Right Pane: Counterfactual Question + Answer + Critic-Verifier -->
      <div class="lg:col-span-6 space-y-4">
        <div class="rounded-2xl border border-slate-800 bg-[#101521] p-5 space-y-4">
          <div class="flex items-center justify-between">
            <span class="inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-300">
              <Sparkles class="h-3.5 w-3.5" />
              <span>穿透式反事实追问</span>
            </span>
            <button
              @click="fillSampleAnswer"
              class="text-xs text-cyan-400 hover:text-cyan-300 underline underline-offset-4 cursor-pointer"
            >
              一键填入高分/纠错示范回答
            </button>
          </div>

          <p class="whitespace-pre-line text-sm leading-relaxed text-white font-medium">
            {{ currentProbe.question }}
          </p>

          <textarea
            v-model="answerText"
            rows="5"
            placeholder="请基于左侧红绿 Diff 推导具体的故障后果、边界条件与工程兜底方案（若认为题干前提不成立可直接反驳）..."
            class="w-full rounded-xl border border-slate-700/80 bg-[#090C12] px-4 py-3 text-sm text-slate-100 placeholder-slate-500 focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500/50"
          />

          <div class="flex items-center justify-between">
            <span v-if="evalError" class="text-xs text-rose-400">{{ evalError }}</span>
            <span v-else class="text-xs text-slate-500">回答将经由「原话引号对齐 + 前提合法性」双审核验</span>
            <button
              @click="submitEvaluation"
              :disabled="evaluating || !answerText.trim()"
              class="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-indigo-500 to-cyan-500 px-5 py-2 text-sm font-semibold text-white shadow-lg shadow-indigo-500/20 hover:brightness-110 disabled:opacity-50 cursor-pointer"
            >
              <Loader2 v-if="evaluating" class="h-4 w-4 animate-spin" />
              <Send v-else class="h-4 w-4" />
              <span>{{ evaluating ? 'Critic-Verifier 双审中...' : '提交并执行双审' }}</span>
            </button>
          </div>
        </div>

        <!-- Critic-Verifier Dual-Review Result Card -->
        <div v-if="verification" class="rounded-2xl border border-slate-800 bg-[#101521] p-5 space-y-4">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span
              class="inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-semibold"
              :class="verdictMeta[verification.verdict]?.cls || verdictMeta.insufficient.cls"
            >
              <ShieldCheck class="h-3.5 w-3.5" />
              <span>{{ verdictMeta[verification.verdict]?.label || verification.verdict }}</span>
            </span>
            <span class="text-xs font-mono text-slate-500">
              前提核查: {{ verification.premise_status }}
            </span>
          </div>

          <p class="text-sm leading-relaxed text-slate-200">{{ verification.summary }}</p>

          <!-- Rejected False Gaps Highlight (Hero Proof of Anti-Hallucination!) -->
          <div
            v-if="verification.rejected_false_gaps.length"
            class="rounded-xl border border-cyan-500/30 bg-cyan-500/10 p-3.5 space-y-1.5"
          >
            <div class="flex items-center gap-1.5 text-xs font-semibold text-cyan-300">
              <ShieldCheck class="h-4 w-4" />
              <span>Critic-Verifier 已拦截 {{ verification.rejected_false_gaps.length }} 条单模型误报缺口</span>
            </div>
            <div v-for="(item, i) in verification.rejected_false_gaps" :key="i" class="text-xs text-cyan-100/90">
              <span class="line-through text-slate-400">{{ item.gap }}</span>
              <span class="ml-2 text-cyan-300">→ {{ item.reason }}</span>
            </div>
          </div>

          <div class="grid gap-3 sm:grid-cols-2">
            <div class="rounded-xl border border-emerald-500/20 bg-emerald-500/5 p-3.5 space-y-1.5">
              <div class="flex items-center gap-1.5 text-xs font-semibold text-emerald-300">
                <CheckCircle2 class="h-3.5 w-3.5" />
                <span>已确认亮点</span>
              </div>
              <ul v-if="verification.strengths.length" class="space-y-1 text-xs text-slate-300">
                <li v-for="(s, i) in verification.strengths" :key="i">• {{ s }}</li>
              </ul>
              <p v-else class="text-xs text-slate-500">暂未捕获完整因果要点</p>
            </div>
            <div class="rounded-xl border border-amber-500/20 bg-amber-500/5 p-3.5 space-y-1.5">
              <div class="flex items-center gap-1.5 text-xs font-semibold text-amber-300">
                <AlertTriangle class="h-3.5 w-3.5" />
                <span>复核确认的实质缺口</span>
              </div>
              <ul v-if="verification.gaps.length" class="space-y-1 text-xs text-slate-300">
                <li v-for="(g, i) in verification.gaps" :key="i">• {{ g }}</li>
              </ul>
              <p v-else class="text-xs text-emerald-300/90">零实质遗漏，无需强行补题！</p>
            </div>
          </div>

          <div v-if="verification.next_step" class="flex items-center justify-between rounded-xl border border-slate-800 bg-slate-900/60 px-3.5 py-2.5">
            <span class="text-xs text-slate-300">{{ verification.next_step }}</span>
            <button
              @click="emit('navigate', 'labs')"
              class="inline-flex shrink-0 items-center gap-1 rounded-lg bg-emerald-500/20 border border-emerald-500/40 px-2.5 py-1 text-xs font-medium text-emerald-200 hover:bg-emerald-500/30 cursor-pointer"
            >
              <FlaskConical class="h-3.5 w-3.5" />
              <span>去沙盒动手修</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
