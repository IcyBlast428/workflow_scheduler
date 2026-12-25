<template>
  <div class="gitlab-review-layout">
    <section class="surface-card gitlab-update-list" aria-label="代码差异列表">
      <div class="review-heading"><h3>代码差异</h3><span>{{ filtered.length }} 项</span></div>
      <div class="gitlab-filters">
        <button v-for="choice in filters" :key="choice.id" class="btn" :aria-pressed="filter === choice.id"
          @click="filter = choice.id">{{ choice.label }} {{ state[choice.count] ?? 0 }}</button>
      </div>
      <input type="search" v-model="query" class="input" aria-label="搜索代码差异" placeholder="分支、任务编号或提交 SHA" />
      <div v-if="filtered.length" class="review-items" ref="list">
        <button v-for="item in filtered" :key="item.id" class="gitlab-update-row"
          :aria-pressed="selected?.id === item.id" :class="{ selected: selected?.id === item.id }"
          @click="chooseItem(item)">
          <span class="gitlab-row-title">{{ title(item) }}</span>
          <span class="comparison">{{ short(item.base) }} → {{ short(item.head) }} · {{ item.files.length }} 个文件</span>
          <span class="gitlab-badges">
            <span v-for="category in item.categories" :key="category">{{ categoryLabel(category) }}</span>
            <span v-if="item.incomplete" class="incomplete">差异不完整</span>
          </span>
        </button>
      </div>
      <div class="no-match" v-else>没有匹配的更新。<button class="btn" @click="filter='all'; query=''"><ActionIcon name="close" />清空筛选</button></div>
    </section>
    <section v-if="selected" ref="review" class="surface-card gitlab-review" aria-label="代码差异审查">
      <div class="review-heading">
        <h3>{{ title(selected) }}</h3>
        <div class="gitlab-actions">
          <a v-if="selected.compare_url" class="btn" :href="selected.compare_url" target="_blank" rel="noopener noreferrer">在 GitLab 查看完整差异</a>
          <a v-if="selected.merge_url" class="btn primary" :href="selected.merge_url" target="_blank" rel="noopener noreferrer">去 GitLab 查看合并请求</a>
        </div>
      </div>
      <p v-if="selected.incomplete" class="inline-alert warning">差异可能不完整，请在 GitLab 核对。</p>
      <details class="compare-meta" :key="selected.id">
        <summary>比对详情 <span>{{ short(selected.base) }} → {{ short(selected.head) }}</span></summary>
        <div class="gitlab-shas">
          <span v-if="selected.target">目标分支 <code>{{ selected.target }}</code></span>
          <span>基线 <code>{{ selected.base }}</code></span><span>候选 <code>{{ selected.head }}</code></span>
        </div>
        <p v-if="selected.tasks.length">涉及任务 {{ selected.tasks.join('、') }}</p>
        <ul v-if="selected.commits.length">
          <li v-for="commit in selected.commits" :key="commit.sha">
            <code>{{ short(commit.sha) }}</code> {{ commit.title }} <span class="hint">{{ commit.author }}</span>
          </li>
        </ul>
      </details>

      <div v-if="selected.files.length" class="gitlab-file-layout">
        <div class="file-picker">
          <div class="review-heading"><h4>变更文件</h4><span>{{ files.length }} / {{ selected.files.length }}</span></div>
          <input class="input" type="search" v-model="fileQuery" aria-label="搜索变更文件" placeholder="查找文件或原路径" />
          <div v-if="files.length" ref="fileList" class="gitlab-files" aria-label="修改文件">
            <button v-for="{file, index} in files" :key="index" class="btn" :aria-pressed="fileIndex === index"
              :title="file.path" @click="chooseFile(index)">
              <b :class="file.kind">{{ fileKind(file.kind) }}</b>
              <span>{{ file.path.length > 45 ? file.path.split('/').at(-1) : file.path }}</span>
              <small v-if="file.path.length > 45 && file.path.includes('/')">{{ file.path }}</small>
              <small v-if="file.kind === 'renamed'" :title="file.old_path">原路径 {{ file.old_path }}</small>
            </button>
          </div>
          <div v-else class="no-match">没有匹配的文件。<button class="btn" @click="fileQuery=''">清空搜索</button></div>
        </div>
        <div class="gitlab-diff" v-if="currentFile" ref="diffPanel">
          <strong>{{ currentFile.path }}</strong>
          <p v-if="diffLoading" role="status">正在读取差异…</p>
          <p v-else-if="diffError" class="inline-alert danger" role="alert">
            {{ diffError }} <button class="btn" @click="loadDiff">重试</button>
          </p>
          <template v-else-if="fileDiff">
            <p v-if="fileDiff.truncated" class="inline-alert warning">差异已截断，请在 GitLab 查看完整内容。</p>
            <CodeDiff v-if="fileDiff.diff" :text="fileDiff.diff" />
            <p v-else class="hint">无文本差异。</p>
          </template>
        </div>
      </div>
      <p v-else class="hint">本次比对没有可预览的文件。</p>
    </section>
  </div>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue';
