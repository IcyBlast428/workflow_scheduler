<template>
  <AiAnalysis :key="reviewFile" ref="analysis" kind="optimization" title="代码优化建议"
    :context="reviewContext" :active="active && Boolean(release)" automatic>
    <template #options>
      <div class="review-scope">
        <label :for="scopeId">审阅范围</label>
        <select :id="scopeId" v-model="reviewFile" class="select" :disabled="!reviewFiles.length">
          <option value="">全部可审阅文件</option>
          <option v-for="file in reviewFiles" :key="file" :value="file">{{ file }}</option>
        </select>
      </div>
      <span v-if="filesLoading" class="hint" role="status">正在读取文件…</span>
      <span v-if="filesTruncated" class="hint">文件列表已达到显示上限。</span>
      <button v-if="filesError" class="btn" type="button" :disabled="filesLoading" @click="loadReviewFiles">重试读取文件</button>
      <span v-if="filesError" class="hint" role="status">{{ filesError }}</span>
    </template>
    <template #result="{ job, answer }">
      <template v-if="job?.review || job?.status === 'done'">
        <details v-if="validReview(job.review) && (job.status === 'done' || job.review.findings.length)" class="review-report">
          <summary>
            <strong>{{ job.status === 'done' ? '代码优化建议' : '已定位的建议' }} · {{ job.review.findings.length }} 条</strong>
            <span v-if="job.status === 'done'" class="hint">{{ coverageText(job.review.coverage) }}</span>
          </summary>
          <p v-if="job.status === 'done' && answer" class="ai-answer">{{ answer }}</p>
          <ol v-if="job.review.findings.length" class="review-index" aria-label="按优先级排列的优化建议">
            <li v-for="finding in job.review.findings" :key="finding.path + ':' + finding.start_line + ':' + finding.title">
              <button type="button" class="review-link" @click="jump(finding)">
                <span class="review-priority" :class="finding.priority">{{ priorityName(finding.priority) }}</span>
                <strong>{{ finding.title }}</strong>
                <span class="review-location mono"><ActionIcon name="code" />{{ lineLocation(finding) }}</span>
              </button>
            </li>
          </ol>
          <details v-if="job.status === 'done' && job.review.coverage" class="review-coverage">
            <summary>查看文件覆盖情况</summary>
            <p v-if="job.review.coverage.files_excluded">{{ job.review.coverage.files_excluded }} 个文件不在源码检查范围内。</p>
            <p v-if="job.review.coverage.inventory_truncated">目录达到扫描上限，统计仅包括已发现的文件。</p>
            <ul><li v-for="file in job.review.coverage.files" :key="file.file"><code>{{ file.file }}</code>
              <span>{{ coverageStatus(file.status) }}<template v-if="file.reason"> · {{ file.reason }}</template></span>
            </li></ul>
            <p v-if="job.review.coverage.files_omitted">另有 {{ job.review.coverage.files_omitted }} 个文件已计入统计，未列出名称。</p>
          </details>
        </details>
        <p v-else-if="job.review && !validReview(job.review)" class="inline-alert warning" role="status">代码版本已变化，请刷新任务详情。</p>
        <div v-else-if="job.status === 'done' && answer" class="review-report"><MarkdownContent class="ai-answer" :content="answer" /></div>
      </template>
    </template>
  </AiAnalysis>
  <TaskSourceViewer ref="viewer" :pid="pid" :review="sourceReview" />
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue';
import { api } from '../api';
import AiAnalysis from './AiAnalysis.vue';
import MarkdownContent from './MarkdownContent.vue';
import TaskSourceViewer from './TaskSourceViewer.vue';
import { lineLocation, priorityName } from '../codeReview';

