<script setup lang="ts">
import { ref, computed, watch, onMounted } from 'vue'
import {
  GitCommit,
  Scale,
  MessageSquareCode,
  Code2,
  Send,
  Loader2,
  ShieldCheck,
  AlertTriangle,
  CheckCircle2,
} from 'lucide-vue-next'
import {
  api,
  type ReferenceCard,
  type EvidenceSpan,
  type VerificationResult,
  type WorkflowTraceStep,
} from '../api'

const props = defineProps<{
  missionId: string
  userEvidence: EvidenceSpan[]
}>()

const emit = defineEmits<{
  (e: 'state-updated', trace?: WorkflowTraceStep[]): void
}>()

const cards = ref<ReferenceCard[]>([])
const activeId = ref('')
const selectedEvidenceIdx = ref(0)
const userSnippet = ref('')
const selectedPromptIdx = ref(0)
const answerText = ref('')
const evaluating = ref(false)
const evalError = ref('')
const evalResult = ref<VerificationResult | null>(null)

onMounted(async () => {
  const res = await api.listReferenceCards()
  cards.value = res.cards
  if (cards.value.length > 0) activeId.value = cards.value[0].id
  syncSnippetFromEvidence()
})

watch(
  () => props.userEvidence,
  () => syncSnippetFromEvidence(),
  { deep: true },
)

watch(activeId, () => {
  selectedPromptIdx.value = 0
  evalResult.value = null
  evalError.value = ''
})

function syncSnippetFromEvidence() {
  if (props.userEvidence.length > 0) {
    const idx = Math.min(selectedEvidenceIdx.value, props.userEvidence.length - 1)
    selectedEvidenceIdx.value = idx
    const ev = props.userEvidence[idx]
    userSnippet.value = `# 来自你的仓库: ${ev.path}:${ev.line_start}-${ev.line_end} (${ev.symbol})\n${ev.excerpt}`
  } else if (!userSnippet.value) {
    userSnippet.value =
      '# 可先运行「60 秒极速体检」自动带入你的仓库片段，或直接粘贴你的实现代码进行双栏对照：\n' +
      'def dispatch_task(task, tools):\n' +
      '    # 在此粘贴你的路由 / RAG / Worker 实现\n' +
      '    return tools[task["name"]](task["args"])'
  }
}

function selectUserEvidence(idx: number) {
  selectedEvidenceIdx.value = idx
  const ev = props.userEvidence[idx]
  if (ev) {
    userSnippet.value = `# 来自你的仓库: ${ev.path}:${ev.line_start}-${ev.line_end} (${ev.symbol})\n${ev.excerpt}`
  }
}

const activeCard = computed(() => cards.value.find((c) => c.id === activeId.value) || null)

const activeQuestion = computed(() => {
  if (!activeCard.value) return ''
  return activeCard.value.comparison_prompts[selectedPromptIdx.value] || activeCard.value.design_question
})

async function submitComparison() {
  if (!activeCard.value || !answerText.value.trim()) return
  evaluating.value = true
  evalError.value = ''
  try {
    const res = await api.evalReference({
      mission_id: props.missionId || null,
      card_id: activeCard.value.id,
      user_snippet: userSnippet.value,
      question: activeQuestion.value,
      answer: answerText.value,
    })
    evalResult.value = res
    emit('state-updated', res.workflow_trace)
  } catch (err: any) {
    evalError.value = err?.message || '对照评估失败'
  } finally {
    evaluating.value = false
  }
}
</script>

