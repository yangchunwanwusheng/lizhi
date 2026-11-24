<script setup lang="ts">
import { ref, computed } from 'vue'
import { Network, Code2, ArrowRight, ZoomIn, ZoomOut, RotateCcw } from 'lucide-vue-next'
import type { GraphNode, GraphEdge } from '../api'

const props = defineProps<{
  nodes: GraphNode[]
  edges: GraphEdge[]
}>()

const emit = defineEmits<{
  (e: 'open-probe-by-id', probeId: string): void
  (e: 'navigate', tab: string): void
}>()

const zoom = ref(1)
const selectedNode = ref<GraphNode | null>(null)

// 按类型分层布局：Claim(左) -> Symbol(中左) -> File(中右) -> Counterfactual Probe(右)
const layoutNodes = computed(() => {
  const columns: Record<string, GraphNode[]> = { claim: [], symbol: [], file: [], probe: [] }
  for (const n of props.nodes) {
    ;(columns[n.type] || columns.symbol).push(n)
  }
  const colX: Record<string, number> = { claim: 110, symbol: 360, file: 610, probe: 840 }
  const positioned: (GraphNode & { x: number; y: number })[] = []
  for (const [col, list] of Object.entries(columns)) {
    const gap = Math.max(92, Math.min(130, 440 / Math.max(1, list.length)))
    const startY = 75
    list.forEach((node, i) => {
      positioned.push({ ...node, x: colX[col] ?? 360, y: startY + i * gap })
    })
  }
  return positioned
})

const nodeMap = computed(() => {
  const map: Record<string, GraphNode & { x: number; y: number }> = {}
  for (const n of layoutNodes.value) map[n.id] = n
  return map
})

const layoutEdges = computed(() => {
  return props.edges
    .map((e) => {
      const s = nodeMap.value[e.source]
      const t = nodeMap.value[e.target]
      if (!s || !t) return null
      const midX = (s.x + t.x) / 2
      return {
        ...e,
        d: `M ${s.x + 84} ${s.y} C ${midX} ${s.y}, ${midX} ${t.y}, ${t.x - 84} ${t.y}`,
        lx: midX,
        ly: (s.y + t.y) / 2 - 6,
      }
    })
    .filter(Boolean) as Array<GraphEdge & { d: string; lx: number; ly: number }>
})

function nodeColor(n: GraphNode): { stroke: string; fill: string; badge: string } {
  if (n.status === 'resolved') return { stroke: '#10B981', fill: '#08291E', badge: '✓ 已攻克验证' }
  if (n.type === 'probe') return { stroke: '#A855F7', fill: '#1B1329', badge: '反事实探针' }
  if (n.type === 'file') return { stroke: '#38BDF8', fill: '#0E1C2A', badge: '源码文件' }
  if (n.status === 'ghost_claim') return { stroke: '#F43F5E', fill: '#261019', badge: '幽灵主张' }
  if (n.status === 'paper_armor') return { stroke: '#F59E0B', fill: '#261C0E', badge: '纸面防御' }
  if (n.type === 'claim') return { stroke: '#6366F1', fill: '#131830', badge: '简历主张' }
  return { stroke: '#10B981', fill: '#0D211B', badge: 'AST 符号' }
}

