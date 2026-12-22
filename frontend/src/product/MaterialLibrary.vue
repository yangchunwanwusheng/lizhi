<script setup lang="ts">
import { computed, ref } from 'vue'
import { FileText, ShieldCheck } from 'lucide-vue-next'
import { api, type PrepMaterial } from '../api'
import { errText } from './model'

const props = defineProps<{ mission: string; ids: string[]; blocked: boolean; dirty: boolean }>()
const emit = defineEmits<{ withdraw: [id: string] }>()
const all = ref<PrepMaterial[]>([])
const shown = computed(() => all.value.filter(item => props.ids.includes(item.id)))
const pending = ref<PrepMaterial>()
const failure = ref('')
const loading = ref(false)
const dialog = ref<HTMLDialogElement>()
const category = { resume: '简历', project: '项目', jd: '招聘原文', company: '企业背景', other: '补充材料' }
let serial = 0
async function refresh(event: Event) {
  const token = ++serial
  all.value = []
  failure.value = ''
  if (!(event.target as HTMLDetailsElement).open) {
    loading.value = false
    return
  }
  loading.value = true
  try {
    const pack = await api.getPreparation(props.mission)
    if (token === serial) all.value = pack.materials
  } catch (e) {
    if (token === serial) failure.value = errText(e)
  } finally {
    if (token === serial) loading.value = false
  }
}
function confirm(file: PrepMaterial) {
  pending.value = file
  dialog.value?.showModal()
}
function withdraw() {
  const file = pending.value
  dialog.value?.close()
  if (file && !props.blocked) emit('withdraw', file.id)
}
</script>
<template>
  <details class="lz-card file-list" @toggle.self="refresh">
    <summary><FileText aria-hidden="true" /> 核对原文件 · {{ ids.length }}份</summary>
    <p v-if="loading" role="status">正在读取档案来源…</p>
    <p v-else-if="failure" role="alert">{{ failure }} 请收起后重新展开。</p>
    <p v-else-if="shown.length !== ids.length" role="status">部分文件已撤回，请重新打开这个投递。</p>
    <article v-for="item in shown" :key="item.id">
      <div class="lz-split">
        <strong>{{ item.name }}</strong>
        <button class="lz-link" :disabled="blocked" @click="confirm(item)">撤回文件</button>
      </div>
      <small>{{ category[item.category] }} · {{ item.text.length }}字 · 指纹 {{ item.sha256?.slice(0, 10) }}</small>
      <p v-for="warning in item.warnings" class="lz-note">{{ warning }}</p>
      <details><summary>查看提取原文</summary><pre tabindex="0">{{ item.text }}</pre></details>
    </article>
    <dialog ref="dialog" aria-labelledby="withdraw-title" @close="pending = undefined">
      <ShieldCheck aria-hidden="true" />
      <h2 id="withdraw-title">撤回「{{ pending?.name }}」？</h2>
      <p>将删除该文件，以及引用它的档案版本、复用档案、关联扫描、面试和教练记录。本投递的作业历史也会清除，正在读取的仓库将停止。</p>
      <p v-if="dirty">当前页面尚未保存的编辑也会清除。</p>
      <p>其他原文件会保留。删除无法撤销，也不能收回已经导出的文件或已发出的云请求。</p>
      <div class="lz-row">
        <button class="lz-secondary" autofocus @click="dialog?.close()">保留文件</button>
        <button class="lz-primary" @click="withdraw">确认撤回</button>
      </div>
    </dialog>
  </details>
</template>
<style scoped>
.file-list { margin:0 0 14px; overflow-wrap:anywhere; }
summary svg { display:inline-block; width:18px; height:18px; margin:0 6px; vertical-align:-4px; }
article { padding:12px 0; border-top:1px solid var(--line); }
article small { color:var(--sub); }
pre { max-height:16rem; overflow:auto; white-space:pre-wrap; line-height:1.65; }
dialog { margin:auto; width:min(450px,92vw); padding:24px; border-radius:22px; color:var(--ink); border:1px solid var(--line); }
dialog::backdrop { background:rgb(27 31 47 / .36); }
dialog h2 { font-size:1.15rem; }
dialog p { line-height:1.7; margin-block:12px; }
dialog .lz-row { justify-content:flex-end; }
</style>
