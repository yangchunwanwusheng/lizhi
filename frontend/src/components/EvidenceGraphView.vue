<script setup lang="ts">
import { ref, computed } from 'vue'
import { Network, Code2, ArrowRight, ZoomIn, ZoomOut, Maximize2 } from 'lucide-vue-next'
import type { GraphNode, GraphEdge } from '../api'
import { nodeStatusLabel, nodeTypeLabel, riskLabel } from '../i18n'
import CodeViewer from './CodeViewer.vue'

const props = defineProps<{
  nodes: GraphNode[]
  edges: GraphEdge[]
}>()

const emit = defineEmits<{
  (e: 'open-probe-by-id', probeId: string): void
  (e: 'navigate', tab: string): void
}>()

const scale = ref(1)
const panX = ref(0)
const panY = ref(0)
const dragging = ref(false)
const dragOrigin = ref({ x: 0, y: 0 })
const selectedNode = ref<GraphNode | null>(null)
const hoveredNodeId = ref<string | null>(null)

const layoutNodes = computed(() => {
  const columns: Record<string, GraphNode[]> = { claim: [], symbol: [], file: [], probe: [] }
  for (const n of props.nodes) {
    ;(columns[n.type] || columns.symbol).push(n)
  }
  const colX: Record<string, number> = { claim: 112, symbol: 356, file: 604, probe: 852 }
  const positioned: (GraphNode & { x: number; y: number })[] = []
  for (const [col, list] of Object.entries(columns)) {
    const gap = Math.max(96, Math.min(132, 390 / Math.max(1, list.length)))
    const startY = 92
    list.forEach((node, i) => {
      positioned.push({ ...node, x: colX[col] ?? 356, y: startY + i * gap })
    })
  }
  return positioned
})

const nodeMap = computed(() => {
  const map: Record<string, GraphNode & { x: number; y: number }> = {}
  for (const n of layoutNodes.value) map[n.id] = n
  return map
})

// 计算当前聚焦节点（悬停优先，其次选中）的完整上下游因果子图（Obsidian Graph 核心聚焦手感）
const focusNodeId = computed(() => hoveredNodeId.value || selectedNode.value?.id || null)

const focusedChainIds = computed<Set<string>>(() => {
  const root = focusNodeId.value
  if (!root) return new Set()
  const outAdj: Record<string, string[]> = {}
  const inAdj: Record<string, string[]> = {}
  for (const e of props.edges) {
    ;(outAdj[e.source] ||= []).push(e.target)
    ;(inAdj[e.target] ||= []).push(e.source)
  }
  const visited = new Set<string>([root])
  const walk = (adj: Record<string, string[]>) => {
    const q = [root]
    while (q.length) {
      const cur = q.shift()!
      for (const nxt of adj[cur] || []) {
        if (!visited.has(nxt)) {
          visited.add(nxt)
          q.push(nxt)
        }
      }
    }
  }
  walk(outAdj)
  walk(inAdj)
  return visited
})

const layoutEdges = computed(() => {
  const chain = focusedChainIds.value
  const hasFocus = !!focusNodeId.value
  return props.edges
    .map((e) => {
      const s = nodeMap.value[e.source]
      const t = nodeMap.value[e.target]
      if (!s || !t) return null
      const midX = (s.x + t.x) / 2
      const inChain = !hasFocus || (chain.has(e.source) && chain.has(e.target))
      return {
        ...e,
        inChain,
        highlighted: hasFocus && chain.has(e.source) && chain.has(e.target),
        d: `M ${s.x + 88} ${s.y} C ${midX} ${s.y}, ${midX} ${t.y}, ${t.x - 88} ${t.y}`,
        lx: midX,
        ly: (s.y + t.y) / 2 - 8,
      }
    })
    .filter(Boolean) as Array<GraphEdge & { inChain: boolean; highlighted: boolean; d: string; lx: number; ly: number }>
})

function isNodeInFocus(id: string): boolean {
  if (!focusNodeId.value) return true
  return focusedChainIds.value.has(id)
}

function nodeAccentColor(n: GraphNode): string {
  if (n.status === 'resolved') return '#4FBC8D'
  if (n.type === 'probe') return '#8B7CF6'
  if (n.type === 'file') return '#70707C'
  return riskLabel(n.status).dot
}

function handleWheel(e: WheelEvent) {
  e.preventDefault()
  const delta = e.deltaY < 0 ? 0.08 : -0.08
  scale.value = Math.min(1.6, Math.max(0.65, Number((scale.value + delta).toFixed(2))))
}

function startPan(e: MouseEvent) {
  if ((e.target as HTMLElement)?.closest('[data-graph-node]')) return
  dragging.value = true
  dragOrigin.value = { x: e.clientX - panX.value, y: e.clientY - panY.value }
}

function onPan(e: MouseEvent) {
  if (!dragging.value) return
  panX.value = e.clientX - dragOrigin.value.x
  panY.value = e.clientY - dragOrigin.value.y
}

function endPan() {
  dragging.value = false
}

function resetView() {
  scale.value = 1
  panX.value = 0
  panY.value = 0
}
</script>

