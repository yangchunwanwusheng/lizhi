<script setup lang="ts">
import InterviewOrb from './InterviewOrb.vue'
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ArrowDown, ArrowRight, ArrowUp, ChevronDown, Clock3, FileCode2, Loader2,
  Minus, Plus, RotateCcw, SlidersHorizontal, Sparkles, Wand2 } from 'lucide-vue-next'
import { api, type ConfirmedPlan, type InterviewProfile, type PlanPreview, type QuickScanResult,
  type StageChoice, type StudioState, type WorkflowTraceStep } from '../api'
import { isPractice, planDraftKey, projectSchedule, readSchedule, withoutStages } from '../interviewSchedule'

const props = defineProps<{
  mission: StudioState['mission']
  scan: QuickScanResult | null
}>()
const emit = defineEmits<{ confirm: [plan: ConfirmedPlan, titles: string[]]; drill: []; trace: [trace: WorkflowTraceStep[]] }>()
const profile = reactive<InterviewProfile>({
  role: props.mission.role || 'AI/Agent应用开发', company: '', jd: props.mission.jd?.slice(0, 1200) || '',
  contribution: '', goal: '', track: 'full', interviewer: 'technical', style: 'formal', difficulty: 'adaptive',
  experience: 'campus', language: 'zh', use_history: false,
})
const storageKey = planDraftKey(props.mission.id, props.scan?.scan_id)
const canSave = ref(true)
function savedSchedule() {
  try { return readSchedule(sessionStorage.getItem(storageKey), profile) }
  catch { canSave.value = false }
}
const saved = savedSchedule()
if (saved) Object.assign(profile, saved.profile)
const recovered = ref(!!saved)
const useScan = ref(saved?.useScan ?? Boolean(props.scan?.scan_id))
const target = ref(saved?.target ?? 45)
const preview = ref<PlanPreview>()
const selected = ref<StageChoice[]>(saved?.selected ?? [])
const excluded = ref(new Set<string>(saved?.removed))
const prior = ref<{ stages: StageChoice[]; target: number; changed: boolean }>()
const busy = ref<'local' | 'ai'>()
const error = ref('')
const changed = ref(!!saved?.selected.length)
const stale = ref(false)
const showMore = ref(false)
const total = computed(() => selected.value.reduce((sum, s) => sum + (Number(s.minutes) || 0), 0))
const valid = computed(() => profile.role.trim() && selected.value.length && total.value <= 300 &&
  selected.value.every(s => Number.isInteger(s.minutes) && s.minutes > 0))
