<script setup lang="ts">
import { computed, ref } from 'vue';
import InterviewBrand from './InterviewBrand.vue';
import type { InterviewCallBridge } from '../workbench';

const props = defineProps<{ call?: InterviewCallBridge | null; seconds: number; terminal?: boolean }>();
const captions = ref(true);
const recent = ref(false);
const labels = {
  idle: '等待通话',
  connecting: '正在接通',
  connected: '通话进行中',
  reconnecting: '正在重连',
  ended: '通话已结束',
};
const status = computed(() => (props.call ? labels[props.call.status] : '未连接语音'));
const time = computed(() =>
  [Math.floor(props.seconds / 60), props.seconds % 60].map((n) => String(n).padStart(2, '0')).join(':'),
);
</script>

<template>
  <section class="call-bar" aria-label="面试通话">
    <div class="call-row">
      <div class="call-status">
        <InterviewBrand section="面试实战" />
        <span class="call-dot" :class="{ muted: call?.muted, offline: !call?.active }" :title="status" />
        <span>{{ terminal ? '实战已结束' : call?.status === 'connected' ? '通话中 · 口述会带回面试草稿' : '提交后回到原题' }}</span>
        <small v-if="call?.active && call.status !== 'connected'">{{ status }}</small>
      </div>
      <div class="call-actions">
        <span v-if="!terminal" class="call-timer mono" :class="seconds <= 15 ? 'urgent' : seconds <= 60 ? 'warn' : ''"
          >建议剩余 {{ time }}</span
        >
        <template v-if="call?.active"
          ><button
            class="btn btn-sm"
            :disabled="!call?.active"
            :aria-pressed="call?.muted"
            @click="call?.toggleMute()"
          >
            {{ call?.muted ? '已静音' : '静音' }}
          </button>
          <button class="btn btn-sm" :aria-expanded="captions" @click="captions = !captions">
            {{ captions ? '收起字幕' : '展开字幕' }}
          </button>
          <button
            class="btn btn-sm"
            :class="{ 'is-active': recent }"
            :aria-expanded="recent"
            @click="recent = !recent"
          >
            最近几句 ({{ call?.recentUtterances.length || 0 }})
          </button>
        </template>
      </div>
    </div>
    <div v-if="call?.active" class="fold" :class="{ open: captions }" :aria-hidden="!captions">
      <div>
        <div class="caption-line">
          {{
            call?.latestInterviewerUtterance ? '面试官：' + call.latestInterviewerUtterance.text : '暂无面试官字幕'
          }}
          <p v-if="call?.candidateDraft" class="candidate-note">
            <strong>我的口述</strong> · {{ call.candidateDraft }}
          </p>
        </div>
      </div>
    </div>
    <div v-if="call?.active" class="fold" :class="{ open: recent }" :aria-hidden="!recent">
      <div>
        <ul class="recent-turns">
          <li v-for="line in call?.recentUtterances" :key="line.id">
            <strong>{{ line.speaker === 'candidate' ? '我' : '面试官' }}：</strong>{{ line.text }}
          </li>
          <li v-if="!call?.recentUtterances.length">暂无对话</li>
        </ul>
      </div>
    </div>
  </section>
</template>

<style scoped>
.candidate-note {
  margin: 4px 0 0;
  color: var(--text-2);
  font-weight: 400;
  overflow: auto;
  max-height: 4.5em;
  overflow-wrap: anywhere;
}
.candidate-note strong {
  color: var(--accent);
}
</style>
