<script setup lang="ts">
import { computed, ref } from 'vue'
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

interface RenderedLine {
  num: number
  kind: 'normal' | 'add' | 'del' | 'meta'
  html: string
}

const lines = computed<RenderedLine[]>(() => {
  const rawLines = (props.code || '').replace(/\r\n/g, '\n').split('\n')
  return rawLines.map((line, i) => {
    if (props.mode === 'diff') {
      if (line.startsWith('---') || line.startsWith('+++') || line.startsWith('@@')) {
        return { num: props.startLine + i, kind: 'meta', html: `<span class="tok-kw">${escapeHtml(line)}</span>` }
      }
      if (line.startsWith('+')) {
        return {
          num: props.startLine + i,
          kind: 'add',
          html: `<span class="text-[#4FBC8D] select-none">+</span>${highlightPythonLine(line.slice(1))}`,
        }
      }
      if (line.startsWith('-')) {
        return {
          num: props.startLine + i,
          kind: 'del',
          html: `<span class="text-[#E56B6F] select-none">-</span>${highlightPythonLine(line.slice(1))}`,
        }
      }
      const body = line.startsWith(' ') ? line.slice(1) : line
      return {
        num: props.startLine + i,
        kind: 'normal',
        html: `<span class="select-none">&nbsp;</span>${highlightPythonLine(body)}`,
      }
    }
    return {
      num: props.startLine + i,
      kind: 'normal',
      html: highlightPythonLine(line),
    }
  })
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
  <div class="group rounded-md border border-white/[0.075] bg-[#0C0C0E] overflow-hidden">
    <div
      v-if="title || subtitle || showCopy"
      class="flex items-center justify-between gap-2 border-b border-white/[0.06] bg-[#141417] px-3 py-1.5 text-[11px]"
    >
      <div class="flex items-center gap-2 min-w-0 font-mono">
        <span v-if="title" class="truncate text-[#D4D4DC]">{{ title }}</span>
        <span v-if="subtitle" class="shrink-0 text-[#62626D]">{{ subtitle }}</span>
      </div>
      <button
        v-if="showCopy"
        @click="copyCode"
        class="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-[#70707C] hover:bg-white/[0.06] hover:text-[#EAEAEF] transition cursor-pointer"
      >
        <Check v-if="copied" class="h-3 w-3 text-[#4FBC8D]" />
        <Copy v-else class="h-3 w-3" />
        <span>{{ copied ? '已复制' : '复制' }}</span>
      </button>
    </div>

    <div class="overflow-auto font-mono text-[12px] leading-[1.65]" :style="{ maxHeight }">
      <div class="py-2" :class="wrap ? 'w-full' : 'min-w-max'">
        <div
          v-for="ln in lines"
          :key="ln.num"
          class="flex px-3"
          :class="{
            'bg-[#4FBC8D]/[0.09]': ln.kind === 'add',
            'bg-[#E56B6F]/[0.10]': ln.kind === 'del',
            'bg-[#8B7CF6]/[0.06]': ln.kind === 'meta',
            'hover:bg-white/[0.02]': ln.kind === 'normal',
          }"
        >
          <span class="w-9 shrink-0 pr-3 text-right select-none text-[11px] tabular-nums text-[#4A4A55] border-r border-white/[0.05] mr-3">
            {{ ln.num }}
          </span>
          <span
            class="text-[#D4D4DC] min-w-0"
            :class="wrap ? 'whitespace-pre-wrap break-all flex-1' : 'whitespace-pre'"
            v-html="ln.html"
          />
        </div>
      </div>
    </div>
  </div>
</template>