const options = computed(() => new Map(preview.value?.options.map(s => [s.id, s])))
const other = computed(() => preview.value?.options.filter(o => !selected.value.some(s => s.id === o.id)) ?? [])
const stages = computed(() => selected.value.map(s => ({ ...options.value.get(s.id)!, minutes: s.minutes })))
const practical = computed(() => stages.value.filter(s => isPractice(s.id)))
const quick = computed(() => projectSchedule(selected.value))
const lead = computed(() => stages.value[0])
const recommendation = computed(() => {
  const focus = preview.value?.focus
  if (!focus) return '想让面试官根据材料选择侧重点？'
  return stages.value.some(s=>s.id===focus) ? '已结合你的目标调整重点' : '建议补充「'+options.value.get(focus)?.title+'」，可在下方添加'
})
const limits = [15, 30, 45, 60]
let version = 0
let debounce: ReturnType<typeof setTimeout> | undefined
const materialId = computed(() => useScan.value ? props.scan?.scan_id : undefined)
function request(minutes: number) {
  return { profile: { ...profile }, minutes, scan_id: materialId.value }
}
async function generate(ai = false, reset = true) {
  clearTimeout(debounce)
  const id = ++version
  error.value = ''
  if (!profile.role.trim() || !Number.isInteger(target.value) || target.value < 1 || target.value > 300) {
    error.value = '请填写岗位，面试时长需为1至300分钟的整数。'
    busy.value = undefined
    return
  }
  busy.value = ai ? 'ai' : 'local'
  try {
    const data = await api.planInterview(props.mission.id, request(ai && changed.value ? total.value : target.value), ai)
    if (id !== version) return
    if (data.workflow_trace) emit('trace', data.workflow_trace)
    const previous = selected.value
    preview.value = data
    if (reset && !(ai && changed.value)) {
      selected.value = withoutStages(data.stages, excluded.value).map(s => ({ ...s }))
      changed.value = false
    } else {
      selected.value = previous.filter(s => data.options.some(o => o.id === s.id)).map(s => ({ ...s }))
      changed.value = true
    }
    stale.value = false
  } catch (cause) {
    if (id === version) error.value = cause instanceof Error ? cause.message : '暂时无法读取方案。'
  } finally {
    if (id === version) busy.value = undefined
  }
}
function setTime(minutes: number) {
  prior.value = undefined
  target.value = minutes
  void generate()
}
function quickStart() {
  if (prior.value) {
    selected.value = prior.value.stages
    target.value = prior.value.target
    changed.value = prior.value.changed
    prior.value = undefined
    return
  }
  prior.value = { stages: selected.value, target: target.value, changed: changed.value }
  target.value = 20
  selected.value = quick.value.map(s => ({...s}))
  changed.value = true
}
function onlyOral() {
  prior.value = undefined
  excluded.value = new Set(['code', 'vibe'])
  selected.value = withoutStages(selected.value, excluded.value)
  changed.value = true
}
function resetSchedule() {
  prior.value = undefined
  void generate()
}
function move(index: number, delta: number) {
  const destination = index + delta
  if (destination < 0 || destination >= selected.value.length) return
  prior.value = undefined
  const [item] = selected.value.splice(index, 1)
  selected.value.splice(destination, 0, item)
  changed.value = true
}
function update(item?: StageChoice, index?: number) {
  prior.value = undefined
  if (item) {
    excluded.value.delete(item.id)
    selected.value.push(item)
  } else if (index !== undefined) {
    const [removed] = selected.value.splice(index, 1)
    if (isPractice(removed.id)) excluded.value.add(removed.id)
  }
  changed.value = true
}
function confirm() {
  if (!valid.value || stale.value || busy.value) return
  emit('confirm', { ...request(total.value), proposal_id: preview.value?.proposal_id,
    stages: selected.value.map(s => ({ ...s })) }, stages.value.map(s => s.title))
}
watch([profile, materialId], () => {
  prior.value = undefined
  version++
  stale.value = true
  clearTimeout(debounce)
  debounce = setTimeout(() => void generate(false, !changed.value), 320)
})
watch(() => profile.track, () => { changed.value = false })
watch([profile, useScan, target, selected, excluded], () => {
  if (!preview.value || !valid.value) return
  try {
    sessionStorage.setItem(storageKey, JSON.stringify({
      profile, useScan: useScan.value, target: target.value, selected: selected.value, removed: [...excluded.value],
    }))
    canSave.value = true
  } catch { canSave.value = false }
}, {deep:true})
onMounted(() => void generate(false, !changed.value))
onBeforeUnmount(() => { version++; clearTimeout(debounce) })
</script>

