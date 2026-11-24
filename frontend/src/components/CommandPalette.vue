<script setup lang="ts">
import { ref, computed, watch, nextTick } from 'vue'
import { Search, CornerDownLeft } from 'lucide-vue-next'

export interface PaletteCommand {
  id: string
  group: string
  label: string
  hint?: string
  action: () => void
}

const props = defineProps<{
  open: boolean
  commands: PaletteCommand[]
}>()

const emit = defineEmits<{
  (e: 'close'): void
}>()

const query = ref('')
const activeIdx = ref(0)
const inputRef = ref<HTMLInputElement | null>(null)

const filtered = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return props.commands
  return props.commands.filter(
    (c) => c.label.toLowerCase().includes(q) || c.group.toLowerCase().includes(q) || (c.hint || '').toLowerCase().includes(q),
  )
})

watch(
  () => props.open,
  async (val) => {
    if (val) {
      query.value = ''
      activeIdx.value = 0
      await nextTick()
      inputRef.value?.focus()
    }
  },
)

watch(filtered, () => {
  activeIdx.value = 0
})

function execute(cmd: PaletteCommand) {
  cmd.action()
  emit('close')
}

function handleKeydown(e: KeyboardEvent) {
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    activeIdx.value = (activeIdx.value + 1) % Math.max(1, filtered.value.length)
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    activeIdx.value = (activeIdx.value - 1 + Math.max(1, filtered.value.length)) % Math.max(1, filtered.value.length)
  } else if (e.key === 'Enter' && filtered.value[activeIdx.value]) {
    e.preventDefault()
    execute(filtered.value[activeIdx.value])
  } else if (e.key === 'Escape') {
    emit('close')
  }
}
</script>

<template>
  <div
    v-if="open"
    class="fixed inset-0 z-50 flex items-start justify-center bg-black/55 backdrop-blur-[2px] pt-[14vh] px-4"
    @click.self="emit('close')"
  >
    <div
      class="w-full max-w-[520px] rounded-lg surface-elevated overflow-hidden shadow-2xl"
      @keydown="handleKeydown"
    >
      <div class="flex items-center gap-2.5 border-b border-white/[0.07] px-3.5 py-2.5">
        <Search class="h-4 w-4 text-[#70707C] shrink-0" />
        <input
          ref="inputRef"
          v-model="query"
          placeholder="搜索页面、动作或工作流命令..."
          class="w-full bg-transparent text-[13px] text-[#EAEAEF] placeholder-[#62626D] focus:outline-none"
        />
        <kbd class="kbd-cap">Esc</kbd>
      </div>

      <div class="max-h-[320px] overflow-y-auto py-1.5">
        <div v-if="!filtered.length" class="px-4 py-8 text-center text-xs text-[#62626D]">
          未找到匹配的命令
        </div>
        <button
          v-for="(cmd, idx) in filtered"
          :key="cmd.id"
          @click="execute(cmd)"
          @mouseenter="activeIdx = idx"
          class="w-full flex items-center justify-between gap-3 px-3.5 py-2 text-left text-[12.5px] transition-colors cursor-pointer"
          :class="idx === activeIdx ? 'bg-white/[0.07] text-[#EAEAEF]' : 'text-[#9898A3]'"
        >
          <span class="flex items-center gap-2.5 min-w-0">
            <span class="text-[10px] text-[#62626D] w-14 shrink-0">{{ cmd.group }}</span>
            <span class="truncate">{{ cmd.label }}</span>
          </span>
          <span class="flex items-center gap-1.5 shrink-0">
            <kbd v-if="cmd.hint" class="kbd-cap">{{ cmd.hint }}</kbd>
            <CornerDownLeft v-if="idx === activeIdx" class="h-3 w-3 text-[#8B7CF6]" />
          </span>
        </button>
      </div>
    </div>
  </div>
</template>
