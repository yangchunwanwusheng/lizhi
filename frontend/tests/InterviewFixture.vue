<script setup lang="ts">
import { inject, onMounted, onUnmounted, reactive } from 'vue'
import { interviewWorkbenchKey, type InterviewCallBridge } from '../src/workbench'
import Interview from '../src/components/CounterfactualView.vue?real'

const props = defineProps<{ session: { session_id: string } }>()
const workbench = inject(interviewWorkbenchKey)!
const line = { id: 't1', text: '请检查边界', speaker: 'interviewer' as const, timestamp: '12:00' }
const bridge = reactive<InterviewCallBridge>({
  active: true,
  status: 'connected',
  muted: false,
  latestInterviewerUtterance: line,
  recentUtterances: [line],
  toggleMute() {
    this.muted = !this.muted
  },
})
onMounted(() => workbench.setCallBridge(props.session.session_id, bridge))
onUnmounted(() => workbench.setCallBridge(props.session.session_id, null))
</script>

<template>
  <Interview :session="session">
    <template #workbench-challenges><slot name="workbench-challenges" /></template>
  </Interview>
</template>
