<script setup lang="ts">
import { computed, ref,watch, onMounted, onBeforeUnmount } from 'vue'
import {pythonTokens} from './pythonTokens'

const props = withDefaults(
  defineProps<{
    modelValue: string
    filename?: string
    languageLabel?: string
    readonly?: boolean
    workbench?: boolean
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
  (e: 'save'): void
  (e: 'run'): void
}>()

const gutterRef = ref<HTMLElement | null>(null)
const areaRef = ref<HTMLTextAreaElement | null>(null)
const highlight=ref<HTMLPreElement>()
const composing=ref(false)
const colored=computed(()=>props.workbench&&!composing.value&&props.modelValue.length<=12000)
const tokens=computed(()=>colored.value?pythonTokens(props.modelValue):[])
watch([()=>props.modelValue,colored],syncScroll,{flush:'post'})

const length = computed(() => Array.from(props.modelValue).length)
const lineCount = computed(() => Math.max(props.minRows, (props.modelValue || '').split('\n').length))

function syncScroll() {
  if (gutterRef.value && areaRef.value) {
    gutterRef.value.scrollTop = areaRef.value.scrollTop
    if(highlight.value){
      highlight.value.style.width=areaRef.value.clientWidth+'px'
      highlight.value.style.height=areaRef.value.clientHeight+'px'
      highlight.value.scrollTop=areaRef.value.scrollTop
      highlight.value.scrollLeft=areaRef.value.scrollLeft
    }
  }
}

let observer:ResizeObserver|undefined
onMounted(()=>{
  if(!props.workbench||!areaRef.value)return
  observer=new ResizeObserver(syncScroll)
  observer.observe(areaRef.value)
  syncScroll()
})
onBeforeUnmount(()=>observer?.disconnect())

function handleInput(e: Event) {
  emit('update:modelValue', (e.target as HTMLTextAreaElement).value)
}

function indent(el: HTMLTextAreaElement, key: string, shift: boolean) {
  const { value, selectionStart: start, selectionEnd: end } = el
  const first = value.slice(0, start).lastIndexOf('\n') + 1
  const prefix = value.slice(first, start)
  if (key === 'Enter') {
    const spaces = prefix.match(/^ */)![0] + (prefix.trimEnd().endsWith(':') ? '    ' : '')
    el.setRangeText('\n' + spaces, start, end, 'end')
  } else if (!shift && !value.slice(start, end).includes('\n')) {
    el.setRangeText('    ', start, end, 'end')
  } else {
    const boundary = end > start && value[end - 1] === '\n' ? end - 1 : end
    const next = value.indexOf('\n', boundary)
    const last = next < 0 ? value.length : next
    const before = value.slice(first, last)
    const after = shift ? before.replace(/^ {1,4}/gm, '') : before.replace(/^/gm, '    ')
    const delta = shift ? -before.match(/^ {0,4}/)![0].length : 4
    el.setRangeText(after, first, last)
    el.setSelectionRange(Math.max(first, start + delta), Math.max(first, end + after.length - before.length))
  }
  el.dispatchEvent(new Event('input', { bubbles:true }))
}

let escapeIndent = false
function handleKeydown(e: KeyboardEvent) {
  if (e.isComposing) return
  if (props.workbench && e.key === 'Escape') {
    escapeIndent = true
    return
  }
  const leave = escapeIndent && e.key === 'Tab'
  escapeIndent = false
  if (leave) return
  const mod = e.ctrlKey || e.metaKey
  if (mod && props.workbench && e.key.toLowerCase() === 's') {
    e.preventDefault()
    emit('save')
  } else if (!props.readonly && mod && e.key === 'Enter') {
    e.preventDefault()
    emit('run')
  } else if (!props.readonly && (e.key === 'Tab' || (props.workbench && e.key === 'Enter'))) {
    e.preventDefault()
    indent(e.target as HTMLTextAreaElement, e.key, e.shiftKey)
  }
}
</script>

<template>
  <div :class="workbench ? 'editor-surface' : 'flex flex-col bg-[#0C0C0E] overflow-hidden h-full'">
    <div v-if="!workbench" class="flex items-center justify-between gap-2 border-b border-white/[0.06] bg-[#141417] px-3 py-1.5 text-[11px] shrink-0">
      <div class="flex items-center gap-2 min-w-0">
        <span class="font-mono text-body truncate">{{ filename }}</span>
        <span class="rounded border border-line bg-soft px-1.5 py-0.2 font-mono text-xs text-muted">
          {{ languageLabel }}
        </span>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <slot name="actions" />
      </div>
    </div>

    <div class="relative flex flex-1 min-h-0 overflow-hidden">
      <!-- Synchronized Line Number Gutter -->
      <div
        ref="gutterRef" :class="{ 'gutter mono': workbench }" aria-hidden="true"
        class="w-11 shrink-0 select-none overflow-hidden border-r border-white/[0.05] bg-[#0E0E11] py-3 pr-2.5 text-right font-mono text-[11px] leading-[1.65] tabular-nums text-[#4A4A55]"
      >
        <div v-for="n in lineCount" :key="n">{{ n }}</div>
      </div>

      <div class="editor-input">
      <pre v-if="colored" ref="highlight" aria-hidden="true" class="code-ink mono"><span v-for="(t,i) in tokens" :key="i" :class="t.type">{{t.text}}</span></pre>
      <textarea
        ref="areaRef" :class="{ 'code-area': workbench, colored }" :id="workbench ? 'codeEditor' : undefined"
        :value="modelValue"
        :readonly="readonly"
        aria-label="代码编辑器"
        :aria-describedby="workbench ? 'codeEditorKeys' : undefined"
        @blur="escapeIndent=false"
        @compositionstart="composing=true"
        @compositionend="composing=false"
        @input="handleInput"
        @scroll="syncScroll"
        @keydown="handleKeydown"
        spellcheck="false"
        :rows="minRows"
        :placeholder="placeholder"
        class="code-editor flex-1 w-full bg-transparent px-3.5 py-3 text-sm leading-[23px] text-ink placeholder-muted focus:outline-none resize-none overflow-auto whitespace-pre"
      />
      </div>
      <span v-if="workbench" id="codeEditorKeys" class="sr-only">
        Tab缩进，Shift+Tab取消缩进。按Esc后再按Tab可离开编辑器。Ctrl+Enter调试，Ctrl+S保存。
      </span>
    </div>
    <span v-if="workbench" class="source-count" :class="{ excessive: length > 12000 }">
      {{ length }} / 12,000 字符
    </span>
  </div>
</template>

<style scoped>
.editor-input{position:relative;min-width:0;flex:1;display:flex;overflow:hidden}
.editor-surface {
  flex-direction: column;
}
.editor-surface .source-count {
  position: static;
  flex: none;
  align-self: flex-end;
  margin-right: 8px;
}
</style>
