<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ClipboardCheck, Loader2, Plus, RefreshCw } from 'lucide-vue-next'
import {
  api,
  HttpError,
  type MaterialCategory,
  type PrepMaterial,
  type PrepRole,
  type PreparationPack,
} from '../api'
import PrepMaterials from './PrepMaterials.vue'
import PrepRequirements from './PrepRequirements.vue'

const props = defineProps<{
  missionId: string
}>()

const emit = defineEmits<{
  (e: 'mission-changed', missionId: string): void
  (e: 'navigate', tab: string): void
}>()

const pack = ref<PreparationPack | null>(null)
const loading = ref(false)
const busy = ref(false)
const errorMsg = ref('')
let readId = 0

async function loadPack() {
  const current = ++readId
  const missionId = props.missionId
  errorMsg.value = ''
  // 刷新不清空现有内容：清空会卸载材料区组件，丢失仓库地址输入框这些本地状态；
  // 只在还没有内容时显示整页“正在读取”。切任务时由监听器先清空再加载。
  loading.value = Boolean(missionId) && !pack.value
  if (!missionId) {
    pack.value = null
    loading.value = false
    return
  }
  try {
    const result = await api.getPreparation(missionId)
    if (current === readId) pack.value = result
  } catch (err: any) {
    if (current === readId) {
      errorMsg.value = err?.message || '无法读取本场材料'
      // 网络抖动不能让轮询就此停止：还有进行中的读取就继续等下一轮。
      armPolling()
    }
  } finally {
    if (current === readId) loading.value = false
  }
}

onMounted(() => {
  void loadPack()
  void loadMissionOptions()
})
watch(() => props.missionId, () => {
  pack.value = null
  errorMsg.value = ''
  void loadPack()
  void loadMissionOptions()
})

const editable = computed(() => pack.value?.mission.status === 'active')

// 所有修改都走这里：同一时间只提交一个，结果直接替换页面上的交接包。
async function mutate(action: () => Promise<PreparationPack>) {
  if (busy.value) return
  busy.value = true
  errorMsg.value = ''
  try {
    pack.value = await action()
  } catch (err: any) {
    errorMsg.value = err?.message || '保存失败，请重试'
  } finally {
    busy.value = false
  }
}

const newRequestId = () => crypto.randomUUID().replace(/-/g, '')

// 与后端材料大小上限一致：超限时在本地就拒绝，不再发请求。
const PREP_MAX_BYTES = 20 * 1024 * 1024

function upload(file: Blob, filename: string, category: MaterialCategory) {
  if (file.size > PREP_MAX_BYTES) {
    errorMsg.value = `「${filename}」有 ${(file.size / 1024 / 1024).toFixed(1)} MB，超过 20 MB 上限。请压缩后重试，或改用“粘贴文字”直接粘贴内容。`
    return
  }
  void mutate(() =>
    api.uploadPrepMaterial(props.missionId, file, filename, category, newRequestId()).catch((err: unknown) => {
      // 大小预检已挡住绝大多数；这里兜住仍走到网络层的 413 与连接失败——
      // 服务端拒绝超大请求时会提前断开连接，浏览器把它报成网络错误而不是 413。
      if (err instanceof HttpError && err.status === 413) throw new Error('文件太大，请上传不超过 20 MB 的文件')
      throw err
    }),
  )
}

function setMaterialRepo(material: PrepMaterial, url: string) {
  void mutate(() =>
    api
      .setMaterialRepo(props.missionId, material.id, url, newRequestId())
      .then(() => api.getPreparation(props.missionId)),
  )
}

function readMaterialRepo(material: PrepMaterial) {
  const url = material.repo_url
  if (!url) return
  void mutate(() =>
    api
      .missionCommand(props.missionId, {
        request_id: newRequestId(),
        action: 'repository',
        payload: { url, claim_ids: [material.id], source_kind: 'user_project' },
      })
      .then(() => api.getPreparation(props.missionId)),
  )
}

function confirmSource(sourceId: string) {
  void mutate(() =>
    api.confirmSource(props.missionId, sourceId, newRequestId()).then(() => api.getPreparation(props.missionId)),
  )
}

