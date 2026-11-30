<template>
  <section class="task-source-viewer" aria-label="任务文件只读查看">
    <p class="hint">当前部署的任务文件 · 只读</p>
    <div v-if="error" class="inline-alert danger" role="alert">{{ error }}</div>
    <LoadingStatus v-if="showLoadingStatus" :active="loading" label="正在读取任务文件…" />
    <div class="source-browser">
      <aside class="source-files" aria-label="任务目录文件列表">
        <div class="source-toolbar"><button class="btn" :disabled="loading || !directory" @click="loadDirectory(parentDirectory)">上级目录</button><button class="btn" :disabled="loading" @click="loadDirectory(directory)">刷新文件</button></div>
        <p class="source-directory mono">任务目录 / {{ directory }}</p>
        <button v-for="entry in visibleEntries" :key="entry.path" class="source-file-item" :class="{ selected: entry.path === selected }" :disabled="loading || entry.type === 'unavailable'" @click="entry.type === 'directory' ? loadDirectory(entry.path) : openFile(entry.path)">
          <span>{{ entry.type === 'directory' ? '目录' : entry.type === 'unavailable' ? '链接/特殊文件' : '文件' }}</span><strong>{{ entry.name }}</strong><small v-if="entry.is_entry">入口</small>
          <small v-if="counts.get(entry.path)" class="review-count" :aria-label="`${counts.get(entry.path)} 条优化建议`">{{ counts.get(entry.path) }} 条建议</small>
        </button>
        <button v-if="hasMore" class="btn" :disabled="loading" @click="loadDirectory(directory, true)">加载更多文件</button>
        <p v-if="truncated" class="hint">目录超过 20000 项扫描上限，其余文件请在服务器查看。</p>
        <p v-if="!loading && !entries.length" class="hint">此目录为空。</p>
      </aside>
      <div class="source-preview" :aria-busy="loading">
        <div class="source-toolbar"><button class="btn" :disabled="!source || loading" @click="openFile(source.path)">刷新当前文件</button><button class="btn" :disabled="source?.kind !== 'text' || loading" @click="copy">{{ copied ? '已复制' : '复制内容' }}</button><label v-if="source?.kind === 'text'" class="source-wrap"><input v-model="wrap" type="checkbox">自动换行</label></div>
        <p v-if="!source && !loading" class="hint">请选择任务目录中的文件。</p>
        <template v-if="source">
          <p class="source-meta mono">{{ source.path }} · {{ source.encoding || source.mime_type }} · {{ (source.size / 1024).toFixed(1) }} KiB · 修改于 {{ source.modified_at }}<template v-if="source.sha256"> · 校验 {{ source.sha256.slice(0,12) }}</template></p>
          <p v-if="outdated" class="inline-alert warning" role="status">此文件与分析时的版本或内容不一致，行内标记已隐藏。请核对当前部署版本。</p>
          <p v-else-if="locationIssue" class="inline-alert warning" role="status">{{ locationIssue }}</p>
          <template v-if="source.kind === 'text'">
            <div class="source-toolbar"><label for="source-search">搜索文件内容<input id="source-search" v-model="search" class="input" placeholder="输入内容定位行" @input="matchIndex = 0; locate()"></label><span aria-live="polite">{{ search ? `${matches.length ? matchIndex + 1 : 0} / ${matches.length} 处` : `共 ${lines.length} 行` }}</span><button class="btn" :disabled="!matches.length" @click="jumpMatch(-1)">上一处</button><button class="btn" :disabled="!matches.length" @click="jumpMatch(1)">下一处</button></div>
            <div ref="codeView" class="source-code" :class="{ 'source-wrapped': wrap }" aria-label="只读文件内容">
              <template v-for="number in pageNumbers" :key="number">
                <div class="source-line" :data-code-line="number" :class="{ 'source-match': matches.includes(number - 1), 'review-line': markedLines.has(number) }">
                  <button v-if="markerAt(number)" class="source-line-number review-marker" :aria-label="`查看第 ${number} 行的优化建议`"
                    :aria-expanded="expandedLine === number" @click="expandedLine = expandedLine === number ? 0 : number">{{ number }}</button>
                  <span v-else class="source-line-number" aria-hidden="true">{{ number }}</span>
                  <code class="syntax-highlight hljs" v-html="highlightedLines[number - 1] || ' '"></code>
                </div>
                <aside v-if="expandedLine === number && markerAt(number)" class="inline-review" aria-label="此处的优化建议">
                  <article v-for="finding in markerAt(number)" :key="finding.title + finding.start_line">
                    <header><span>{{ priorityName(finding.priority) }} · {{ lineLocation(finding) }}</span><strong>{{ finding.title }}</strong></header>
                    <p v-if="finding.detail">{{ finding.detail }}</p>
                    <p><b>建议</b> {{ finding.suggestion }}</p>
                  </article>
                </aside>
              </template>
            </div>
            <div class="source-pagination"><span>第 {{ page }} / {{ pageCount }} 页 · 每页 {{ PAGE_SIZE }} 行</span><button class="btn" :disabled="page === 1" @click="changePage(-1)">上一页内容</button><button class="btn" :disabled="page === pageCount" @click="changePage(1)">下一页内容</button></div>
          </template>
          <img v-else-if="source.kind === 'image'" class="source-image" :src="source.data_url" :alt="source.path">
          <p v-else class="inline-alert">{{ source.reason }}</p>
        </template>
      </div>
    </div>
  </section>
