<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ClipboardPaste, FileText, RefreshCw, Trash2, Upload } from 'lucide-vue-next'
import type { MaterialCategory, PrepMaterial, PrepRepositoryRead } from '../api'
import { materialCategoryLabel } from '../i18n'

const props = defineProps<{
  materials: PrepMaterial[]
  reads: PrepRepositoryRead[]
  busy: boolean
  editable: boolean
}>()

const emit = defineEmits<{
  (e: 'upload', file: Blob, filename: string, category: MaterialCategory): void
  (e: 'delete', material: PrepMaterial): void
  (e: 'set-repo', material: PrepMaterial, url: string): void
  (e: 'read-repo', material: PrepMaterial): void
  (e: 'confirm-source', sourceId: string): void
}>()

const CATEGORIES: MaterialCategory[] = ['resume', 'project', 'jd', 'company']
const category = ref<MaterialCategory>('resume')
const pasting = ref(false)
const pastedText = ref('')
// 项目材料登记仓库时未保存的草稿（按材料编号记），保存成功后清空。
const repoDrafts = reactive<Record<string, string>>({})

// 页签就是过滤器：只看当前类别；“其他”（旧接口的补充材料）归入项目材料一起显示。
const visibleMaterials = computed(() =>
  [...props.materials]
    .sort((left, right) => categoryOrder(left.category) - categoryOrder(right.category))
    .filter((material) =>
      material.category === 'other' ? category.value === 'project' : material.category === category.value,
    ),
)

// 各类别已保存的材料数量，显示在页签上，存没存一眼可见。
const categoryCounts = computed(() => {
  const counts: Partial<Record<MaterialCategory, number>> = {}
  props.materials.forEach((material) => {
    const key = (material.category === 'other' ? 'project' : material.category) as MaterialCategory
    counts[key] = (counts[key] ?? 0) + 1
  })
  return counts
})

// 空状态按类别给出下一步指引。
const emptyHint = computed(() => {
  const hints: Record<MaterialCategory, string> = {
    resume: '上传或粘贴简历。简历是原料，面试官和复盘会看到你上传的完整内容。',
    project: '上传项目文档或粘贴文字；项目材料可以登记公开仓库，让系统检索代码位置。',
    jd: '粘贴或上传招聘说明后，这里会逐行对照岗位要求。',
    company: '上传公司资料作为背景参考。',
  }
  return hints[category.value]
})

function categoryOrder(value: string) {
  const index = CATEGORIES.indexOf(value as MaterialCategory)
  return index === -1 ? CATEGORIES.length : index
}

function onFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (file) emit('upload', file, file.name, category.value)
  input.value = ''
}

function savePasted() {
  const text = pastedText.value.trim()
  if (!text) return
  emit('upload', new Blob([text], { type: 'text/plain' }), `粘贴的${materialCategoryLabel(category.value)}.md`, category.value)
  pastedText.value = ''
  pasting.value = false
}

function saveRepo(material: PrepMaterial) {
  const url = repoDraft(material).trim()
  if (!url) return
  delete repoDrafts[material.id]
  emit('set-repo', material, url)
}

// 输入框显示已保存的仓库地址；用户开始输入后显示草稿。
function repoDraft(material: PrepMaterial) {
  return repoDrafts[material.id] ?? material.repo_url ?? ''
}

function onRepoInput(material: PrepMaterial, event: Event) {
  repoDrafts[material.id] = (event.target as HTMLInputElement).value
}

// 这份材料的读取状态：进行中/最近一次失败提示/最近一次成功但没命中，都会如实显示。
function readsFor(material: PrepMaterial) {
  return props.reads.filter((read) => read.material_ids.includes(material.id))
}

function readingFor(material: PrepMaterial) {
  return readsFor(material).some((read) => read.status === 'pending' || read.status === 'running')
}

// 只在最近一次读取失败时显示失败提示；之后再读成功，失败就成了历史。
function failedMessageFor(material: PrepMaterial) {
  if (material.evidence_state === 'code') return ''
  const own = readsFor(material)
  const latest = own[own.length - 1]
  return latest && latest.status === 'failed' ? latest.message : ''
}

// 读取成功但来源还没有经过用户确认时，给出确认入口；确认后才能支撑面试结论。
function unconfirmedSourceOf(material: PrepMaterial) {
  if (material.evidence_state !== 'code') return null
  const read = [...readsFor(material)]
    .reverse()
    .find((candidate) => candidate.status === 'success' && candidate.review_status === 'draft' && candidate.source_id)
  return read?.source_id ?? null
}

