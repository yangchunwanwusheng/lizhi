<script setup lang="ts">
import { computed, ref } from 'vue'

const props = withDefaults(
  defineProps<{
    modelValue: string
    filename?: string
    languageLabel?: string
    minRows?: number
    placeholder?: string
  }>(),
  {
    filename: 'solution.py',
    languageLabel: 'Python',
    minRows: 14,
    placeholder: '',
  },
)

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void
  (e: 'run'): void
}>()

const gutterRef = ref<HTMLElement | null>(null)
const areaRef = ref<HTMLTextAreaElement | null>(null)

const lineCount = computed(() => Math.max(props.minRows, (props.modelValue || '').split('\n').length))

function syncScroll() {
  if (gutterRef.value && areaRef.value) {
    gutterRef.value.scrollTop = areaRef.value.scrollTop
  }
}

function handleInput(e: Event) {
  emit('update:modelValue', (e.target as HTMLTextAreaElement).value)
}

function handleKeydown(e: KeyboardEvent) {
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
    e.preventDefault()
    emit('run')
    return
  }
  if (e.key === 'Tab') {
    e.preventDefault()
    const el = e.target as HTMLTextAreaElement
    const start = el.selectionStart
    const end = el.selectionEnd
    const next = props.modelValue.substring(0, start) + '    ' + props.modelValue.substring(end)
    emit('update:modelValue', next)
    requestAnimationFrame(() => {
      el.selectionStart = el.selectionEnd = start + 4
    })
  }
}
</script>

<template>
  <div class="flex flex-col bg-[#0C0C0E] overflow-hidden h-full">
    <div class="flex items-center justify-between gap-2 border-b border-white/[0.06] bg-[#141417] px-3 py-1.5 text-[11px] shrink-0">
      <div class="flex items-center gap-2 min-w-0">
        <span class="font-mono text-[#D4D4DC] truncate">{{ filename }}</span>
        <span class="rounded border border-white/[0.07] bg-white/[0.03] px-1.5 py-0.2 font-mono text-[10px] text-[#70707C]">
          {{ languageLabel }}
        </span>
      </div>
      <div class="flex items-center gap-2 shrink-0">
        <slot name="actions" />
      </div>
    </div>

    <div class="relative flex flex-1 min-h-0 overflow-hidden">
      <!-- Synchronized Line Number Gutter -->
      <div
        ref="gutterRef"
        class="w-11 shrink-0 select-none overflow-hidden border-r border-white/[0.05] bg-[#0E0E11] py-3 pr-2.5 text-right font-mono text-[11px] leading-[1.65] tabular-nums text-[#4A4A55]"
      >
        <div v-for="n in lineCount" :key="n">{{ n }}</div>
      </div>

      <!-- Editable Monospace Surface -->
      <textarea
        ref="areaRef"
        :value="modelValue"
        @input="handleInput"
        @scroll="syncScroll"
        @keydown="handleKeydown"
        spellcheck="false"
        :rows="minRows"
        :placeholder="placeholder"
        class="code-editor flex-1 w-full bg-transparent px-3.5 py-3 text-[12px] leading-[1.65] text-[#E4E4EA] placeholder-[#4A4A55] focus:outline-none resize-none overflow-auto whitespace-pre"
      />
    </div>
  </div>
</template>
