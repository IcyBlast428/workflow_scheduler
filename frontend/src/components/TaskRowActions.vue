<template>
  <div class="row-actions task-actions">
    <button v-if="row.pending" class="btn view-execution" type="button" @click="$emit('execution', row)">
      查看执行
    </button>
    <button v-else-if="canRun" class="btn run-once" type="button" :disabled="disabled" :title="callTaskTitle(row)" @click="$emit('call', row)">
      <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
        <path d="M4 2.8v10.4L13 8Z" stroke="currentColor" fill="none" stroke-width="1.6" stroke-linejoin="round" />
      </svg>
      手动执行
    </button>

    <button v-if="!grid" class="btn history-link" type="button"
      :aria-label="`查看任务 ${row.id} 近 7 天执行记录`" title="近 7 天执行记录" @click="$emit('history', row)">
      <svg viewBox="0 0 20 20" aria-hidden="true">
        <path d="M3 7a7.5 7.5 0 1 1 0 6M3 3v4h4M10 6v4l3 2" />
      </svg>
    </button>
    <ActionMenu>
      <button v-if="grid" class="btn" type="button" @click="$emit('history', row)">近 7 天执行记录</button>
      <button v-if="canRun && row.pending" class="btn" type="button" :disabled="disabled" @click="$emit('call', row)">
        手动执行
      </button>
      <button v-if="canOperate && canSchedule && row.schedule_configured && row.state !== 'true' && row.state !== 'invalid'"
        class="btn" type="button" :disabled="disabled" @click="$emit('action', row, 'start')">
        启用调度
      </button>
      <button v-if="canOperate && canSchedule && row.state === 'true'" class="btn" type="button" :disabled="disabled" @click="$emit('pause', row)">
        暂停调度
      </button>
      <button v-if="canSchedule" class="btn" type="button" :disabled="disabled" @click="$emit('schedule', row)">配置</button>
      <button v-if="canOperate && canSchedule && row.state !== 'invalid'" class="btn" type="button" :disabled="disabled" @click="$emit('action', row, 'refresh')">
        {{ pendingAction === 'refresh' ? '刷新中…' : '刷新' }}
      </button>
      <button v-if="canSchedule && row.pending" class="btn danger" type="button" :disabled="disabled" @click="$emit('action', row, 'kill')">
        强停
      </button>
      <button
        class="btn favorite-button"
        type="button"
        :class="{ 'is-favorite': favorite }"
        :aria-pressed="favorite"
        :disabled="busy"
        :aria-label="`${favorite ? '取消收藏' : '收藏'}任务 ${row.id}`"
        @click="$emit('favorite', row.id)"
      >
        <span aria-hidden="true">{{ favorite ? '★' : '☆' }}</span>
        {{ favorite ? '已收藏' : '收藏' }}
      </button>
    </ActionMenu>
  </div>
</template>

<script setup>
import { computed } from 'vue';
import ActionMenu from './ActionMenu.vue';
import { callTaskTitle, canTrigger } from '../executionLabels';

const props = defineProps({
  row: { type: Object, required: true },
  canOperate: Boolean,
  canManage: Boolean,
  busy: Boolean,
  grid: Boolean,
  pendingAction: [Boolean, String],
  favorite: Boolean,
});
defineEmits(['action', 'pause', 'call', 'schedule', 'favorite', 'execution', 'history']);

const permitted = capability => props.canManage || props.row.permissions?.includes(capability);
const canSchedule = computed(() => permitted('schedule'));
const canRun = computed(() => props.canOperate && permitted('run') && canTrigger(props.row));
const disabled = computed(() => props.busy || Boolean(props.pendingAction));
</script>

<style scoped>
.task-actions > .btn.history-link {
  padding-inline: 0;
  width: 34px;
  min-width: 30px;
  flex: none;
  color: var(--muted-strong);
}
.history-link svg { width: 17px; height: 17px; fill: none; stroke: currentColor; stroke-width: 1.65; stroke-linejoin: round; stroke-linecap: round; }
.history-link:hover { color: var(--brand-strong); }
@media (max-width: 560px) {
  .task-actions > .btn.history-link { width: 40px; }
}
</style>