function deleteMaterial(material: PrepMaterial) {
  if (!window.confirm(`删除「${material.name}」？引用它的档案版本（含复用目标）、面试和教练记录，以及相关代码位置和本任务的全部作业历史都会删除，无法恢复。`)) return
  void mutate(() =>
    api
      .missionCommand(props.missionId, { request_id: newRequestId(), action: 'delete_record', payload: { record_id: material.id } })
      .then(() => api.getPreparation(props.missionId)),
  )
}

function confirmMaterials() {
  void mutate(() => api.confirmPreparation(props.missionId, newRequestId()))
}

const confirmationLabel = computed(() => {
  const confirmed = pack.value?.confirmed
  if (!confirmed) return { text: '尚未确认本场材料', tone: '#556074' }
  if (confirmed.current) return { text: `已确认 · 材料版本 ${confirmed.revision}`, tone: '#14805c' }
  return { text: '确认之后又改过材料，请重新确认', tone: '#a16207' }
})

// 读取仓库是后台作业：交接包里还有进行中的读取时，每 2 秒刷新一次直到结束。
let pollTimer: ReturnType<typeof setTimeout> | null = null
function stopPolling() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}
function armPolling() {
  stopPolling()
  if (!pack.value?.repository_reads.some((read) => read.status === 'pending' || read.status === 'running')) return
  const missionId = props.missionId
  pollTimer = setTimeout(() => {
    pollTimer = null
    if (props.missionId === missionId) void loadPack()
  }, 2000)
}
watch(() => pack.value?.repository_reads, () => armPolling())
onUnmounted(stopPolling)

const roles = ref<PrepRole[]>([])
const missions = ref<{ id: string; title: string; role: string }[]>([])
const newTitle = ref('')
const newRoleId = ref('agent-app-dev')

async function loadMissionOptions() {
  try {
    const [catalog, list] = await Promise.all([api.listRoles(), api.listMissions()])
    roles.value = catalog.roles
    missions.value = list
  } catch {
    // 读不到岗位目录或任务列表时保留上一次的选项，不影响当前任务的材料编辑。
  }
}

const openRoles = computed(() => roles.value.filter((role) => role.content_ready && ['preview', 'available'].includes(role.status)))

