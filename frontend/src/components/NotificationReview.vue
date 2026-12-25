<template>
  <details ref="panel" class="disclosure notification-review">
    <summary ref="heading">通知核对</summary>
    <div class="disclosure-body">
      <form class="review-controls" role="search" aria-label="筛选通知" :inert="saving" @submit.prevent="apply({ query: query.trim() })">
        <input v-model="query" class="input" type="search" aria-label="搜索任务编号"
          placeholder="搜索任务编号" maxlength="200" />
        <select class="select" aria-label="通知状态" :value="state.filters.status"
          @change="apply({ status: $event.target.value })">
          <option value="">全部状态</option>
          <option v-for="(label, key) in labels" :key="key" :value="key">{{ label }}</option>
        </select>
        <button class="btn primary" type="submit">搜索</button>
        <button v-if="filtered || query" type="button" class="btn" @click="clear"><ActionIcon name="close" />清空筛选</button>
        <button type="button" class="btn" :disabled="state.loading || saving" @click="$emit('refresh')">刷新通知</button>
      </form>
      <div v-if="state.filters.pid" class="linked-task">
        <span>关联任务</span><code>{{ state.filters.pid }}</code>
        <button class="btn" type="button" :disabled="saving" @click="apply({ pid: '' })">解除关联筛选</button>
      </div>
      <p v-if="query.trim() !== state.filters.query" class="hint">编号输入尚未应用。按回车搜索。</p>
      <p class="hint">仅列出待发送、发送中、需核对和已核对的通知。标记核对结果不会自动重新发送。</p>
      <p v-if="state.legacy" class="hint">旧版接口最多返回 100 条通知，筛选和分页仅针对这些记录。</p>
      <p v-if="feedback" class="feedback" role="status">{{ feedback }}</p>
      <p v-if="state.error" class="inline-alert danger" role="alert">
        读取通知失败。{{ state.error }}{{ state.loaded ? ' 仍显示上次读取的通知。' : '' }}
      </p>
      <div class="review-tools" :inert="saving">
        <span role="status">{{ state.loading ? '正在读取通知…' : state.loaded ? '共 ' + state.total + ' 条通知' : '' }}
          <span v-if="dirtyCount" class="dirty"> · {{ dirtyCount }} 条未保存</span>
        </span>
        <ReviewPager :model-value="state.filters.page" :total="state.total" :size="state.size"
          label="通知分页" @update:model-value="apply({ page: $event })" />
      </div>
      <p v-if="state.loaded && !state.items.length && !state.error && !state.loading" class="hint">
        {{ filtered ? '没有符合筛选条件的通知。' : '暂无待发送、需核对或已核对的通知。' }}
      </p>
      <div class="notification-list" :aria-busy="state.loading">
        <article v-for="item in state.items" :key="item.id" class="notification-row" :data-status="item.status">
          <button class="review-row action-row" type="button" :disabled="saving" :aria-expanded="expanded === item.id" @click="toggle(item)">
            <span class="tag" :class="tones[item.status]">{{ labels[item.status] || item.status }}</span>
            <span class="identity">
              <strong :title="item.pid">{{ item.pid || '未关联任务' }}</strong>
              <small :title="item.message">{{ item.message || '暂无说明' }}</small>
            </span>
            <span>{{ channels[item.channel] || item.channel }}</span>
            <time :title="item.created_at">{{ displayDateTime(item.created_at) }}</time>
            <span class="btn subtle action">
              {{ expanded === item.id ? '收起' : hasDraft(item.id) ? '有草稿' : reviewable(item) ? '核对' : '详情' }}
              <ActionIcon :name="expanded === item.id ? 'up' : 'down'" />
            </span>
          </button>
          <div v-if="expanded === item.id" class="review-detail">
            <p><strong>任务编号</strong> {{ item.pid || '—' }}</p>
            <p><strong>通知编号</strong> {{ item.id }}</p>
            <p v-if="item.message" class="message">{{ item.message }}</p>
            <p v-if="item.resolution?.outcome" class="resolution">
              {{ item.resolution.actor }} · {{ displayDateTime(item.resolution.at) }}
              <span v-if="item.resolution.transport_status"> · 原状态 {{ labels[item.resolution.transport_status] }}</span>
              <br>{{ item.resolution.note }}
            </p>
            <div class="links" v-if="item.pid">
              <button v-for="(label, target) in targets" :key="target" class="btn" type="button"
                :disabled="saving" @click="$emit('investigate', { target, pid: item.pid, at: item.created_at })">{{ label }}</button>
            </div>
            <p v-if="reviewable(item)" class="hint">请先向网关或接收人核实送达情况，再填写处理说明。</p>
            <form v-if="reviewable(item) && draft" class="resolution-form" @submit.prevent="save(item)">
              <label>通知核对结果
                <select v-model="draft.outcome" required class="select" :disabled="saving">
                  <option value="">请选择核对结果</option>
                  <option v-for="(status, outcome) in outcomes" :key="outcome" :value="outcome">{{ labels[status] }}</option>
                </select>
              </label>
              <label>通知处理说明
                <textarea v-model="draft.note" required maxlength="1000" class="input" rows="2"
                  :disabled="saving" placeholder="填写核对依据或人工处理结果" />
              </label>
              <button class="btn primary" type="submit"
                :disabled="saving || state.loading || blocked.has(item.id) || !draft.outcome || !draft.note.trim()">
                {{ saving ? '保存中…' : '保存核对结果' }}
              </button>
            </form>
            <p v-else-if="hasDraft(item.id)" class="dirty">状态已变更，草稿未提交。{{ draft.note }}</p>
            <p v-if="blocked.has(item.id)" role="alert" class="inline-alert danger">
              保存结果未确认。{{ blocked.get(item.id) }} 请刷新通知核实状态后再操作。
            </p>
            <button v-if="hasDraft(item.id)" type="button" class="btn subtle discard" :disabled="saving"
              @click="discard(item.id)"><ActionIcon name="back" />撤销修改</button>
          </div>
        </article>
      </div>
    </div>
  </details>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue';