import { api } from '../api';
import CodeDiff from './CodeDiff.vue';

const props = defineProps({ state: { type: Object, required: true } });
const filters = [
  { id: 'all', label: '全部', count: 'count' },
  { id: 'branch', label: '待合并', count: 'pending_merge' },
  { id: 'release', label: '版本差异', count: 'pending_release' },
];
const short = value => value?.slice(0, 8) || '—';
const kindLabel = kind => ({ branch: '待合并', platform: '平台待部署', task: '任务待发布' }[kind] || kind);
const title = item => kindLabel(item.kind) + ' · ' + (item.kind === 'task' ? item.pid : item.branch);
const categoryLabel = value => ({ platform: '平台代码', task: '任务代码', shared: '公共变更' }[value] || value);
const fileKind = value => ({ added: '新增', modified: '修改', deleted: '删除', renamed: '移动' }[value] || value);
const filter = ref('all'), query = ref(''), fileQuery = ref('');
const selectedId = ref(''), fileIndex = ref(-1), fileDiff = shallowRef(null);
const list = ref(null), fileList = ref(null), review = ref(null), diffPanel = ref(null);
const diffLoading = ref(false), diffError = ref('');
const filtered = computed(() => {
  const term = query.value.trim().toLowerCase();
  return props.state.items.filter(item => {
    if (filter.value !== 'all' && (filter.value === 'branch') !== (item.kind === 'branch')) return false;
    return !term || [item.pid, item.branch, item.base, item.head, ...item.tasks]
      .some(value => value?.toLowerCase().includes(term));
  });
});
const selected = computed(() => filtered.value.find(item => item.id === selectedId.value));
const files = computed(() => {
  const term = fileQuery.value.trim().toLowerCase();
  // The API addresses a file by its position in the unfiltered comparison.
  return (selected.value?.files || []).map((file, index) => ({ file, index })).filter(({file}) =>
    !term || file.path.toLowerCase().includes(term) || file.old_path?.toLowerCase().includes(term));
});
const currentFile = computed(() => selected.value?.files[fileIndex.value]);
watch(filtered, items => {
  if (!items.some(item => item.id === selectedId.value)) selectedId.value = items[0]?.id || '';
}, { immediate: true });
watch(selectedId, () => {
  fileQuery.value = '';
  fileIndex.value = -1;
  fileList.value?.scrollTo(0, 0);
});
watch(files, items => {
  if (!items.some(item => item.index === fileIndex.value)) fileIndex.value = items[0]?.index ?? -1;
}, { immediate: true });
watch([query, filter], () => list.value?.scrollTo(0, 0));
watch(fileQuery, () => fileList.value?.scrollTo(0, 0));
async function chooseItem(item) {
  selectedId.value = item.id;
  await nextTick();
  if (window.innerWidth <= 1160) review.value?.scrollIntoView({ block: 'nearest' });
}
async function chooseFile(index) {
  fileIndex.value = index;
  await nextTick();
  if (window.innerWidth <= 760) diffPanel.value?.scrollIntoView({ block: 'nearest' });
}

let requestId = 0;
async function loadDiff() {
  const generation = ++requestId;
  const file = currentFile.value;
  fileDiff.value = null;
  diffLoading.value = Boolean(file);
  diffError.value = '';
  if (!file) return;
  try {
    const value = await api.gitlabDiff(selectedId.value, fileIndex.value);
    if (generation !== requestId) return;
    if (value.path && value.path !== file.path) throw new Error('文件列表已变化，请刷新列表。');
    fileDiff.value = value;
  } catch (error) {
    if (generation === requestId) diffError.value = error.message;
  } finally {
    if (generation === requestId) diffLoading.value = false;
  }
}
// The same id + file coordinates are stable across routine background refreshes.
watch([selectedId, fileIndex, () => currentFile.value?.path], loadDiff, { immediate: true, flush: 'post' });
onBeforeUnmount(() => { requestId++; });
</script>