</template>
<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { api } from '../api';
import { copyText } from '../clipboard';
import LoadingStatus from './LoadingStatus.vue';
import { highlightCodeLines, languageForFilename } from '../syntaxHighlight';
import { lineLocation, priorityName } from '../codeReview';
const props = defineProps({ pid: { type: String, required: true }, showLoadingStatus: { type: Boolean, default: true }, review: Object });
const emit = defineEmits(['loading']);
const entries = ref([]), directory = ref(''), selected = ref(''), source = ref(null), loading = ref(false), error = ref('');
const hasMore = ref(false), truncated = ref(false), nextOffset = ref(0);
const search = ref(''), matchIndex = ref(0), page = ref(1), copied = ref(false), wrap = ref(false);
const codeView = ref(null);
const expandedLine = ref(0), locationIssue = ref('');
watch(loading, value => emit('loading', value));
const PAGE_SIZE = 200;
let generation = 0;
const parentDirectory = computed(() => directory.value.split('/').slice(0,-1).join('/'));
const lines = computed(() => source.value?.content?.split('\n') || []);
const highlightedLines = computed(() => source.value?.kind === 'text'
  ? highlightCodeLines(source.value.content, languageForFilename(source.value.path)) : []);
const pageCount = computed(() => Math.max(1, Math.ceil(lines.value.length / PAGE_SIZE)));
const pageStart = computed(() => (page.value - 1) * PAGE_SIZE + 1);
const pageNumbers = computed(() => Array.from({ length: Math.max(0, Math.min(PAGE_SIZE, lines.value.length - pageStart.value + 1)) }, (_, i) => i + pageStart.value));
// A deep link may open a file beyond the visible directory page.
const visibleEntries = computed(() => {
  const path = selected.value;
  if (!path || path.split('/').slice(0, -1).join('/') !== directory.value || entries.value.some(entry => entry.path === path)) return entries.value;
  return [...entries.value, { path, name: path.split('/').pop(), type:'file' }];
});
const counts = computed(() => {
  const result = new Map();
  for (const finding of props.review?.findings || []) {
    const parts = finding.path.split('/');
    for (let i = 1; i <= parts.length; i++) {
      const path = parts.slice(0, i).join('/');
      result.set(path, (result.get(path) || 0) + 1);
    }
  }
  return result;
});
const fileFindings = computed(() => (props.review?.findings || []).filter(finding => finding.path === source.value?.path));
const outdated = computed(() => fileFindings.value.length > 0 &&
  (source.value.release !== props.review.release || source.value.entry !== props.review.entry ||
    fileFindings.value.some(finding => !finding.sha256 || source.value.sha256 !== finding.sha256)));