// 最近一次读取成功但没有命中时，明说“读了但没找到”，不和“从没读过”混为一谈；
// 来源已随材料删除被清除的读取（success 且无来源），如实转述后端的说明。
function noMatchMessageFor(material: PrepMaterial) {
  if (material.evidence.length) return ''
  const own = readsFor(material)
  const latest = own[own.length - 1]
  if (!latest || latest.status !== 'success') return ''
  return latest.source_id ? '读取完成，但在仓库里没找到对应的代码位置。' : latest.message
}
</script>

<template>
  <section class="space-y-3">
    <div>
      <h2 class="text-[14.5px] font-semibold text-[#1e2433]">材料</h2>
      <p class="text-[12px] text-[#6b7484] mt-0.5">支持 PDF、DOCX、Markdown 和 UTF-8 文本，单个文件不超过 20 MB。</p>
    </div>

    <fieldset :disabled="busy || !editable" class="space-y-2.5">
      <div class="flex flex-wrap items-center gap-1 rounded-md border border-[#e8eaf0] bg-[#f4f5f8] p-0.5">
        <button
          v-for="item in CATEGORIES"
          :key="item"
          type="button"
          class="inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-[11.5px] transition cursor-pointer"
          :class="category === item ? 'bg-[#e9ecf1] text-[#1e2433] font-medium' : 'text-[#6e7686] hover:text-[#1e2433]'"
          @click="category = item"
        >
          <span>{{ materialCategoryLabel(item) }}</span>
          <span
            v-if="categoryCounts[item]"
            class="rounded-full px-1.5 text-[10px] tabular-nums"
            :class="category === item ? 'bg-[#6c5ce7]/[0.14] text-[#6c5ce7]' : 'bg-[#e9ecf1] text-[#6e7686]'"
          >
            {{ categoryCounts[item] }}
          </span>
        </button>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <!-- 用 label 原生触发文件选择：不经过脚本，页面脚本异常时也能弹出文件框。 -->
        <label
          class="inline-flex items-center gap-1.5 rounded-md btn-secondary px-2.5 py-1.5 text-[11.5px] cursor-pointer"
          :class="{ 'opacity-50 pointer-events-none': busy || !editable }"
        >
          <Upload class="h-3.5 w-3.5 text-[#6c5ce7]" />
          <span>上传{{ materialCategoryLabel(category) }}</span>
          <input
            type="file"
            accept=".pdf,.docx,.md,.markdown,.txt,.log"
            class="hidden"
            aria-label="选择要上传的材料文件"
            :disabled="busy || !editable"
            @change="onFile"
          />
        </label>
        <button type="button" class="inline-flex items-center gap-1.5 rounded-md btn-secondary px-2.5 py-1.5 text-[11.5px] cursor-pointer" @click="pasting = !pasting">
          <ClipboardPaste class="h-3.5 w-3.5 text-[#556074]" />
          <span>{{ pasting ? '收起粘贴框' : '粘贴文字' }}</span>
        </button>
      </div>

      <div v-if="pasting" class="space-y-2">
        <textarea
          v-model="pastedText"
          rows="5"
          :disabled="busy"
          aria-label="粘贴的材料文字"
          placeholder="把简历或项目说明粘贴到这里，保存后会按行列出，可以逐条加入经历。"
          class="w-full rounded-md border border-[#e8eaf0] bg-[#f7f8fa] px-3 py-2 text-[12.5px] leading-relaxed text-[#1e2433] placeholder-[#a0a7b4] focus:border-[#6c5ce7]/65 focus:outline-none resize-y"
        />
        <button type="button" :disabled="busy || !editable || !pastedText.trim()" class="rounded-md btn-primary px-3 py-1.5 text-[11.5px] font-medium disabled:opacity-50 cursor-pointer" @click="savePasted">
          保存为{{ materialCategoryLabel(category) }}
        </button>
      </div>
    </fieldset>

    <div v-if="!visibleMaterials.length" class="rounded-md border border-dashed border-[#e0e3ea] px-4 py-8 text-center">
      <p class="text-[13px] text-[#556074]">还没有{{ materialCategoryLabel(category) }}。</p>
      <p class="text-[12px] text-[#98a0ae] mt-1">{{ emptyHint }}</p>
    </div>

    <article v-for="material in visibleMaterials" :key="material.id" class="rounded-md border border-[#e8eaf0] bg-[#ffffff]">
      <header class="flex flex-wrap items-center justify-between gap-2 border-b border-[#e8eaf0] px-3.5 py-2.5">
        <div class="flex min-w-0 flex-wrap items-center gap-2 text-[12px]">
          <FileText class="h-3.5 w-3.5 shrink-0 text-[#98a0ae]" />
          <span class="truncate font-medium text-[#1e2433]">{{ material.name }}</span>
          <span class="rounded border border-[#e8eaf0] bg-[#f4f5f8] px-1.5 py-0.5 text-[10.5px] text-[#6e7686]">{{ materialCategoryLabel(material.category) }}</span>
        </div>
        <button
          type="button"
          :disabled="busy || !editable"
          class="inline-flex shrink-0 items-center gap-1 rounded px-2 py-1 text-[11px] text-[#6e7686] hover:bg-[#f1f3f6] hover:text-[#c93a3f] disabled:opacity-50 cursor-pointer"
          @click="emit('delete', material)"
        >
          <Trash2 class="h-3 w-3" />
          <span>删除</span>
        </button>
      </header>

      <p v-for="warning in material.warnings" :key="warning" class="px-3.5 pt-2 text-[11.5px] text-[#a16207]">{{ warning }}</p>

      <p class="max-h-[320px] overflow-y-auto whitespace-pre-wrap px-3.5 py-3 text-[12.5px] leading-relaxed text-[#2a3140]">{{ material.text }}</p>

      <!-- 公开仓库与代码位置：只有项目材料可以登记与读取。 -->
      <div v-if="material.category === 'project'" class="space-y-2 border-t border-[#e8eaf0] px-3.5 py-3">
        <p class="text-[12px] text-[#6b7484]">公开仓库</p>
        <div class="flex flex-wrap items-center gap-2">
          <input
            :value="repoDraft(material)"
            :disabled="busy || !editable"
            aria-label="公开仓库地址"
            placeholder="https://github.com/用户/仓库（GitHub 或 AtomGit 的公开仓库）"
            class="min-w-0 flex-1 rounded border border-[#d9dde5] bg-[#f7f8fa] px-2 py-1 text-[11.5px] text-[#1e2433] placeholder-[#a0a7b4]"
            @input="onRepoInput(material, $event)"
          />
          <button
            type="button"
            :disabled="busy || !editable || !repoDraft(material).trim()"
            class="rounded-md btn-secondary px-2.5 py-1 text-[11px] disabled:opacity-50 cursor-pointer"
            @click="saveRepo(material)"
          >
            {{ material.repo_url ? '更新仓库地址' : '保存仓库地址' }}
          </button>
          <button
            type="button"
            :disabled="busy || !editable || !repoDraft(material).trim() || readingFor(material)"
            class="inline-flex items-center gap-1 rounded-md btn-secondary px-2.5 py-1 text-[11px] disabled:opacity-50 cursor-pointer"
            @click="emit('read-repo', material)"
          >
            <RefreshCw class="h-3 w-3" />
            <span>{{ material.evidence_state === 'code' ? '重新读取' : '读取代码位置' }}</span>
          </button>
        </div>
        <p class="text-[11px] text-[#98a0ae]">
          系统按这份材料在仓库里检索代码位置，只是候选位置，不代表这些代码出自你之手；同一时间只能进行一次读取。
        </p>

        <p v-if="readingFor(material)" class="text-[11.5px] text-[#6c5ce7]">正在读取仓库，可能需要十几秒…</p>
        <template v-else>
          <p v-if="failedMessageFor(material)" class="text-[11.5px] text-[#c93a3f]">{{ failedMessageFor(material) }}</p>
          <div v-for="location in material.evidence" :key="location.id" class="space-y-0.5">
            <p class="text-[11.5px]">
              <a :href="location.url" target="_blank" rel="noreferrer" class="font-mono text-[#1479b8] hover:underline">
                {{ location.path }}
              </a>
              <span class="text-[#98a0ae]">　第 {{ location.line_start }}–{{ location.line_end }} 行 · {{ location.symbol }}</span>
            </p>
            <details>
              <summary class="cursor-pointer text-[#6e7686] hover:text-[#1e2433]">代码摘要</summary>
              <pre class="mt-1 overflow-x-auto whitespace-pre-wrap rounded bg-[#f7f8fa] px-2 py-1.5 font-mono text-[11px] leading-relaxed text-[#2a3140]">{{ location.excerpt }}</pre>
            </details>
          </div>
          <p v-if="noMatchMessageFor(material)" class="text-[11.5px] text-[#556074]">{{ noMatchMessageFor(material) }}</p>
          <p v-else-if="!material.evidence.length && !failedMessageFor(material)" class="text-[11.5px] text-[#98a0ae]">
            还没有代码位置；这份材料目前只有你的自述。
          </p>
          <p v-if="unconfirmedSourceOf(material)" class="text-[11.5px] text-[#a16207]">
            这个仓库还没被确认为你的项目，确认后它的代码位置才能支撑面试结论。
            <button
              type="button"
              :disabled="busy || !editable"
              class="cursor-pointer text-[#14805c] hover:underline disabled:opacity-50"
              @click="emit('confirm-source', unconfirmedSourceOf(material)!)"
            >
              确认这是我的项目仓库
            </button>
          </p>
        </template>
      </div>
    </article>
  </section>
</template>