const props = defineProps({
  pid: { type: String, required: true },
  release: String, entry: String, active: Boolean,
});
const scopeId = useId();
const viewer = ref(null);
const analysis = ref(null), reviewFile = ref('');
const reviewFiles = ref([]), filesLoading = ref(false), filesTruncated = ref(false), filesError = ref('');
const reviewContext = computed(() => reviewFile.value ? { pid: props.pid, file: reviewFile.value } : { pid: props.pid });
const sourceReview = computed(() => validReview(analysis.value?.review) ? analysis.value.review : null);
const fileRequest = new AbortController();
onMounted(loadReviewFiles);
onBeforeUnmount(() => fileRequest.abort());

async function loadReviewFiles() {
  if (filesLoading.value) return;
  filesLoading.value = true;
  filesError.value = '';
  try {
    const result = await api.aiReviewFiles(props.pid, fileRequest.signal);
    if (fileRequest.signal.aborted) return;
    reviewFiles.value = result.files || [];
    filesTruncated.value = Boolean(result.truncated);
  } catch (error) {
    if (!fileRequest.signal.aborted) filesError.value = error.message;
  } finally {
    if (!fileRequest.signal.aborted) filesLoading.value = false;
  }
}

function validReview(review) {
  return Boolean(review?.release && review.entry && review.release === props.release &&
    (!props.entry || review.entry === props.entry) && Array.isArray(review.findings) &&
    (review.file || '') === reviewFile.value);
}
function coverageText(coverage) {
  if (!coverage) return '';
  const partial = coverage.files_partial ? `，${coverage.files_partial} 个文件仅检查部分代码` : '';
  return `${coverage.partial ? '部分覆盖' : '已检查'} · ${coverage.files_reviewed} / ${coverage.files_total} 个代码文件${partial}`;
}
const coverageLabels = { reviewed: '已检查', partial: '部分检查', skipped: '已跳过', excluded: '不在检查范围' };
function coverageStatus(status) { return coverageLabels[status] || status; }
function jump(finding) { return viewer.value?.focusFinding(finding); }
</script>

<style scoped>
.review-scope { display:flex; flex-wrap:wrap; align-items:center; gap:8px; min-width:0; font-size:13px }
.review-scope .select { width:auto; min-width:min(180px,100%); max-width:100%; text-overflow:ellipsis }
.task-source-viewer { margin-top:8px }
.review-report { min-width:0; padding:12px 14px; border:1px solid var(--line); border-radius:var(--radius); background:var(--panel-soft) }
.review-report summary { cursor:pointer }
.review-report > summary > .hint { margin-left:12px }
.review-report .ai-answer { margin:10px 0; line-height:1.65; white-space:pre-wrap; overflow-wrap:anywhere }
.review-index { list-style:none; margin:12px 0; padding:0; display:grid; gap:5px }
.review-link { width:100%; display:flex; align-items:baseline; gap:10px; padding:8px 10px; text-align:left; color:var(--ink); border:1px solid var(--line); background:var(--panel); border-radius:6px; cursor:pointer }
.review-link:hover,.review-link:focus-visible { border-color:var(--brand) }
.review-priority { flex:none; font-size:12px; color:var(--muted) }
.review-priority.high { color:var(--danger) }.review-priority.medium { color:var(--brand) }
.review-location { display:inline-flex; align-items:center; gap:5px; color:var(--muted-strong); font-size:12px; margin-left:auto; overflow-wrap:anywhere }
.review-link:is(:hover,:focus-visible) .review-location { color:var(--brand-strong) }
.review-link strong { overflow-wrap:anywhere }
.review-coverage { font-size:12px; color:var(--muted); margin-top:8px }
.review-coverage ul { margin:8px 0; padding:0 6px; list-style:none; max-height:190px; overflow:auto }
.review-coverage li { padding:4px 0; display:flex; flex-wrap:wrap; justify-content:space-between; gap:8px; border-bottom:1px solid var(--line); overflow-wrap:anywhere }
@media(max-width:640px){.review-link { flex-wrap:wrap }.review-location { flex-basis:100%; margin-left:0 }.review-report > summary > .hint { display:block; margin:4px 0 0 }}
</style>