<style scoped>
.gitlab-review-layout {
  display: grid; grid-template-columns: minmax(256px, 290px) minmax(0, 1fr);
  align-items: start; gap: var(--page-gap); min-width: 0; scroll-margin-top: 90px;
}
.gitlab-update-list, .gitlab-review, .file-picker, .gitlab-diff { min-width: 0; overflow-wrap: anywhere; }
.gitlab-update-list, .file-picker { display: grid; grid-template-columns: minmax(0, 1fr); align-content: start; gap: 10px; }
.review-heading, .gitlab-actions, .gitlab-filters, .gitlab-badges, .no-match { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.review-heading { justify-content: space-between; font-size: 12px; color: var(--muted); }
.review-heading h3, .review-heading h4 { font-size: 16px; color: var(--ink-strong); margin: 0; min-width: 0; }
.review-heading h4 { font-size: 13px; }
.gitlab-filters { gap: 4px; }
.gitlab-review-layout .btn, .gitlab-review-layout .input { padding: 6px 9px; font-size: 13px; min-height: 36px; }
.gitlab-filters .btn { flex: auto; font-size: 12px; padding-inline: 4px; }
.gitlab-filters .btn[aria-pressed=true] { background: var(--brand-soft); color: var(--brand-strong); border-color: var(--brand); }
.review-items, .gitlab-files {
  display: grid; grid-template-columns: minmax(0, 1fr); gap: 5px; align-content: start;
  max-height: min(60dvh, 652px); overflow: auto; scrollbar-color: var(--line-strong) transparent;
}
.gitlab-update-row, .gitlab-files .btn {
  display: grid; grid-template-columns: minmax(0, 1fr); align-items: start; text-align: left;
  padding: 12px 10px; gap: 6px; border-radius: var(--radius); background: transparent;
  color: var(--ink); border: 1px solid transparent; white-space: normal; overflow-wrap: anywhere;
}
.gitlab-update-row:hover, .gitlab-files .btn:hover { background: var(--row-hover); }
.gitlab-update-row.selected, .gitlab-files .btn[aria-pressed=true] {
  background: var(--brand-soft); border-color: var(--brand); color: var(--brand-strong);
}
.gitlab-update-row:focus-visible, .gitlab-files .btn:focus-visible { outline-offset: -2px; }
.gitlab-row-title { font-weight: 600; }
.comparison, .compare-meta, .gitlab-files small, .no-match { color: var(--muted-strong); font-size: 12px; }
.gitlab-badges span { color: var(--muted-strong); font-size: 11px; background: var(--panel-soft); border: 1px solid var(--line); padding: 1px 6px; border-radius: 4px; }
.gitlab-badges .incomplete { color: var(--warning-ink); background: var(--warning-soft); }
.compare-meta { margin: 14px 0 16px; padding-bottom: 14px; border-bottom: 1px solid var(--line); }
.compare-meta summary { cursor: pointer; }
.compare-meta summary span { margin-left: 8px; font-family: var(--mono); }
.gitlab-shas { display: grid; gap: 6px; margin-top: 12px; }
.compare-meta ul { padding-left: 18px; line-height: 1.8; max-height: 230px; overflow: auto; }
.gitlab-file-layout { display: grid; grid-template-columns: minmax(165px, 26%) minmax(0, 1fr); gap: 16px; }
.gitlab-files .btn { grid-template-columns: auto minmax(0, 1fr); padding: 8px; font-size: 12px; }
.gitlab-files b { font-weight: 500; color: var(--muted-strong); }
.gitlab-files small { grid-column: 1 / -1; }
.gitlab-files .btn :is(small, span) {
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.gitlab-files b.added { color: var(--success); }
.gitlab-files b.deleted { color: var(--danger); }
.gitlab-files b.modified { color: var(--active); }
.gitlab-diff > strong { display: block; margin-bottom: 10px; font: 600 13px/1.6 var(--mono); }
.gitlab-review, .gitlab-diff { scroll-margin-block: 84px 12px; }
@media (max-width: 1160px) {
  .gitlab-review-layout { grid-template-columns: minmax(0, 1fr); }
  .gitlab-update-list { grid-template-columns: minmax(230px, 1fr) minmax(0, 1fr); }
  .gitlab-update-list .review-heading, .review-items { grid-column: 1 / -1; }
  .review-items { grid-template-columns: repeat(auto-fit, minmax(min(230px, 100%), 1fr)); max-height: 245px; }
}
@media (max-width: 760px) {
  .gitlab-file-layout, .gitlab-update-list { grid-template-columns: minmax(0, 1fr); }
  .gitlab-files { max-height: 186px; }
  .gitlab-actions .btn { white-space: normal; }
  .gitlab-review-layout .surface-card { padding: 14px; }
}
</style>
