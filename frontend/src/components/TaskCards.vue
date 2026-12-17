<template>
  <ul class="task-cards" aria-label="任务卡片">
    <li v-for="{ row, favorite, busy, result, error } in cards" :key="row.id" class="task-card"
      :data-result="result" :data-schedule-tone="error ? 'danger' : stateClass(row)">
      <header class="task-card-head">
        <div class="task-card-title">
          <h3>
            <button class="task-name-link" type="button" :title="row.name || row.id" @click="$emit('detail', row)">
              <span class="two-lines">{{ row.name || row.id }}</span>
            </button>
          </h3>
          <div class="task-card-id mono" :title="row.id">{{ row.id }}</div>
        </div>
        <button type="button" class="task-card-favorite" :disabled="busy" :aria-pressed="favorite"
          :aria-label="`${favorite ? '取消收藏' : '收藏'}任务 ${row.id}`" :title="favorite ? '取消收藏' : '收藏'"
          @click="$emit('favorite', row.id)">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="m12 2.8 2.8 5.8 6.4.9-4.6 4.5 1.1 6.4-5.7-3-5.7 3L7.4 14 2.8 9.5l6.4-.9Z" />
          </svg>
        </button>
      </header>

      <dl class="task-card-facts">
        <div>
          <dt>调度状态</dt>
          <dd><span class="tag task-card-status" :class="stateClass(row)">{{ stateText(row) }}</span></dd>
        </div>
        <div>
          <dt>最近结果</dt>
          <dd class="task-card-result"><TaskOutcome :state="row.last_status" /></dd>
        </div>
        <div>
          <dt>活动实例 / 上限</dt>
          <dd class="task-card-active" :class="{ active: row.pending }">
            <strong>{{ row.running_instances || 0 }}</strong> / {{ row.max_instances || 1 }}
          </dd>
        </div>
        <div>
          <dt>下次执行</dt>
          <dd class="task-card-next">
            <time v-if="row.next_run_time" :title="row.next_run_time" :aria-label="row.next_run_time">{{ nextRunLabel(row.next_run_time, now) }}</time>
            <span v-else>未安排</span>
          </dd>
        </div>
      </dl>

      <div v-if="error" class="task-card-error" :title="error">
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1.8 15 14H1ZM8 6v3.5m0 2v.1" /></svg>
        <span class="two-lines">{{ error }}</span>
      </div>
      <div v-if="row.tags?.length" class="task-card-tags" :title="row.tags.join('、')">
        <span v-for="tag in row.tags.slice(0, 3)" :key="tag">{{ tag }}</span>
        <span v-if="row.tags.length > 3" class="remaining-tags">+{{ row.tags.length - 3 }}</span>
      </div>

      <footer class="task-card-footer">
        <div v-if="row.group_name" class="task-card-group" :title="row.group_name">
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M1.5 4a1 1 0 0 1 1-1h4l1.7 2h5.3a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1Z" />
          </svg>
          <span>{{ row.group_name }}</span>
        </div>
        <TaskRowActions v-bind="actionProps(row)" v-on="actionListeners" />
      </footer>
    </li>
  </ul>
</template>

<script setup>
import { computed } from 'vue';
import { nextRunLabel } from '../timebase.js';
import TaskOutcome from './TaskOutcome.vue';
import { exitClass } from '../executionLabels.js';
import TaskRowActions from './TaskRowActions.vue';

const props = defineProps({
  now: Number,
  rows: { type: Array, required: true },
  actionProps: { type: Function, required: true },
  actionListeners: { type: Object, required: true },
  stateText: { type: Function, required: true },
  stateClass: { type: Function, required: true },
});
defineEmits(['detail', 'favorite']);

const cards = computed(() => props.rows.map(row => {
  const { favorite, busy } = props.actionProps(row);
  const error = row.config_error || (row.application?.status === 'failed'
    ? `配置生效失败：${row.application.message || '未知错误'}`
    : '');
  return { row, favorite, busy, result: exitClass(row.last_status), error };
}));
</script>