<template>
  <div class="plan-page">
    <div class="plan-wrap">
      <header class="plan-top">
        <div class="plan-intro">
          <InterviewOrb/>
          <div><h1>定制模拟面试</h1><p>先安排面试环节，下一步选择文字、语音或视频。</p></div>
        </div>
        <ol aria-label="准备进度"><li aria-current="step"><span>1</span>面试方案</li><li><span>2</span>方式与设备</li><li><span>3</span>正式开始</li></ol>
      </header>
      <div v-if="preview && lead" class="opening-bar">
        <details class="first-question">
          <summary><span>首问 · {{lead.title}}</span><ChevronDown/><small>{{practical.length ? '实战可拒绝' : '全程口答'}}</small></summary>
          <p>{{lead.opening.replace(/`([^`\n]+)`/g, '$1')}}</p>
        </details>
        <div class="plan-shortcuts">
          <button v-if="options.has('project')" :disabled="!!busy || stale" @click="quickStart">
            <component :is="prior ? RotateCcw : Clock3"/>{{prior ? '撤销快练' : '20分钟项目快练'}}
          </button>
          <button v-if="practical.length && practical.length < stages.length" :disabled="!!busy || stale || !valid" @click="onlyOral">改为全程口答</button>
        </div>
      </div>
      <p v-if="!canSave" class="restore-note" role="status">当前浏览器无法暂存方案，请勿刷新。</p>
      <p v-else-if="recovered && preview" class="restore-note" role="status">已恢复本页的偏好与环节。<template v-if="preview.ai_available">若要重新分析材料，请点智能推荐。</template><button @click="recovered=false">知道了</button></p>
      <div class="plan-grid">
        <section class="sheet preferences" aria-labelledby="pref-title">
          <div class="plan-title"><h2 id="pref-title"><SlidersHorizontal/>面试偏好</h2></div>
          <div class="preference-fields">
            <label>目标岗位<input v-model="profile.role" maxlength="80" placeholder="如AI应用开发工程师"/></label>
            <div class="pair">
              <label>面试类型<select v-model="profile.track">
                <option value="full">完整模拟</option><option value="technical">技术专项</option>
                <option value="defense">项目答辩</option><option value="hr">综合素质</option><option value="rounds">多轮招聘</option>
              </select></label>
              <label>工作经验<select v-model="profile.experience"><option value="campus">在校或应届</option><option value="junior">初入职场</option><option value="senior">有主导经验</option></select></label>
            </div>
            <label>希望重点练习<input v-model="profile.goal" maxlength="300" placeholder="如讲清项目贡献、应对技术质疑"/></label>
            <div v-if="scan?.scan_id" class="material-use">
              <label><input type="checkbox" v-model="useScan" /><FileCode2/>使用{{ scan.evidence_origin === 'example' ? '示例项目' : '项目材料' }}</label>
              <p>{{ scan.repository }} <small>{{ (scan.source_file_sha256 || scan.commit)?.slice(0, 8) }}</small></p>
              <p v-if="useScan && preview?.material.claim" class="claim">{{ preview.material.claim }}</p>
            </div>
            <label v-if="!scan || !useScan">你的经历与职责<textarea rows="2" v-model="profile.contribution" maxlength="800" placeholder="可选。没有源码也可以进行岗位面试。"/></label>
            <details>
              <summary>目标企业与岗位要求<ChevronDown/></summary>
              <label>目标企业<input v-model="profile.company" maxlength="80" placeholder="选填"/></label>
              <label>招聘要求<textarea v-model="profile.jd" maxlength="1200" rows="3" placeholder="粘贴最关心的岗位要求"/></label>
              <label v-if="scan && useScan">本场确认的个人贡献<textarea v-model="profile.contribution" maxlength="800" rows="2" placeholder="填写后优先采用，不改动原始材料"/></label>
              <label class="history"><input type="checkbox" v-model="profile.use_history"/>引用本任务上次面试的待核实项</label>
              <p v-if="profile.use_history">{{ preview?.material.previous?.gap || '上次没有可引用的待核实项。' }}</p>
            </details>
            <details>
              <summary>面试官与交流方式<ChevronDown/></summary>
              <div class="pair">
                <label>面试官<select v-model="profile.interviewer" :disabled="profile.track === 'rounds'">
                  <option value="technical">技术面试官</option><option value="lead">技术负责人</option>
                  <option value="hr">招聘经理</option><option value="panel">多角色轮流</option>
                </select></label>
                <label>难度<select v-model="profile.difficulty"><option value="adaptive">自适应</option><option value="basic">基础</option><option value="advanced">进阶</option></select></label>
                <label>交流风格<select v-model="profile.style"><option value="formal">正式面试</option><option value="coaching">辅导练习</option><option value="pressure">压力面试</option></select></label>
                <label>口头提问语言<select v-model="profile.language"><option value="zh">中文</option><option value="mixed">中英混合</option><option value="en">英文</option></select></label>
              </div>
              <p v-if="profile.track === 'rounds'">多轮招聘按阶段轮换技术面试官、技术负责人和招聘经理。</p>
              <p v-if="profile.language !== 'zh'">源码题保留原始题面。语音识别使用中文模型，英文回答建议用文字。</p>
              <p v-if="profile.style === 'pressure'">面试官会质疑你的论据。可随时暂停或结束。</p>
            </details>
          </div>
        </section>
        <section class="sheet schedule" aria-labelledby="agenda-title">
          <div class="plan-title"><h2 id="agenda-title"><Clock3/>本场安排</h2>
            <div class="durations" role="group" aria-label="按时长重新安排">
              <button v-for="m in limits" :key="m" :disabled="!!busy" :aria-pressed="!changed && target === m" @click="setTime(m)">{{ m }}分</button>
              <label><input aria-label="自定义分钟数" type="number" v-model.number="target" min="1" max="300" @change="setTime(target)"/>分</label>
            </div>
          </div>
          <div v-if="preview?.ai_available" class="intelligent">
            <span><Sparkles/>{{recommendation}}</span>
            <button :disabled="!!busy || stale || !valid" @click="generate(true)"><Loader2 v-if="busy === 'ai'" class="animate-spin"/><Wand2 v-else/>{{ busy === 'ai' ? '正在分析' : '智能推荐' }}</button>
          </div>
          <p v-if="error" role="alert" class="issue">{{ error }} <button @click="generate(false, !changed)">重新加载</button></p>
          <p v-if="!preview && busy" class="loading" role="status">正在匹配岗位与项目…</p>
          <ol v-if="preview" class="stage-list" aria-label="已选环节">
            <li v-for="(s,i) in stages" :key="s.id" :class="{ focus: preview.focus === s.id }">
              <span class="order">{{ String(i + 1).padStart(2,'0') }}</span>
              <div class="info">
                <strong>{{s.title}}</strong><small v-if="preview.focus === s.id">本场重点</small><small v-else-if="s.round">{{s.round}}</small>
                <p>{{s.reason}}</p>
                <details v-if="preview.focus===s.id" class="opening"><summary>预览开场问题</summary><p>{{s.opening}}</p></details>
              </div>
              <label class="minutes"><input :aria-label="s.title + '时长'" type="number" min="1" max="300" v-model.number="selected[i].minutes" @input="changed = true;prior=undefined"/>分钟</label>
              <div class="stage-actions">
                <button :aria-label="'上移' + s.title" :disabled="!i" @click="move(i,-1)"><ArrowUp/></button>
                <button :aria-label="'下移' + s.title" :disabled="i === selected.length-1" @click="move(i,1)"><ArrowDown/></button>
                <button :aria-label="'移除' + s.title" @click="update(undefined,i)"><Minus/></button>
              </div>
            </li>
          </ol>
          <div v-if="preview" class="additional">
            <button v-if="other.length" :aria-expanded="showMore" @click="showMore = !showMore"><Plus/>添加环节 · {{other.length}}</button>
            <button class="reset" @click="resetSchedule" :disabled="!!busy"><RotateCcw/>恢复推荐</button>
            <div v-if="showMore && other.length" class="options">
              <button v-for="s in other" :key="s.id" @click="update({id:s.id,minutes:5})"><Plus/>{{s.title}}</button>
            </div>
          </div>
          <p v-if="preview && !preview.ai_available" class="notice">当前为本地练习，口头环节按提纲提问，不进行模型评审。</p>
          <p v-else class="notice">智能推荐与面试可能将所选材料、岗位信息和回答发给配置的模型服务。请使用脱敏资料。</p>
        </section>
      </div>
    </div>
    <footer class="plan-foot">
      <div>
        <button v-if="scan?.counterfactual_probes.length" class="drill" @click="emit('drill')">只做源码专项</button>
        <span v-if="valid"><b>{{selected.length}}</b>个环节<span class="dot">·</span>预计<b>{{total}}</b>分钟</span>
        <span v-else-if="preview" class="text-warning">至少选1个环节，每项为正整数，总计不超过300分钟。</span>
        <button class="btn-primary" :disabled="!!busy || !valid || stale" @click="confirm">确认方案<ArrowRight/></button>
      </div>
    </footer>
  </div>
</template>
<style src="./interviewPlan.css" scoped></style>
