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

const layoutNodes = computed(() => {
  const columns: Record<string, GraphNode[]> = { claim: [], symbol: [], file: [], probe: [] }
  for (const n of props.nodes) {
    ;(columns[n.type] || columns.symbol).push(n)
  }
  const colX: Record<string, number> = { claim: 110, symbol: 360, file: 610, probe: 855 }
  const positioned: (GraphNode & { x: number; y: number })[] = []
  for (const [col, list] of Object.entries(columns)) {
    const gap = Math.max(92, Math.min(130, 420 / Math.max(1, list.length)))
    const startY = 84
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
      const active = selectedNode.value && (selectedNode.value.id === e.source || selectedNode.value.id === e.target)
      return {
        ...e,
        active: !!active,
        d: `M ${s.x + 84} ${s.y} C ${midX} ${s.y}, ${midX} ${t.y}, ${t.x - 84} ${t.y}`,
        lx: midX,
        ly: (s.y + t.y) / 2 - 7,
      }
    })
    .filter(Boolean) as Array<GraphEdge & { active: boolean; d: string; lx: number; ly: number }>
})

function nodeAccent(n: GraphNode): { accent: string; badge: string } {
  if (n.status === 'resolved') return { accent: '#34D399', badge: '已验证攻克' }
  if (n.type === 'probe') return { accent: '#9D8DF8', badge: '反事实探针' }
  if (n.type === 'file') return { accent: '#71717A', badge: '源码文件' }
  if (n.status === 'ghost_claim') return { accent: '#F43F5E', badge: '幽灵主张' }
  if (n.status === 'paper_armor') return { accent: '#EAB308', badge: '纸面防御' }
  if (n.type === 'claim') return { accent: '#9D8DF8', badge: '简历主张' }
  return { accent: '#34D399', badge: 'AST 符号' }
}

function edgeStroke(rel: string, active: boolean): string {
  if (rel === 'resolved') return '#34D399'
  if (active) return '#9D8DF8'
  return 'rgba(255, 255, 255, 0.16)'
}
</script>