<style scoped>
.task-cards {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 302px), 1fr));
  gap: 14px;
  margin: 0;
  padding: 16px var(--panel-padding);
  list-style: none;
  background: var(--bg);
  border-bottom: 1px solid var(--line);
}
.task-card {
  container: task-card / inline-size;
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: 14px;
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: var(--panel-radius);
  background: var(--panel);
  box-shadow: var(--panel-shadow);
  font-variant-numeric: tabular-nums;
}
.task-card:is(:hover, :focus-within) { border-color: var(--brand); box-shadow: var(--menu-shadow); }
.task-card[data-result='warning'] { border-color: color-mix(in srgb, var(--warning) 42%, var(--line)); }
@media (prefers-reduced-motion: no-preference) {
  .task-card { transition: border-color var(--feedback), box-shadow var(--feedback); }
}
.task-card[data-result='danger'], .task-card[data-schedule-tone='danger'] { border-color: var(--danger-edge); }
.task-card svg {
  flex: none; width: 16px; height: 16px; fill: none;
  stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round;
}
.task-card-head, .task-card-footer, .task-card-group, .task-card-tags, .task-card-error {
  display: flex; align-items: center; gap: 8px;
}
.task-card-head { align-items: flex-start; }
.task-card-title { flex: 1; min-width: 0; }
h3, dl, dd { margin: 0; }
h3 { font-size: 16px; line-height: 1.4; color: var(--ink-strong); }
.task-name-link { display: block; width: 100%; min-height: 32px; color: inherit; }
.task-name-link:hover { color: var(--brand-strong); }
.two-lines {
  display: -webkit-box; overflow: hidden; overflow-wrap: anywhere;
  -webkit-box-orient: vertical; -webkit-line-clamp: 2;
}
.task-card-id, .task-card-group span, .task-card-tags span {
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.task-card-id { color: var(--muted); }
.task-card-favorite {
  display: grid; place-items: center; flex: none;
  width: 36px; height: 36px; margin: -2px -4px 0 0;
  color: var(--muted); padding: 0; background: transparent;
  border: 0; border-radius: var(--radius);
}
.task-card-favorite svg { width: 20px; height: 20px; stroke-width: 1.8; }
.task-card-favorite:enabled:hover { background: var(--brand-soft); color: var(--brand); }
.task-card-favorite[aria-pressed='true'] { color: var(--chart-gold); }
.task-card-favorite[aria-pressed='true'] svg { fill: currentColor; }

.task-card-facts {
  display: grid; grid-template-columns: minmax(0, 4fr) minmax(0, 5fr);
  gap: 11px 10px; overflow-wrap: anywhere;
}
dt { margin-bottom: 3px; color: var(--muted); font-size: 12px; }
dd { font-size: 13px; line-height: 20px; }
.task-card-status { padding: 2px 7px; white-space: normal; }
.task-card-result { display: flex; align-items: center; min-height: 24px; gap: 5px; font-weight: 600; }
.task-card-next span { color: var(--muted-strong); }
.task-card-active { color: var(--muted-strong); }
.task-card-active strong { font-size: 15px; font-weight: 600; color: var(--ink-strong); }
.task-card-active.active strong { color: var(--active); }
.task-card-error {
  align-items: flex-start; gap: 6px; color: var(--danger); background: var(--danger-soft);
  font-size: 12px; padding: 7px 9px; border-radius: var(--radius);
}
.task-card-error svg { margin-top: 1px; }
.task-card-tags { gap: 5px; }
.task-card-tags span {
  padding: 2px 7px; border-radius: 5px;
  color: var(--muted-strong); background: var(--tag-info-bg); font-size: 12px;
}
.task-card-tags .remaining-tags { flex: none; }
.task-card-footer { margin-top: auto; padding-top: 12px; border-top: 1px solid var(--line); }
.task-card-group { min-width: 0; gap: 5px; color: var(--muted); font-size: 12px; }
.task-card-footer :deep(.task-actions) { flex: none; margin-inline-start: auto; }
.task-card-footer :deep(.task-actions > .btn) { min-width: 0; min-height: 34px; padding: 6px 10px; font-size: 13px; }
.task-card-footer :deep(.task-actions > .history-link) { padding-inline: 0; }
.task-card-footer :deep(.run-once) { color: var(--brand-strong); border-color: transparent; background: var(--accent-soft); }
.task-card-footer :deep(.run-once:enabled:hover) { border-color: var(--brand); }
@container task-card (max-width: 268px) {
  .task-card-footer { flex-wrap: wrap; }
  .task-card-group { width: 100%; }
}
@media (max-width: 600px) {
  .task-cards { grid-template-columns: minmax(0, 1fr); padding: 12px; gap: 12px; }
  .task-card { padding: 14px; }
  .task-name-link { min-height: 36px; }
  .task-card-favorite { width: 40px; height: 40px; }
  .task-card-footer :deep(.task-actions > .btn) { min-height: 40px; }
}
</style>