function edgeColor(rel: string): string {
  if (rel === 'resolved') return '#10B981'
  if (rel === 'paper_armor') return '#F59E0B'
  if (rel === 'mutates') return '#A855F7'
  if (rel === 'defined_in') return '#38BDF8'
  return '#10B981'
}
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-[#101521] px-4 py-3">
      <div class="flex items-center gap-2 text-sm font-semibold text-white">
        <Network class="h-4 w-4 text-cyan-400" />
        <span>Claim – Code – Evidence – Counterfactual 交互式证据链图谱</span>
      </div>
      <div class="flex items-center gap-2 text-xs">
        <span class="inline-flex items-center gap-1 text-emerald-300"><span class="h-2 w-2 rounded-full bg-emerald-400"></span>代码锚定</span>
        <span class="inline-flex items-center gap-1 text-amber-300"><span class="h-2 w-2 rounded-full bg-amber-400"></span>纸面防御</span>
        <span class="inline-flex items-center gap-1 text-rose-300"><span class="h-2 w-2 rounded-full bg-rose-400"></span>幽灵主张</span>
        <span class="inline-flex items-center gap-1 text-purple-300"><span class="h-2 w-2 rounded-full bg-purple-400"></span>反事实变异</span>
        <div class="ml-3 flex items-center gap-1 border-l border-slate-700 pl-3">
          <button @click="zoom = Math.min(1.5, zoom + 0.15)" class="rounded p-1 hover:bg-slate-800 text-slate-300 cursor-pointer"><ZoomIn class="h-3.5 w-3.5" /></button>
          <button @click="zoom = Math.max(0.65, zoom - 0.15)" class="rounded p-1 hover:bg-slate-800 text-slate-300 cursor-pointer"><ZoomOut class="h-3.5 w-3.5" /></button>
          <button @click="zoom = 1" class="rounded p-1 hover:bg-slate-800 text-slate-300 cursor-pointer"><RotateCcw class="h-3.5 w-3.5" /></button>
        </div>
      </div>
    </div>

    <div v-if="!props.nodes.length" class="rounded-2xl border border-dashed border-slate-800 bg-[#101521] p-12 text-center space-y-3">
      <Network class="mx-auto h-10 w-10 text-slate-600" />
      <p class="text-sm text-slate-300">完成一次「60 秒极速体检」后，这里会自动呈现全链路证据图谱。</p>
      <button @click="emit('navigate', 'quickscan')" class="rounded-lg bg-indigo-500 px-4 py-2 text-xs font-semibold text-white cursor-pointer">
        前往生成证据图谱
      </button>
    </div>

    <div v-else class="grid gap-4 lg:grid-cols-12">
      <!-- Interactive SVG Graph Canvas -->
      <div class="lg:col-span-8 rounded-2xl border border-slate-800 bg-[#090C12] overflow-auto p-2" style="min-height: 490px">
        <svg
          :style="{ width: zoom === 1 ? '100%' : `${980 * zoom}px`, height: zoom === 1 ? 'auto' : `${500 * zoom}px` }"
          viewBox="0 0 980 500"
          class="mx-auto block select-none"
        >
          <defs>
            <pattern id="grid" width="28" height="28" patternUnits="userSpaceOnUse">
              <path d="M 28 0 L 0 0 0 28" fill="none" stroke="rgba(148,163,184,0.06)" stroke-width="1" />
            </pattern>
          </defs>
          <rect width="980" height="500" fill="url(#grid)" rx="12" />

          <!-- Column Headers -->
          <text x="110" y="28" text-anchor="middle" fill="#64748B" font-size="11" font-weight="600">1. 简历主张</text>
          <text x="360" y="28" text-anchor="middle" fill="#64748B" font-size="11" font-weight="600">2. AST 核心符号</text>
          <text x="610" y="28" text-anchor="middle" fill="#64748B" font-size="11" font-weight="600">3. 源码文件</text>
          <text x="840" y="28" text-anchor="middle" fill="#64748B" font-size="11" font-weight="600">4. 反事实追问</text>

          <!-- Edges -->
          <g v-for="(edge, idx) in layoutEdges" :key="idx">
            <path
              :d="edge.d"
              fill="none"
              :stroke="edgeColor(edge.relation)"
              stroke-width="1.8"
              stroke-opacity="0.65"
            />
            <text
              :x="edge.lx"
              :y="edge.ly"
              text-anchor="middle"
              :fill="edgeColor(edge.relation)"
              font-size="10"
              opacity="0.9"
            >
              {{ edge.label }}
            </text>
          </g>

          <!-- Nodes -->
          <g
            v-for="node in layoutNodes"
            :key="node.id"
            class="cursor-pointer transition"
            @click="selectedNode = node"
          >
            <rect
              :x="node.x - 84"
              :y="node.y - 26"
              width="168"
              height="52"
              rx="10"
              :fill="nodeColor(node).fill"
              :stroke="selectedNode?.id === node.id ? '#FFFFFF' : nodeColor(node).stroke"
              :stroke-width="selectedNode?.id === node.id ? 2.4 : 1.4"
            />
            <text :x="node.x - 74" :y="node.y - 8" :fill="nodeColor(node).stroke" font-size="10" font-weight="600">
              {{ nodeColor(node).badge }}
            </text>
            <text :x="node.x - 74" :y="node.y + 12" fill="#E2E8F0" font-size="11">
              {{ node.label.length > 20 ? node.label.slice(0, 19) + '…' : node.label }}
            </text>
          </g>
        </svg>
      </div>

      <!-- Right Evidence Inspector Drawer -->
      <div class="lg:col-span-4 rounded-2xl border border-slate-800 bg-[#101521] p-5 flex flex-col justify-between">
        <div v-if="!selectedNode" class="my-auto text-center space-y-2 py-10">
          <Code2 class="mx-auto h-8 w-8 text-slate-600" />
          <p class="text-sm text-slate-300">点击左侧任意图谱节点</p>
          <p class="text-xs text-slate-500">查看完整 AST 源码片段、调用邻域、圈复杂度或直接启动反事实追问</p>
        </div>

        <div v-else class="space-y-4">
          <div class="space-y-1">
            <span class="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] font-mono text-cyan-300">
              {{ selectedNode.type.toUpperCase() }} · {{ selectedNode.status }}
            </span>
            <h3 class="text-sm font-semibold text-white pt-1">{{ selectedNode.label }}</h3>
          </div>

          <p v-if="selectedNode.meta.full_text" class="text-xs leading-relaxed text-slate-300">
            {{ selectedNode.meta.full_text }}
          </p>
          <p v-if="selectedNode.meta.headline" class="text-xs text-amber-300">
            {{ selectedNode.meta.headline }}
          </p>
          <p v-if="selectedNode.meta.question" class="text-xs leading-relaxed text-indigo-200">
            {{ selectedNode.meta.question }}
          </p>

          <div v-if="selectedNode.meta.excerpt || selectedNode.meta.unified_diff" class="rounded-xl border border-slate-800 bg-[#090C12] overflow-hidden">
            <div class="border-b border-slate-800 px-3 py-1.5 text-[11px] font-mono text-slate-400">
              {{ selectedNode.meta.path || '源码证据' }}
              <span v-if="selectedNode.meta.line_start"> L{{ selectedNode.meta.line_start }}-{{ selectedNode.meta.line_end }}</span>
            </div>
            <pre class="max-h-60 overflow-auto p-3 text-[11px] leading-relaxed text-slate-300"><code>{{ selectedNode.meta.unified_diff || selectedNode.meta.excerpt }}</code></pre>
          </div>

          <button
            v-if="selectedNode.type === 'probe'"
            @click="emit('open-probe-by-id', selectedNode.id)"
            class="w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-indigo-500 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-400 cursor-pointer"
          >
            <span>立即进入该反事实 Diff 追问</span>
            <ArrowRight class="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