<template>
  <div class="space-y-5">
    <!-- Linear Header + Segmented Reference Selector -->
    <div class="flex flex-wrap items-end justify-between gap-3 pb-3 border-b border-white/[0.07]">
      <div class="space-y-0.5">
        <h1 class="text-[18px] font-semibold tracking-tight text-[#ECECEF]">你的代码 vs openJiuwen 标杆对照</h1>
        <p class="text-xs text-[#8E8E98]">
          左栏加载你项目中的真实取证切片，右栏对照 JiuwenSwarm / Agent Core / CodeSearch 社区补丁 / DeepSeek Harness 源码，提交架构权衡接受双审。
        </p>
      </div>
      <div class="flex flex-wrap gap-1 rounded-md border border-white/[0.08] bg-[#141416] p-0.5">
        <button
          v-for="c in cards"
          :key="c.id"
          @click="activeId = c.id"
          class="rounded px-2.5 py-1 text-[11px] transition cursor-pointer"
          :class="
            activeId === c.id
              ? 'bg-white/[0.09] text-[#ECECEF] font-medium'
              : 'text-[#8E8E98] hover:text-[#ECECEF]'
          "
        >
          {{ c.project.split('/')[1]?.trim() || c.project }}
        </button>
      </div>
    </div>

    <!-- True Side-by-Side Dual-Pane Comparison (md:grid-cols-12 ensures side-by-side at 1280px even with sidebar) -->
    <div v-if="activeCard" class="grid gap-4 md:grid-cols-12">
      <!-- Left Pane: User Retrieved Code -->
      <div class="md:col-span-6 rounded-lg border border-white/[0.08] bg-[#111113] overflow-hidden flex flex-col">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.07] bg-[#161618] px-3.5 py-2 text-xs">
          <span class="inline-flex items-center gap-1.5 font-medium text-[#ECECEF]">
            <Code2 class="h-3.5 w-3.5 text-[#34D399]" />
            你的仓库源码切片
          </span>
          <span class="font-mono text-[10px] text-[#71717A]">
            {{ userEvidence.length > 0 ? `${userEvidence.length} 处取证` : '自由编辑' }}
          </span>
        </div>

        <div v-if="userEvidence.length > 0" class="flex flex-wrap gap-1 border-b border-white/[0.06] bg-[#121214] px-3 py-1.5">
          <button
            v-for="(ev, idx) in userEvidence.slice(0, 6)"
            :key="`${ev.path}-${ev.symbol}-${idx}`"
            @click="selectUserEvidence(idx)"
            class="rounded border px-2 py-0.5 font-mono text-[10px] transition cursor-pointer"
            :class="
              selectedEvidenceIdx === idx
                ? 'border-white/[0.18] bg-white/[0.08] text-[#ECECEF]'
                : 'border-white/[0.06] bg-transparent text-[#71717A] hover:text-[#D4D4D8]'
            "
          >
            {{ ev.symbol }}
          </button>
        </div>

        <textarea
          v-model="userSnippet"
          spellcheck="false"
          rows="13"
          class="code-editor flex-1 w-full bg-[#0B0B0D] p-3.5 font-mono text-xs leading-6 text-[#D4D4D8] focus:outline-none resize-y"
        />
      </div>

      <!-- Right Pane: openJiuwen Reference -->
      <div class="md:col-span-6 rounded-lg border border-white/[0.08] bg-[#111113] overflow-hidden flex flex-col">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.07] bg-[#161618] px-3.5 py-2 text-xs">
          <span class="font-medium text-[#C4B5FD]">{{ activeCard.project }}</span>
          <span class="inline-flex items-center gap-1 font-mono text-[10px] text-[#71717A]">
            <GitCommit class="h-3 w-3" />
            {{ activeCard.commit.slice(0, 10) }} · {{ activeCard.license }}
          </span>
        </div>
        <div class="border-b border-white/[0.06] bg-[#121214] px-3.5 py-1.5 font-mono text-[10px] text-[#71717A]">
          {{ activeCard.path }}
        </div>
        <pre class="flex-1 overflow-x-auto bg-[#0B0B0D] p-3.5 font-mono text-xs leading-6 text-[#C4C4CC]"><code>{{ activeCard.excerpt }}</code></pre>
      </div>
    </div>

    <!-- Tradeoff Matrix + Interactive Critic-Verifier Evaluation -->
    <div v-if="activeCard" class="grid gap-4 lg:grid-cols-12">
      <div class="lg:col-span-5 space-y-4">
        <div class="rounded-lg border border-white/[0.08] bg-[#161618] p-4 space-y-3">
          <h3 class="text-[14px] font-semibold text-[#ECECEF]">{{ activeCard.title }}</h3>
          <p class="text-xs leading-relaxed text-[#A1A1AA]">{{ activeCard.design_question }}</p>

          <div class="space-y-1.5 pt-2 border-t border-white/[0.06]">
            <div class="flex items-center gap-1.5 text-xs font-medium text-[#EAB308]">
              <Scale class="h-3.5 w-3.5" />
              <span>架构权衡与适用边界</span>
            </div>
            <ul class="space-y-1 text-xs leading-relaxed text-[#A1A1AA]">
              <li v-for="(t, i) in activeCard.tradeoffs" :key="i">• {{ t }}</li>
            </ul>
          </div>
        </div>

        <div class="rounded-lg border border-white/[0.08] bg-[#141416] p-4 space-y-2">
          <div class="flex items-center gap-1.5 text-xs font-medium text-[#9D8DF8]">
            <MessageSquareCode class="h-3.5 w-3.5" />
            <span>对照追问（点选切换右侧题目）</span>
          </div>
          <button
            v-for="(q, i) in activeCard.comparison_prompts"
            :key="i"
            @click="selectedPromptIdx = i; evalResult = null"
            class="w-full text-left rounded-md border p-2.5 text-xs leading-relaxed transition cursor-pointer"
            :class="
              selectedPromptIdx === i
                ? 'border-[#7C6AF6]/60 bg-[#7C6AF6]/10 text-[#ECECEF]'
                : 'border-white/[0.06] bg-[#111113] text-[#9A9AA3] hover:border-white/[0.14]'
            "
          >
            {{ i + 1 }}. {{ q }}
          </button>
        </div>
      </div>

      <div class="lg:col-span-7 space-y-4">
        <div class="rounded-lg border border-white/[0.08] bg-[#161618] p-4 space-y-3">
          <div class="font-mono text-[11px] text-[#9D8DF8]">ACTIVE COMPARISON PROMPT</div>
          <p class="rounded-md border border-white/[0.07] bg-[#0B0B0D] p-3 text-xs leading-relaxed text-[#ECECEF]">
            {{ activeQuestion }}
          </p>

          <textarea
            v-model="answerText"
            rows="5"
            placeholder="对比左侧你的代码与右侧 openJiuwen 标杆实现，说明你在状态隔离 / 并发锁 / 契约边界 / 成本上的取舍与改造方案..."
            class="w-full rounded-md border border-white/[0.08] bg-[#0B0B0D] p-3 text-xs leading-relaxed text-[#ECECEF] placeholder-[#52525B] focus:border-[#7C6AF6]/70 focus:outline-none"
          />

          <div class="flex flex-wrap items-center justify-between gap-2">
            <span v-if="evalError" class="text-xs text-[#F43F5E]">{{ evalError }}</span>
            <span v-else class="text-[11px] text-[#63636C]">提交后持久化落库，由 2-Stage Critic-Verifier 核验</span>
            <button
              @click="submitComparison"
              :disabled="evaluating || !answerText.trim()"
              class="inline-flex items-center gap-1.5 rounded-md bg-[#ECECEF] px-3.5 py-1.5 text-xs font-semibold text-[#0E0E10] hover:bg-white disabled:opacity-50 cursor-pointer"
            >
              <Loader2 v-if="evaluating" class="h-3.5 w-3.5 animate-spin" />
              <Send v-else class="h-3.5 w-3.5" />
              <span>{{ evaluating ? '双审评估中...' : '提交架构对照评估' }}</span>
            </button>
          </div>
        </div>

        <div v-if="evalResult" class="rounded-lg border border-white/[0.08] bg-[#161618] p-4 space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2 text-xs font-medium text-[#ECECEF]">
              <ShieldCheck class="h-4 w-4 text-[#34D399]" />
              <span>架构对照双审结论</span>
            </div>
            <span
              class="rounded border border-white/[0.09] bg-[#1C1C20] px-2 py-0.5 font-mono text-[11px]"
              :class="
                evalResult.verdict === 'supported' || evalResult.verdict === 'pass'
                  ? 'text-[#6EE7B7]'
                  : evalResult.verdict === 'premise_corrected' || evalResult.verdict === 'premise_flawed'
                    ? 'text-[#C4B5FD]'
                    : evalResult.verdict === 'contradicted'
                      ? 'text-[#FDA4AF]'
                      : 'text-[#FDE047]'
              "
            >
              {{ evalResult.verdict }}
            </span>
          </div>

          <p class="text-xs leading-relaxed text-[#D4D4D8]">{{ evalResult.summary }}</p>

          <div class="grid gap-3 md:grid-cols-2">
            <div v-if="evalResult.strengths.length" class="rounded-md border border-white/[0.07] bg-[#121214] p-3 space-y-1">
              <div class="flex items-center gap-1 text-[11px] font-medium text-[#34D399]">
                <CheckCircle2 class="h-3 w-3" /> 已对齐的权衡
              </div>
              <ul class="space-y-1 text-xs text-[#A1A1AA]">
                <li v-for="(s, i) in evalResult.strengths" :key="i">• {{ s }}</li>
              </ul>
            </div>
            <div v-if="evalResult.gaps.length" class="rounded-md border border-white/[0.07] bg-[#121214] p-3 space-y-1">
              <div class="flex items-center gap-1 text-[11px] font-medium text-[#EAB308]">
                <AlertTriangle class="h-3 w-3" /> 可继续深挖
              </div>
              <ul class="space-y-1 text-xs text-[#A1A1AA]">
                <li v-for="(g, i) in evalResult.gaps" :key="i">• {{ g }}</li>
              </ul>
            </div>
          </div>

          <div v-if="evalResult.rejected_false_gaps.length" class="rounded-md border border-[#7C6AF6]/35 bg-[#7C6AF6]/[0.07] p-3 space-y-1">
            <div class="text-[11px] font-medium text-[#C4B5FD]">Critic 拦截伪缺口 ({{ evalResult.rejected_false_gaps.length }})</div>
            <div v-for="(r, i) in evalResult.rejected_false_gaps" :key="i" class="text-[11px] text-[#D4D4D8]">
              • <span class="line-through text-[#71717A]">{{ r.gap }}</span> → {{ r.reason }}
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