import { api } from '../api.js';
import { displayDateTime } from '../timebase.js';
import { useUnsavedChanges } from '../composables/useUnsavedChanges.js';
import ReviewPager from './ReviewPager.vue';

const props = defineProps({ state: { type: Object, required: true }, active: Boolean, alertFilter: Object });
const emit = defineEmits(['refresh', 'filter-change', 'investigate', 'resolved']);
const labels = {
  unknown: '结果未知', failed: '发送失败', pending: '待发送', sending: '发送中',
  resolved: '全部已核对', resolved_sent: '人工确认已送达', resolved_not_sent: '人工确认未送达', resolved_manual: '已人工处理',
};
const tones = { unknown: 'warning', failed: 'danger', pending: 'info', sending: 'active',
  resolved_sent: 'success', resolved_not_sent: 'info', resolved_manual: 'info' };
const outcomes = { confirmed_sent: 'resolved_sent', confirmed_not_sent: 'resolved_not_sent', dismissed: 'resolved_manual' };
const channels = { sms: '短信', email: '邮件' };
const targets = { history: '执行记录', events: '平台事件', queue: '执行队列' };
const reviewable = item => item.status === 'unknown' || item.status === 'failed';
const panel = ref(null), heading = ref(null), query = ref(''), expanded = ref('');
const feedback = ref(''), saving = ref(false);
const filtered = computed(() => Boolean(props.state.filters.pid || props.state.filters.query || props.state.filters.status));
const drafts = reactive(new Map()), blocked = reactive(new Map());
const draft = computed(() => drafts.get(expanded.value));
const hasDraft = id => Boolean(drafts.get(id)?.outcome || drafts.get(id)?.note);
const edits = computed(() => [...drafts].filter(([id]) => hasDraft(id)));
const dirtyCount = computed(() => edits.value.length);
useUnsavedChanges(() => edits.value);
let alive = true;
onBeforeUnmount(() => { alive = false; });

watch([() => props.active, () => props.alertFilter], async ([active, filter]) => {
  if (!active || !filter) return;
  query.value = filter.query || '';
  await nextTick();
  if (!panel.value || !props.active || !props.alertFilter) return;
  panel.value.open = true;
  heading.value.focus({ preventScroll: true });
  panel.value.scrollIntoView({ block: 'start' });
}, { immediate: true, deep: true });