<template>
  <div class="space-y-4">
    <!-- Slim Header -->
    <div class="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-white/[0.07]">
      <div class="space-y-0.5">
        <h1 class="text-[18px] font-semibold tracking-tight text-[#ECECEF]">证据链图谱</h1>
        <p class="text-xs text-[#8E8E98]">Claim → AST Symbol → Source File → Counterfactual Probe 交互式溯源关系图</p>
      </div>
      <div class="flex items-center gap-3 text-[11px] text-[#8E8E98]">
        <span class="inline-flex items-center gap-1.5"><span class="h-1.5 w-1.5 rounded-full bg-[#34D399]"></span>已验证</span>
        <span class="inline-flex items-center gap-1.5"><span class="h-1.5 w-1.5 rounded-full bg-[#EAB308]"></span>纸面防御</span>
        <span class="inline-flex items-center gap-1.5"><span class="h-1.5 w-1.5 rounded-full bg-[#F43F5E]"></span>幽灵主张</span>
        <span class="inline-flex items-center gap-1.5"><span class="h-1.5 w-1.5 rounded-full bg-[#9D8DF8]"></span>反事实探针</span>
        <div class="ml-2 flex items-center gap-0.5 rounded-md border border-white/[0.08] bg-[#141416] p-0.5">
          <button @click="zoom = Math.min(1.5, zoom + 0.15)" class="rounded p-1 text-[#9A9AA3] hover:bg-white/[0.06] hover:text-[#ECECEF] cursor-pointer"><ZoomIn class="h-3.5 w-3.5" /></button>
          <button @click="zoom = Math.max(0.7, zoom - 0.15)" class="rounded p-1 text-[#9A9AA3] hover:bg-white/[0.06] hover:text-[#ECECEF] cursor-pointer"><ZoomOut class="h-3.5 w-3.5" /></button>
          <button @click="zoom = 1" class="rounded p-1 text-[#9A9AA3] hover:bg-white/[0.06] hover:text-[#ECECEF] cursor-pointer"><RotateCcw class="h-3.5 w-3.5" /></button>
        </div>
      </div>
    </div>

    <div v-if="!props.nodes.length" class="rounded-lg border border-dashed border-white/[0.1] bg-[#141416] p-12 text-center space-y-3">
      <Network class="mx-auto h-7 w-7 text-[#52525B]" />
      <p class="text-[13px] text-[#9A9AA3]">尚未生成证据链图谱。请先完成一次「60 秒极速体检」。</p>
      <button @click="emit('navigate', 'quickscan')" class="rounded-md bg-[#ECECEF] px-3.5 py-1.5 text-xs font-medium text-[#0E0E10] hover:bg-white cursor-pointer">
        前往极速体检
      </button>
    </div>

    <!-- Obsidian Split Canvas + Right Docked Inspector -->
    <div v-else class="grid lg:grid-cols-12 rounded-lg border border-white/[0.08] bg-[#111113] overflow-hidden">
      <!-- Graph Canvas -->
      <div class="lg:col-span-8 bg-[#0D0D0F] overflow-auto p-2 border-b lg:border-b-0 lg:border-r border-white/[0.07]" style="min-height: 490px">
        <svg
          :style="{ width: zoom === 1 ? '100%' : `${980 * zoom}px`, height: zoom === 1 ? 'auto' : `${500 * zoom}px` }"
          viewBox="0 0 980 500"
          class="mx-auto block select-none"
        >
          <defs>
            <pattern id="obsidian-dots" width="20" height="20" patternUnits="userSpaceOnUse">
              <circle cx="1" cy="1" r="0.9" fill="rgba(255,255,255,0.08)" />
            </pattern>
          </defs>
          <rect width="980" height="500" fill="url(#obsidian-dots)" />

          <!-- Column Headers -->
          <text x="110" y="30" text-anchor="middle" fill="#63636C" font-size="10.5" font-weight="500" letter-spacing="0.06em">01 · CLAIM</text>
          <text x="360" y="30" text-anchor="middle" fill="#63636C" font-size="10.5" font-weight="500" letter-spacing="0.06em">02 · AST SYMBOL</text>
          <text x="610" y="30" text-anchor="middle" fill="#63636C" font-size="10.5" font-weight="500" letter-spacing="0.06em">03 · SOURCE FILE</text>
          <text x="855" y="30" text-anchor="middle" fill="#63636C" font-size="10.5" font-weight="500" letter-spacing="0.06em">04 · PROBE</text>

          <!-- Hairline Wires -->
          <g v-for="(edge, idx) in layoutEdges" :key="idx">
            <path
              :d="edge.d"
              fill="none"
              :stroke="edgeStroke(edge.relation, edge.active)"
              :stroke-width="edge.active ? 1.8 : 1.1"
            />
            <text
              :x="edge.lx"
              :y="edge.ly"
              text-anchor="middle"
              :fill="edge.active ? '#D4D4D8' : '#63636C'"
              font-size="9.5"
            >
              {{ edge.label }}
            </text>
          </g>

          <!-- Obsidian Matte Nodes -->
          <g
            v-for="node in layoutNodes"
            :key="node.id"
            class="cursor-pointer"
            @click="selectedNode = node"
          >
            <rect
              :x="node.x - 84"
              :y="node.y - 25"
              width="168"
              height="50"
              rx="6"
              :fill="selectedNode?.id === node.id ? '#202026' : '#161619'"
              :stroke="selectedNode?.id === node.id ? '#9D8DF8' : 'rgba(255,255,255,0.1)'"
              :stroke-width="selectedNode?.id === node.id ? 1.5 : 1"
            />
            <!-- Crisp 3px Left Status Strip -->
            <rect
              :x="node.x - 84"
              :y="node.y - 25"
              width="3"
              height="50"
              rx="1.5"
              :fill="nodeAccent(node).accent"
            />
            <text :x="node.x - 73" :y="node.y - 7" :fill="nodeAccent(node).accent" font-size="9.5" font-weight="500">
              {{ nodeAccent(node).badge }}
            </text>
            <text :x="node.x - 73" :y="node.y + 11" fill="#ECECEF" font-size="11">
              {{ node.label.length > 20 ? node.label.slice(0, 19) + '…' : node.label }}
            </text>
          </g>
        </svg>
      </div>

      <!-- Right Docked Inspector -->
      <div class="lg:col-span-4 bg-[#141416] p-5 flex flex-col justify-between">
        <div v-if="!selectedNode" class="my-auto text-center space-y-2 py-12">
          <Code2 class="mx-auto h-6 w-6 text-[#52525B]" />
          <p class="text-[13px] text-[#9A9AA3]">选中任意节点查看详情</p>
          <p class="text-xs text-[#63636C]">检查 AST 源码范围、圈复杂度或直接跳转至对应反事实 Diff 追问</p>
        </div>

        <div v-else class="space-y-4">
          <div class="space-y-1.5">
            <span class="inline-block rounded border border-white/[0.08] bg-[#1C1C20] px-2 py-0.5 text-[10px] font-mono text-[#9A9AA3]">
              {{ selectedNode.type.toUpperCase() }} · {{ selectedNode.status }}
            </span>
            <h3 class="text-sm font-medium text-[#ECECEF]">{{ selectedNode.label }}</h3>
          </div>

          <p v-if="selectedNode.meta.full_text" class="text-xs leading-relaxed text-[#A1A1AA]">
            {{ selectedNode.meta.full_text }}
          </p>
          <p v-if="selectedNode.meta.headline" class="text-xs text-[#EAB308]">
            {{ selectedNode.meta.headline }}
          </p>
          <p v-if="selectedNode.meta.question" class="text-xs leading-relaxed text-[#D4D4D8]">
            {{ selectedNode.meta.question }}
          </p>

          <div v-if="selectedNode.meta.excerpt || selectedNode.meta.unified_diff" class="rounded-md border border-white/[0.07] bg-[#0B0B0D] overflow-hidden">
            <div class="border-b border-white/[0.06] bg-[#121214] px-3 py-1.5 text-[10px] font-mono text-[#71717A]">
              {{ selectedNode.meta.path || '源码证据' }}
              <span v-if="selectedNode.meta.line_start"> L{{ selectedNode.meta.line_start }}-{{ selectedNode.meta.line_end }}</span>
            </div>
            <pre class="max-h-60 overflow-auto p-3 text-[11px] leading-relaxed text-[#C4C4CC] whitespace-pre-wrap break-words"><code>{{ selectedNode.meta.unified_diff || selectedNode.meta.excerpt }}</code></pre>
          </div>

          <button
            v-if="selectedNode.type === 'probe'"
            @click="emit('open-probe-by-id', selectedNode.id)"
            class="w-full inline-flex items-center justify-center gap-1.5 rounded-md bg-[#ECECEF] px-3.5 py-2 text-xs font-medium text-[#0E0E10] hover:bg-white transition cursor-pointer"
          >
            <span>打开反事实 Diff 追问</span>
            <ArrowRight class="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
