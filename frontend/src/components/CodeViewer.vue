<script setup lang="ts">
import { computed, ref } from 'vue'
import { diffRows, type DiffRow } from '../codeLines'
import { Copy, Check } from 'lucide-vue-next'

const props = withDefaults(
  defineProps<{
    code: string
    mode?: 'python' | 'diff'
    startLine?: number
    title?: string
    subtitle?: string
    maxHeight?: string
    showCopy?: boolean
    wrap?: boolean
  }>(),
  {
    mode: 'python',
    startLine: 1,
    title: '',
    subtitle: '',
    maxHeight: '360px',
    showCopy: true,
    wrap: false,
  },
)

const copied = ref(false)

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
}

const PY_KEYWORDS = new Set([
  'async', 'await', 'def', 'class', 'return', 'if', 'elif', 'else', 'for', 'while',
  'in', 'not', 'and', 'or', 'is', 'None', 'True', 'False', 'try', 'except', 'finally',
  'raise', 'with', 'as', 'import', 'from', 'pass', 'break', 'continue', 'yield', 'lambda',
])

const TOKEN_RE = /(#.*$)|("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(@[A-Za-z_][A-Za-z0-9_.]*)|\b(\d+(?:\.\d+)?)\b|\b([A-Za-z_][A-Za-z0-9_]*)\b/g

function highlightPythonLine(rawLine: string): string {
  let out = ''
  let lastIndex = 0
  let prevWasDefOrClass = false
  TOKEN_RE.lastIndex = 0

  let m: RegExpExecArray | null
  while ((m = TOKEN_RE.exec(rawLine)) !== null) {
    if (m.index > lastIndex) {
      out += escapeHtml(rawLine.slice(lastIndex, m.index))
    }
    const [full, cmt, str, dec, num, ident] = m
    if (cmt) {
      out += `<span class="tok-cmt">${escapeHtml(cmt)}</span>`
      prevWasDefOrClass = false
    } else if (str) {
      out += `<span class="tok-str">${escapeHtml(str)}</span>`
      prevWasDefOrClass = false
    } else if (dec) {
      out += `<span class="tok-dec">${escapeHtml(dec)}</span>`
      prevWasDefOrClass = false
    } else if (num) {
      out += `<span class="tok-num">${escapeHtml(num)}</span>`
      prevWasDefOrClass = false
    } else if (ident) {
      if (PY_KEYWORDS.has(ident)) {
        out += `<span class="tok-kw">${escapeHtml(ident)}</span>`
        prevWasDefOrClass = ident === 'def' || ident === 'class'
      } else if (prevWasDefOrClass) {
        out += `<span class="tok-fn">${escapeHtml(ident)}</span>`
        prevWasDefOrClass = false
      } else {
        out += escapeHtml(ident)
        prevWasDefOrClass = false
      }
    } else {
      out += escapeHtml(full)
    }
    lastIndex = m.index + full.length
  }

  if (lastIndex < rawLine.length) {
    out += escapeHtml(rawLine.slice(lastIndex))
  }
  return out || '&nbsp;'
}

const lines = computed(() => {
  const rows: DiffRow[] = props.mode === 'diff'
    ? diffRows(props.code, props.startLine)
    : props.code.replace(/\r\n/g, '\n').split('\n').map((code, index) => ({
        before: props.startLine + index, kind: 'normal', code,
      }))
  return rows.map(row => ({
    ...row,
    html: row.kind === 'meta' ? escapeHtml(row.code) : highlightPythonLine(row.code),
  }))
})

async function copyCode() {
  try {
    await navigator.clipboard.writeText(props.code || '')
    copied.value = true
    setTimeout(() => (copied.value = false), 1600)
  } catch {
    // ignore clipboard error
  }
}
</script>

<template>
  <div class="group rounded-[10px] border border-line bg-paper overflow-hidden">
    <div
      v-if="title || subtitle || showCopy"
      class="flex items-center justify-between gap-2 border-b border-line bg-soft px-3 py-2 text-xs"
    >
      <div class="flex items-center gap-2 min-w-0 font-mono">
        <span v-if="title" class="truncate text-body">{{ title }}</span>
        <span v-if="subtitle" class="shrink-0 text-muted">{{ subtitle }}</span>
      </div>
      <button
        v-if="showCopy"
        @click="copyCode"
        class="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-xs text-muted hover:bg-soft hover:text-ink transition cursor-pointer"
      >
        <Check v-if="copied" class="h-3 w-3 text-success" />
        <Copy v-else class="h-3 w-3" />
        <span>{{ copied ? '已复制' : '复制' }}</span>
      </button>
    </div>

    <div class="overflow-auto font-mono text-[13px] leading-[1.8] [font-variant-ligatures:none]" :style="{ maxHeight }">
      <div class="py-3" :class="wrap ? 'w-full' : 'min-w-max'">
        <div
          v-for="(ln, idx) in lines"
          :key="idx"
          class="flex px-3"
          :class="{
            'bg-success/[0.09]': ln.kind === 'add',
            'bg-warning/[0.10]': ln.kind === 'del',
            'bg-brand/[0.06]': ln.kind === 'meta',
            'hover:bg-soft': ln.kind === 'normal',
          }"
        >
          <span class="line-numbers" aria-hidden="true">
            <span>{{ ln.before }}</span>
            <span v-if="mode === 'diff'">{{ ln.after }}</span>
          </span>
          <span v-if="mode === 'diff'" class="w-4 shrink-0 select-none" :class="ln.kind === 'del' ? 'text-warning' : 'text-success'">
            {{ ln.kind === 'del' ? '−' : ln.kind === 'add' ? '+' : '' }}
          </span>
          <span
            class="min-w-0"
            :class="[ln.kind === 'meta' ? 'text-muted' : 'text-body', wrap ? 'whitespace-pre-wrap [overflow-wrap:anywhere] flex-1' : 'whitespace-pre']"
            v-html="ln.html"
          />
        </div>
      </div>
    </div>
  </div>
</template>
<style scoped>
.line-numbers{display:flex;flex:none;gap:6px;user-select:none;text-align:right;color:var(--color-muted);font-size:12px;line-height:23.4px;margin-right:10px;padding-right:10px;border-right:1px solid var(--color-line)}
.line-numbers span{width:4ch}
@media(max-width:600px){.line-numbers{gap:3px;margin-right:6px;padding-right:6px}}
</style>