<template>
  <div class="flex-1 min-h-0 flex flex-col">
    <!-- Slim Graph Toolbar -->
    <div class="h-10 shrink-0 border-b border-white/[0.07] bg-[#141417]/60 px-4 flex items-center justify-between gap-3 text-[11.5px]">
      <div class="flex items-center gap-4 text-[#84848F]">
        <span class="inline-flex items-center gap-1.5"><span class="h-1.5 w-1.5 rounded-full bg-[#9898A3]" />候选源码</span>
        <span class="inline-flex items-center gap-1.5"><span class="h-1.5 w-1.5 rounded-full bg-[#4FBC8D]" />探针已通过</span>
        <span class="inline-flex items-center gap-1.5"><span class="h-1.5 w-1.5 rounded-full bg-[#D9A74A]" />纸面防御</span>
        <span class="inline-flex items-center gap-1.5"><span class="h-1.5 w-1.5 rounded-full bg-[#E56B6F]" />指标待佐证</span>
        <span class="inline-flex items-center gap-1.5"><span class="h-1.5 w-1.5 rounded-full bg-[#8B7CF6]" />反事实探针</span>
        <span class="hidden md:inline text-[#52525C]">悬停节点聚焦整条因果链 · 拖拽画布平移 · 滚轮缩放</span>
      </div>

      <div class="flex items-center gap-1">
        <span class="font-mono text-[10.5px] tabular-nums text-[#62626D] mr-1">{{ Math.round(scale * 100) }}%</span>
        <button @click="scale = Math.min(1.6, scale + 0.12)" title="放大" class="rounded p-1 text-[#84848F] hover:bg-white/[0.06] hover:text-[#EAEAEF] cursor-pointer"><ZoomIn class="h-3.5 w-3.5" /></button>
        <button @click="scale = Math.max(0.65, scale - 0.12)" title="缩小" class="rounded p-1 text-[#84848F] hover:bg-white/[0.06] hover:text-[#EAEAEF] cursor-pointer"><ZoomOut class="h-3.5 w-3.5" /></button>
        <button @click="resetView" title="重置视图" class="rounded p-1 text-[#84848F] hover:bg-white/[0.06] hover:text-[#EAEAEF] cursor-pointer"><Maximize2 class="h-3.5 w-3.5" /></button>
      </div>
    </div>

    <!-- Empty State -->
    <div v-if="!props.nodes.length" class="flex-1 flex items-center justify-center p-10 text-center">
      <div class="space-y-3">
        <Network class="mx-auto h-7 w-7 text-[#4A4A55]" />
        <p class="text-[13px] text-[#9898A3]">尚未生成证据链图谱，请先运行一次「简历与源码体检」。</p>
        <button @click="emit('navigate', 'quickscan')" class="rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium cursor-pointer">
          前往体检
        </button>
      </div>
    </div>

    <!-- Full-Bleed Obsidian Graph Canvas + Right Docked Inspector -->
    <div v-else class="flex-1 min-h-0 flex flex-col lg:flex-row overflow-hidden">
      <!-- Interactive Pan/Zoom Canvas -->
      <div
        class="flex-1 min-h-[380px] bg-[#0E0E10] overflow-hidden relative select-none"
        :class="dragging ? 'cursor-grabbing' : 'cursor-grab'"
        @wheel="handleWheel"
        @mousedown="startPan"
        @mousemove="onPan"
        @mouseup="endPan"
        @mouseleave="endPan"
      >
        <svg viewBox="0 0 980 500" class="w-full h-full">
          <defs>
            <pattern id="obsidian-micro-dots" width="22" height="22" patternUnits="userSpaceOnUse">
              <circle cx="1" cy="1" r="0.85" fill="rgba(255,255,255,0.065)" />
            </pattern>
          </defs>
          <rect width="980" height="500" fill="url(#obsidian-micro-dots)" />

          <g :transform="`translate(${panX}, ${panY}) scale(${scale})`" style="transform-origin: 490px 250px;">
            <!-- Clean Chinese Column Headers -->
            <text x="112" y="34" text-anchor="middle" fill="#62626D" font-size="11" font-weight="500">简历主张</text>
            <text x="356" y="34" text-anchor="middle" fill="#62626D" font-size="11" font-weight="500">核心代码符号</text>
            <text x="604" y="34" text-anchor="middle" fill="#62626D" font-size="11" font-weight="500">所属源文件</text>
            <text x="852" y="34" text-anchor="middle" fill="#62626D" font-size="11" font-weight="500">反事实追问</text>

            <!-- Causal Wires with Smooth Spotlight Dimming -->
            <g
              v-for="(edge, idx) in layoutEdges"
              :key="idx"
              :style="{ opacity: edge.inChain ? 1 : 0.16, transition: 'opacity 160ms ease' }"
            >
              <path
                :d="edge.d"
                fill="none"
                :stroke="edge.relation === 'resolved' ? '#4FBC8D' : edge.highlighted ? '#8B7CF6' : 'rgba(255,255,255,0.16)'"
                :stroke-width="edge.highlighted ? 1.8 : 1.1"
              />
              <text
                :x="edge.lx"
                :y="edge.ly"
                text-anchor="middle"
                :fill="edge.highlighted ? '#D4D4DC' : '#62626D'"
                font-size="9.5"
              >
                {{ edge.label }}
              </text>
            </g>

            <!-- Matte Obsidian Nodes (Strict SVG clipPath + CJK-safe foreignObject truncation — zero overflow guaranteed) -->
            <g
              v-for="node in layoutNodes"
              :key="node.id"
              data-graph-node
              class="cursor-pointer"
              :style="{ opacity: isNodeInFocus(node.id) ? 1 : 0.22, transition: 'opacity 160ms ease' }"
              @mouseenter="hoveredNodeId = node.id"
              @mouseleave="hoveredNodeId = null"
              @click.stop="selectedNode = node"
            >
              <title>{{ node.label }}</title>
              <rect
                :x="node.x - 88"
                :y="node.y - 26"
                width="176"
                height="52"
                rx="6"
                :fill="selectedNode?.id === node.id ? '#212128' : '#17171B'"
                :stroke="selectedNode?.id === node.id ? '#8B7CF6' : hoveredNodeId === node.id ? 'rgba(255,255,255,0.22)' : 'rgba(255,255,255,0.09)'"
                :stroke-width="selectedNode?.id === node.id ? 1.4 : 1"
              />
              <foreignObject :x="node.x - 80" :y="node.y - 21" width="160" height="42">
                <div xmlns="http://www.w3.org/1999/xhtml" class="w-full h-full flex flex-col justify-center overflow-hidden">
                  <div class="flex items-center gap-1.5 min-w-0">
                    <span class="h-1.5 w-1.5 rounded-full shrink-0" :style="{ backgroundColor: nodeAccentColor(node) }" />
                    <span class="text-[9.5px] font-medium text-[#9898A3] truncate leading-tight">
                      {{ nodeStatusLabel(node.type, node.status) }}
                    </span>
                  </div>
                  <div class="mt-0.5 text-[11px] font-normal text-[#EAEAEF] truncate leading-snug">
                    {{ node.label }}
                  </div>
                </div>
              </foreignObject>
            </g>
          </g>
        </svg>
      </div>

      <!-- Docked Right Inspector (Pure Chinese Metadata + Syntax-Highlighted CodeViewer) -->
      <aside class="lg:w-[360px] xl:w-[400px] shrink-0 border-t lg:border-t-0 lg:border-l border-white/[0.075] bg-[#141417] overflow-y-auto p-5 flex flex-col">
        <div v-if="!selectedNode" class="my-auto text-center space-y-2 py-10">
          <Code2 class="mx-auto h-6 w-6 text-[#4A4A55]" />
          <p class="text-[13px] text-[#9898A3]">点选左侧节点查看溯源详情</p>
          <p class="text-xs text-[#62626D]">查看高亮源码、风险结论，或直接跳转进入反事实追问</p>
        </div>

        <div v-else class="space-y-4">
          <div class="space-y-1.5 pb-3 border-b border-white/[0.06]">
            <div class="flex items-center gap-2 text-[11px] text-[#84848F]">
              <span class="h-1.5 w-1.5 rounded-full" :style="{ backgroundColor: nodeAccentColor(selectedNode) }" />
              <span>{{ nodeTypeLabel(selectedNode.type) }}</span>
              <span class="text-[#4A4A55]">·</span>
              <span>{{ nodeStatusLabel(selectedNode.type, selectedNode.status) }}</span>
            </div>
            <h3 class="text-[14px] font-semibold text-[#EAEAEF] break-words">{{ selectedNode.label }}</h3>
          </div>

          <p v-if="selectedNode.meta.full_text" class="text-[12.5px] leading-relaxed text-[#A4A4AF]">
            {{ selectedNode.meta.full_text }}
          </p>
          <p v-if="selectedNode.meta.headline" class="text-xs leading-relaxed text-[#E7C178]">
            {{ selectedNode.meta.headline }}
          </p>
          <p v-if="selectedNode.meta.question" class="text-[12.5px] leading-relaxed text-[#D4D4DC]">
            {{ selectedNode.meta.question }}
          </p>

          <CodeViewer
            v-if="selectedNode.meta.excerpt || selectedNode.meta.unified_diff"
            :code="selectedNode.meta.unified_diff || selectedNode.meta.excerpt"
            :mode="selectedNode.meta.unified_diff ? 'diff' : 'python'"
            :start-line="selectedNode.meta.line_start || 1"
            :title="selectedNode.meta.path || '关联源码'"
            :subtitle="selectedNode.meta.line_start ? `第 ${selectedNode.meta.line_start}-${selectedNode.meta.line_end} 行` : ''"
            max-height="320px"
            wrap
          />

          <button
            v-if="selectedNode.type === 'probe'"
            @click="emit('open-probe-by-id', selectedNode.id)"
            class="w-full inline-flex items-center justify-center gap-1.5 rounded-md btn-primary px-3.5 py-2 text-xs font-medium cursor-pointer"
          >
            <span>进入该反事实追问</span>
            <ArrowRight class="h-3.5 w-3.5" />
          </button>
        </div>
      </aside>
    </div>
  </div>
</template>
