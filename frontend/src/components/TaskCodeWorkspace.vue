<template>
  <p v-if="tab === 'optimization'" class="observed-runtime" aria-label="实测耗时"><strong>实测耗时</strong>{{ runtimeSummary }}</p>
  <AiAnalysis kind="optimization" title="AI 分析任务优化建议" :context="{ pid }">
    <template #result="{ job, answer, savedTime }">
      <template v-if="job?.review || job?.status === 'done'">
        <details v-if="validReview(job.review) && (job.status === 'done' || job.review.findings.length)" class="review-report" :open="tab === 'optimization'">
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
                <span class="review-location mono">{{ lineLocation(finding) }} ↗</span>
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
          <p v-if="job.model || savedTime" class="hint review-meta">{{ job.model }}<template v-if="savedTime"> · 保存于 {{ savedTime }}（UTC+8）</template></p>
        </details>
        <p v-else-if="job.review && !validReview(job.review)" class="inline-alert warning" role="status">建议对应的代码版本或入口已变化，请刷新任务详情后检查分析更新。</p>
        <div v-else-if="job.status === 'done' && answer" class="review-report"><MarkdownContent class="ai-answer" :content="answer" /><p v-if="savedTime" class="hint">保存于 {{ savedTime }}（UTC+8）</p></div>
      </template>
      <TaskSourceViewer v-if="sourceOpened" v-show="tab === 'source'" ref="viewer" :pid="pid"
        :review="validReview(job?.review) ? job.review : null" :show-loading-status="false" @loading="emit('loading', $event)" />
    </template>
  </AiAnalysis>
</template>

<script setup>
import { nextTick, ref, watch } from 'vue';
import AiAnalysis from './AiAnalysis.vue';
import MarkdownContent from './MarkdownContent.vue';
import TaskSourceViewer from './TaskSourceViewer.vue';
import { lineLocation, priorityName } from '../codeReview';

const props = defineProps({
  pid: { type: String, required: true },
  release: String, entry: String, tab: String, runtimeSummary: String,
  openSource: { type: Function, required: true },
});
const emit = defineEmits(['loading']);
const viewer = ref(null), sourceOpened = ref(false);
watch(() => props.tab, tab => { if (tab === 'source') sourceOpened.value = true; }, { immediate: true });

function validReview(review) {
  return Boolean(review?.release && review.entry && review.release === props.release &&
    (!props.entry || review.entry === props.entry) && Array.isArray(review.findings));
}
function coverageText(coverage) {
  if (!coverage) return '';
  const partial = coverage.files_partial ? `，${coverage.files_partial} 个文件仅检查部分代码` : '';
  return `${coverage.partial ? '部分覆盖' : '已检查'} · ${coverage.files_reviewed} / ${coverage.files_total} 个代码文件${partial}`;
}
const coverageLabels = { reviewed: '已检查', partial: '部分检查', skipped: '已跳过', excluded: '不在检查范围' };
function coverageStatus(status) { return coverageLabels[status] || status; }
async function jump(finding) {
  await props.openSource();
  await nextTick();
  if (props.tab === 'source') await viewer.value?.focusFinding(finding);
}
</script>

<style scoped>
.observed-runtime { margin:0 0 16px; color:var(--muted); line-height:1.7; font-variant-numeric:tabular-nums }
.observed-runtime strong { color:var(--ink); margin-right:8px }
.review-report { min-width:0; padding:12px 14px; border:1px solid var(--line); border-radius:var(--radius); background:var(--panel-soft) }
.review-report summary { cursor:pointer }
.review-report > summary > .hint { margin-left:12px }
.review-report .ai-answer { margin:10px 0; line-height:1.65; white-space:pre-wrap; overflow-wrap:anywhere }
.review-index { list-style:none; margin:12px 0; padding:0; display:grid; gap:5px }
.review-link { width:100%; display:flex; align-items:baseline; gap:10px; padding:8px 10px; text-align:left; color:var(--ink); border:1px solid var(--line); background:var(--panel); border-radius:6px; cursor:pointer }
.review-link:hover,.review-link:focus-visible { border-color:var(--brand) }
.review-priority { flex:none; font-size:12px; color:var(--muted) }
.review-priority.high { color:var(--danger) }.review-priority.medium,.review-location { color:var(--brand) }
.review-location { font-size:12px; margin-left:auto; overflow-wrap:anywhere }
.review-link strong { overflow-wrap:anywhere }.review-meta,.review-coverage { font-size:12px; color:var(--muted); margin-top:8px }
.review-coverage ul { margin:8px 0; padding:0 6px; list-style:none; max-height:190px; overflow:auto }
.review-coverage li { padding:4px 0; display:flex; flex-wrap:wrap; justify-content:space-between; gap:8px; border-bottom:1px solid var(--line); overflow-wrap:anywhere }
@media(max-width:640px){.review-link { flex-wrap:wrap }.review-location { flex-basis:100%; margin-left:0 }.review-report > summary > .hint { display:block; margin:4px 0 0 }}
</style>