async function createMission() {
  if (busy.value || !newRoleId.value) return
  busy.value = true
  errorMsg.value = ''
  try {
    const role = roles.value.find((item) => item.role_id === newRoleId.value)
    const created = await api.createMission({
      title: newTitle.value.trim() || `面试准备 · ${role?.title ?? ''}`,
      role_id: newRoleId.value,
      daily_minutes: 45,
      mode: 'training',
    })
    newTitle.value = ''
    emit('mission-changed', created.id)
  } catch (err: any) {
    errorMsg.value = err?.message || '新建失败，请重试'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="px-5 py-5 lg:px-8">
    <div class="max-w-[1160px] mx-auto space-y-5">
      <header class="flex flex-wrap items-end justify-between gap-4 pb-4 border-b border-[#e8eaf0]">
        <div class="space-y-1">
          <h1 class="text-[18px] font-semibold tracking-tight text-[#1e2433]">面试准备</h1>
          <p class="text-[12.5px] text-[#6b7484]">把简历、项目文档和岗位要求整理成本场材料，项目材料可以关联自己的公开仓库。</p>
        </div>
        <div class="flex flex-wrap items-center gap-3">
          <span v-if="pack" class="inline-flex items-center gap-1.5 text-[11.5px]" :style="{ color: confirmationLabel.tone }">
            <ClipboardCheck class="h-3.5 w-3.5" />
            <span>{{ confirmationLabel.text }}</span>
          </span>
          <button type="button" class="inline-flex items-center gap-1.5 rounded-md btn-secondary px-2.5 py-1.5 text-xs disabled:opacity-50 cursor-pointer" :disabled="loading" @click="loadPack">
            <Loader2 v-if="loading" class="h-3.5 w-3.5 animate-spin" />
            <RefreshCw v-else class="h-3.5 w-3.5" />
            <span>刷新</span>
          </button>
          <button
            type="button"
            :disabled="busy || !editable || !pack || !!pack.confirmed?.current"
            class="rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium disabled:opacity-50 cursor-pointer"
            @click="confirmMaterials"
          >
            确认本场材料
          </button>
        </div>
      </header>

      <p v-if="errorMsg" role="alert" class="border-l-2 border-[#c93a3f] bg-[#c93a3f]/[0.08] px-4 py-2.5 text-xs text-[#c93a3f]">{{ errorMsg }}</p>

      <section class="rounded-md border border-[#e8eaf0] bg-[#ffffff]/60 px-4 py-3 space-y-3">
        <div class="flex flex-wrap items-center justify-between gap-3 text-[12px]">
          <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span v-if="loading" class="text-[#556074]">正在读取本场材料…</span>
            <template v-else-if="pack">
              <span class="font-medium text-[#1e2433]">{{ pack.mission.title }}</span>
              <span class="text-[#98a0ae]">·</span>
              <span class="text-[#556074]">岗位：{{ pack.role?.title ?? pack.role_text }}</span>
              <span class="text-[#98a0ae]">·</span>
              <span class="text-[#6b7484]">材料版本 {{ pack.mission.material_revision }}</span>
              <span v-if="!editable" class="text-[#a16207]">（任务已暂停或结束，材料只读）</span>
            </template>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <label class="inline-flex items-center gap-1.5 text-[#556074]">
              <span>切换任务</span>
              <select
                aria-label="切换任务"
                class="rounded border border-[#d9dde5] bg-[#f7f8fa] px-2 py-1 text-[11.5px] text-[#1e2433] disabled:opacity-50"
                :value="missionId"
                :disabled="busy"
                @change="emit('mission-changed', ($event.target as HTMLSelectElement).value)"
              >
                <option v-for="item in missions" :key="item.id" :value="item.id">{{ item.title }}</option>
              </select>
            </label>
          </div>
        </div>

        <form class="flex flex-wrap items-end gap-2 border-t border-[#e8eaf0] pt-3" @submit.prevent="createMission">
          <label class="space-y-1 text-[11.5px] text-[#556074]">
            <span>新一场的名称</span>
            <input v-model="newTitle" maxlength="120" placeholder="例如：某公司 Agent 应用开发岗" class="block w-64 rounded border border-[#d9dde5] bg-[#f7f8fa] px-2 py-1 text-[#1e2433] placeholder-[#a0a7b4]" />
          </label>
          <label class="space-y-1 text-[11.5px] text-[#556074]">
            <span>意向岗位</span>
            <select v-model="newRoleId" aria-label="意向岗位" class="block rounded border border-[#d9dde5] bg-[#f7f8fa] px-2 py-1 text-[#1e2433]">
              <option v-for="role in roles" :key="role.role_id" :value="role.role_id" :disabled="!openRoles.includes(role)">
                {{ role.title }}{{ openRoles.includes(role) ? '' : '（尚未开放）' }}
              </option>
            </select>
          </label>
          <button type="submit" :disabled="busy || !openRoles.length" class="inline-flex items-center gap-1 rounded-md btn-secondary px-2.5 py-1.5 text-[11.5px] disabled:opacity-50 cursor-pointer">
            <Plus class="h-3.5 w-3.5 text-[#6c5ce7]" />
            <span>新建一场</span>
          </button>
          <p class="basis-full text-[11px] text-[#98a0ae]">岗位在新建后不能更换；要换岗位请新建一场。招聘说明和公司资料在下方按类别上传。</p>
        </form>
      </section>

      <template v-if="pack">
        <PrepMaterials
          :materials="pack.materials"
          :reads="pack.repository_reads"
          :busy="busy"
          :editable="editable"
          @upload="upload"
          @delete="deleteMaterial"
          @set-repo="setMaterialRepo"
          @read-repo="readMaterialRepo"
          @confirm-source="confirmSource"
        />

        <PrepRequirements
          class="block pt-2"
          :requirements="pack.requirements"
          :omitted="pack.omitted"
          :vocabulary-source="pack.vocabulary.source"
        />
      </template>

      <section v-else-if="!loading && !errorMsg" class="rounded-md border border-dashed border-[#e0e3ea] px-4 py-10 text-center">
        <p class="text-[13px] text-[#556074]">还没有面试任务。</p>
        <button type="button" class="mt-2 rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium cursor-pointer" @click="emit('navigate', 'prepare')">
          新建一场
        </button>
      </section>
    </div>
  </div>
</template>