const markedLines = computed(() => {
  const marked = new Map();
  if (!outdated.value) {
    for (const finding of fileFindings.value) {
      if (!Number.isInteger(finding.start_line) || !Number.isInteger(finding.end_line) || finding.start_line < 1 ||
          finding.end_line < finding.start_line || finding.end_line > lines.value.length) continue;
      // Mark just this page. A long range crossing the page break has a gutter button on both pages.
      for (let n = Math.max(finding.start_line, pageStart.value); n <= Math.min(finding.end_line, pageStart.value + PAGE_SIZE - 1); n++) {
        if (!marked.has(n)) marked.set(n, []);
        marked.get(n).push(finding);
      }
    }
  }
  return marked;
});
function markerAt(number) {
  const findings = markedLines.value.get(number);
  return findings?.some(finding => finding.start_line === number || number === pageStart.value) ? findings : null;
}
const matches = computed(() => search.value ? lines.value.flatMap((line,index) => line.toLowerCase().includes(search.value.toLowerCase()) ? [index] : []) : []);
async function locate() {
  if (!matches.value.length) return;
  const line = matches.value[matchIndex.value];
  page.value = Math.floor(line / PAGE_SIZE)+1;
  await nextTick();
  codeView.value?.querySelector(`[data-code-line="${line + 1}"]`)?.scrollIntoView({ block: 'nearest' });
}
function changePage(step) { page.value += step; if (codeView.value) codeView.value.scrollTop = 0; }
function jumpMatch(step) { matchIndex.value = (matchIndex.value + step + matches.value.length) % matches.value.length; locate(); }
async function openFile(filename, finding = null) {
  if (!filename) return;
  const seq = ++generation;
  loading.value = true; error.value = ''; locationIssue.value = '';
  try {
    const parent = filename.split('/').slice(0,-1).join('/');
    const [result, listing] = await Promise.all([api.taskSource(props.pid, filename),
      finding && (directory.value !== parent || !entries.value.length) ? api.taskSources(props.pid, parent) : null]);
    if (seq === generation) {
      if (listing) setDirectory(parent, listing);
      const sameFile = source.value?.path === filename;
      source.value = result; selected.value = filename; copied.value = false;
      if (!sameFile) { search.value = ''; page.value = 1; matchIndex.value = 0; expandedLine.value = 0; }
      page.value = Math.min(page.value, pageCount.value);
      matchIndex.value = Math.min(matchIndex.value, Math.max(0, matches.value.length - 1));
      if (finding) {
        // A poll may replace the review object while a larger file is loading.
        const stillPresent = fileFindings.value.some(item => item.sha256 === finding.sha256 &&
          item.start_line === finding.start_line && item.end_line === finding.end_line);
        if (!outdated.value && stillPresent && finding.start_line >= 1 && finding.end_line <= lines.value.length) {
          page.value = Math.floor((finding.start_line - 1) / PAGE_SIZE) + 1;
          expandedLine.value = finding.start_line;
          await nextTick();
          if (seq !== generation) return;
          const marker = codeView.value?.querySelector(`[data-code-line="${finding.start_line}"] .review-marker`);
          marker?.focus({ preventScroll:true });
          marker?.scrollIntoView({ block:'center', inline:'nearest' });
        } else if (!outdated.value) locationIssue.value = '当前代码无法定位这条建议，请检查分析更新。';
      }
    }
  }
  catch (err) { if (seq === generation) error.value = err.message; }
  finally { if (seq === generation) loading.value = false; }
}
defineExpose({ focusFinding: finding => openFile(finding.path, finding) });
function setDirectory(path, result, more = false) {
  directory.value = path; entries.value = more ? [...entries.value,...result.entries] : result.entries;
  hasMore.value = result.has_more; truncated.value = result.truncated; nextOffset.value = result.next_offset;
}
async function loadDirectory(path = '', more = false) {
  const seq = ++generation;
  loading.value = true; error.value = '';
  try {
    const result = await api.taskSources(props.pid, path, more ? nextOffset.value : 0);
    if (seq !== generation) return;
    setDirectory(path, result, more);
    loading.value = false;
    if (!more && !source.value) {
      const initial = path === '' && result.main_file ? result.main_file : result.entries.find(entry => entry.type === 'file')?.path;
      if (initial) await openFile(initial);
    }
  } catch (err) { if (seq === generation) error.value = err.message; }
  finally { if (seq === generation) loading.value = false; }
}
async function copy() {
  const file = source.value;
  if (file?.kind !== 'text') return;
  const ok = await copyText(file.content);
  if (source.value !== file) return;
  copied.value = ok;
  error.value = ok ? '' : '请在文件区域选中代码，再用系统的复制命令。';
}
watch(() => props.pid, () => {
  entries.value = []; directory.value = ''; selected.value = ''; source.value = null;
  loadDirectory();
}, { immediate: true });
onBeforeUnmount(() => generation++);
</script>
<style scoped>
.source-files .review-count { margin-left:auto; color:var(--brand); white-space:nowrap }
.review-line { background:var(--brand-soft); box-shadow:inset 2px 0 var(--brand) }
.review-marker { position:relative; color:var(--brand); border:0; background:transparent; text-decoration:underline dotted; text-underline-offset:3px; cursor:pointer }
.review-marker::before { content:''; position:absolute; left:8px; top:.7em; width:6px; height:6px; background:currentColor; border-radius:50% }
.review-marker:focus-visible,.review-link:focus-visible { outline:2px solid var(--brand); outline-offset:-2px }
.inline-review { position:sticky; left:0; box-sizing:border-box; width:100%; padding:8px 14px 10px 60px; border-left:2px solid var(--brand); background:var(--panel); color:var(--ink); overflow-wrap:anywhere }
.inline-review article + article { margin-top:10px; padding-top:10px; border-top:1px solid var(--line) }
.inline-review header { display:grid; gap:3px }.inline-review header span { color:var(--brand); font-size:12px }
.inline-review p { margin:5px 0 0; font-size:13px; line-height:1.6 }
@media(max-width:640px){.inline-review { padding-left:14px }}
</style>
