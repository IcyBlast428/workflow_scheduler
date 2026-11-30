<template>
  <div class="execution-search">
    <form class="filter-actions execution-log-toolbar" @submit.prevent="start">
      <input v-model="draft" class="input" placeholder="输入关键词筛选当前片段" aria-label="搜索当前日志片段" @input="edit($event.target.value)">
      <button type="submit" class="btn" :disabled="unavailable || !draft.trim()">搜索整份日志</button>
      <slot />
    </form>
    <div v-if="started" class="execution-search-results">
      <div class="filter-actions">
        <span class="hint" role="status">{{ status }}</span>
        <button v-if="busy" class="btn" @click="pause">暂停搜索</button>
        <button v-if="!busy && history.length" class="btn" @click="previousPage">上一批匹配</button>
        <button v-if="!busy && more" class="btn" @click="nextPage">{{ hits.length ? '下一批匹配' : '继续搜索' }}</button>
        <button class="btn" @click="clearResults">收起结果</button>
      </div>
      <p v-if="truncated" class="hint">本次日志已达到容量上限，仅可搜索保留下来的输出。</p>
      <ul v-if="hits.length" class="execution-search-hits" aria-label="日志匹配位置">
        <li v-for="hit in hits" :key="hit.offset">
          <button type="button" @click="$emit('locate', hit)">
            <span class="hint">字节 {{ hit.offset }} · 查看上下文</span>
            <code>{{ hit.before }}<mark>{{ hit.text }}</mark>{{ hit.after }}</code>
          </button>
        </li>
      </ul>
    </div>
  </div>
</template>
<script setup>
import {computed, onUnmounted, ref, watch} from 'vue';
import {api} from '../api.js';

const props = defineProps({runId: String, active: Boolean, unavailable: Boolean});
const emit = defineEmits(['filter', 'locate']);
const draft = ref(''), started = ref(false), busy = ref(false), hits = ref([]);
const cursor = ref(0), size = ref(null), more = ref(true), truncated = ref(false), error = ref('');
const history = ref([]), seen = ref(0);
let current = null;
let pageStart = 0;

const status = computed(() => {
  if (error.value) return error.value;
  const progress = size.value == null ? '' : ' · 已检索 ' + Math.floor(cursor.value * 100 / (size.value || 1)) + '%';
  if (busy.value) return '正在搜索保留日志…' + progress;
  if (hits.value.length) return '第 ' + (seen.value + 1) + '–' + (seen.value + hits.value.length) + ' 处匹配' + progress;
  if (!more.value && seen.value) return '已到日志末尾，共找到 ' + seen.value + ' 处匹配。';
  return more.value ? '搜索已暂停' + progress : '已搜索整份保留日志，没有匹配。';
});

function pause() {
  current?.abort();
  current = null;
  busy.value = false;
}
function clearResults() {
  pause();
  started.value = false;
  hits.value = [];
  emit('filter', draft.value);
}
function edit(value) {
  draft.value = value;
  clearResults();
}
function start() {
  if (!draft.value.trim() || props.unavailable) return;
  pause();
  cursor.value = 0;
  history.value = [];
  seen.value = 0;
  pageStart = 0;
  size.value = null;
  truncated.value = false;
  more.value = true;
  started.value = true;
  emit('filter', '');
  findPage();
}
function nextPage() {
  if (hits.value.length) {
    history.value.push({offset: pageStart, seen: seen.value});
    seen.value += hits.value.length;
  }
  findPage();
}
function previousPage() {
  const previous = history.value.pop();
  cursor.value = previous.offset;
  seen.value = previous.seen;
  more.value = true;
  findPage();
}
async function findPage() {
  if (busy.value || !more.value) return;
  busy.value = true;
  error.value = '';
  hits.value = [];
  const controller = new AbortController();
  current = controller;
  try {
    // Empty windows keep advancing even when a keyword is near the end.
    // Keep only one result page in memory and stop fetching on tab change.
    do {
      const result = await api.searchExecutionLog({
        run_id: props.runId, query: draft.value, offset: cursor.value, snapshot_size: size.value
      }, controller.signal);
      if (current !== controller) return;
      if (result.matches.length) pageStart = cursor.value;
      cursor.value = result.next_offset;
      size.value = result.snapshot_size;
      more.value = result.has_more;
      hits.value = result.matches;
      truncated.value = result.log_truncated;
      if (result.log_unavailable) {
        history.value = [];
        error.value = '保留日志文件已清理或尚未生成。';
      }
    } while (more.value && !hits.value.length);
  } catch (err) {
    if (current === controller) {
      error.value = err.message;
      if (['HTTP_409', 'HTTP_400', 'HTTP_404'].includes(err.code)) {
        more.value = false;
        history.value = [];
      }
    }
  } finally {
    if (current === controller) {
      busy.value = false;
      current = null;
    }
  }
}
watch(() => props.active, active => { if (!active) pause(); });
onUnmounted(pause);
</script>