// Only a new read of this ID can unlock a write whose response was lost.
watch(() => props.state.items, items => {
  for (const item of items) blocked.delete(item.id);
});
function apply(changes) {
  feedback.value = '';
  emit('filter-change', { ...props.state.filters, page: 1, ...changes });
}
function clear() {
  query.value = '';
  apply({ pid: '', status: '', query: '' });
}
function discard(id) {
  drafts.set(id, { outcome: '', note: '' });
}
function toggle(item) {
  if (!hasDraft(expanded.value)) drafts.delete(expanded.value);
  expanded.value = expanded.value === item.id ? '' : item.id;
  if (expanded.value && reviewable(item) && !drafts.has(item.id)) discard(item.id);
}
async function save(item) {
  if (saving.value || props.state.loading || blocked.has(item.id) || !reviewable(item)) return;
  const { id } = item;
  const { outcome, note } = draft.value;
  if (!outcomes[outcome] || !note.trim()) return;
  saving.value = true;
  feedback.value = '';
  try {
    const resolution = await api.resolveNotification({ id, outcome, note: note.trim() });
    if (!alive) return;
    if (resolution?.outcome !== outcome) throw new Error('返回的核对结果不匹配。');
    drafts.delete(id);
    feedback.value = '核对结果已保存，未重新发送通知。';
    emit('resolved', { id, status: outcomes[outcome], resolution });
  } catch (error) {
    if (alive) blocked.set(id, error.message);
  } finally {
    if (alive) saving.value = false;
  }
}
</script>

<style scoped>
.notification-review { container: notifications / inline-size; min-width: 0; scroll-margin-top: 78px; }
.review-controls, .linked-task, .review-tools, .links { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.review-controls input { flex: 1 1 180px; min-width: 0; }
.review-controls .select { width: auto; }
.review-controls .btn:last-child { margin-left: auto; }
.notification-review .hint, .review-tools { font-size: 13px; color: var(--muted-strong); }
.linked-task code { overflow-wrap: anywhere; }
.review-tools { justify-content: space-between; }
.dirty { color: var(--warning-ink); }
.feedback { color: var(--success); }
.notification-row { border-top: 1px solid var(--line); min-width: 0; }
.review-row {
  width: 100%; display: grid; grid-template-columns: 112px minmax(0, 1fr) auto auto 82px;
  gap: 12px; align-items: center; text-align: left; padding: 12px 8px;
  font-size: 13px; color: var(--muted-strong); background: transparent; border: none;
}
.review-row:hover, .review-row[aria-expanded="true"] { background: var(--row-hover); }
.tag { justify-self: start; }
.identity { min-width: 0; display: grid; gap: 4px; }
.identity > * { color: var(--ink); overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.identity small, time { font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }
.action { justify-self: end; }
.review-detail { padding: 12px; display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; font-size: 13px; overflow-wrap: anywhere; }
.review-detail p { margin: 0; line-height: 1.6; }
.message, .resolution { white-space: pre-wrap; }
.review-detail .btn { padding: 5px 10px; min-height: 34px; }
.resolution-form { display: grid; grid-template-columns: 174px minmax(0, 1fr) auto; align-items: end; gap: 10px; }
.resolution-form label { display: grid; min-width: 0; gap: 6px; }
.resolution-form textarea { resize: vertical; }
.discard { justify-self: start; }
@container notifications (max-width: 650px) {
  .review-row { grid-template-columns: minmax(0, 1fr) auto auto; gap: 6px; }
  .identity, time { grid-column: 1 / -1; }
  .identity { grid-row: 1; }
  .review-row > span:nth-child(3), .action { grid-row: 2; }
  .review-row > span:nth-child(3) { grid-column: 2; }
  .action { grid-column: 3; }
  .resolution-form { grid-template-columns: minmax(0, 1fr); }
}
@container notifications (max-width: 450px) {
  .disclosure-body, .review-detail { padding: 10px; }
  .review-controls input { flex-basis: 100%; }
  .review-controls .select { width: 100%; }
  .review-controls .btn { padding-inline: 8px; }
}
</style>
