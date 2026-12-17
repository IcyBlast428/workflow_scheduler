<template>
  <div class="location">
    <span v-if="location">任务调用位置 <b>{{ location.file }}</b> 第 {{ location.line }} 行</span>
    <span v-else-if="frame">堆栈末帧 <b>{{ frame.path.split('/').at(-1) }}</b> 第 {{ frame.line }} 行</span>
    <button v-if="location" type="button" :disabled="reading" :aria-expanded="expanded" @click="toggleSource">
      {{ reading ? '正在核对版本…' : expanded ? '收起代码' : '查看对应代码' }}
    </button>
    <span v-if="streak" role="status">{{ streak }}</span>
    <button v-else type="button" :disabled="checking" @click="checkStreak">{{ checking ? '正在读取…' : '查看连续失败次数' }}</button>
  </div>
  <p v-if="expanded && notice" role="status">{{ notice }}</p>
  <pre v-if="expanded && excerpt.length" class="excerpt" aria-label="执行版本代码片段"><span
    v-for="row in excerpt" :key="row.number" :class="{target:row.number === location.line}"><i>{{ row.number }}</i>{{ row.text }}</span></pre>
</template>

<script setup>
import { computed, ref } from 'vue';
import { api } from '../api.js';
import { taskFrame } from '../logStructure.js';
import { resultTone } from '../recentMatrixData.js';

const props = defineProps({ trace: Object, record: Object, runId: String });
const location = computed(() => taskFrame(props.trace, props.record));
const frame = computed(() => props.trace?.frames.at(-1));
const expanded = ref(false), reading = ref(false), notice = ref(''), excerpt = ref([]);
const checking = ref(false), streak = ref('');

async function toggleSource() {
  expanded.value = !expanded.value;
  if (!expanded.value || excerpt.value.length) return;
  const {file, line} = location.value;
  const version = props.record.code_version;
  reading.value = true;
  notice.value = '';
  try {
    const source = await api.taskSource(props.record.pid, file);
    const release = version.task_release;
    const entry = file === version.entry;
    const hash = entry && version.entry_sha256;
    if (source.path !== file || (release && source.release !== release) ||
        (hash && source.sha256 !== hash) || (!release && !hash)) {
      notice.value = '无法确认文件与执行版本一致，请以原始堆栈为准。';
      return;
    }
    if (source.kind !== 'text') throw new Error();
    const lines = source.content.split('\n');
    if (line > lines.length) throw new Error();
    const start = Math.max(0, line - 4);
    excerpt.value = lines.slice(start, line + 3).map((text, i) => ({number: start + i + 1, text}));
  } catch {
    notice.value = '无法读取对应代码，请核对文件和访问权限。';
  } finally {
    reading.value = false;
  }
}

async function checkStreak() {
  checking.value = true;
  try {
    const { tasks } = await api.taskRecentResults([props.record.pid]);
    const records = tasks.find(task => task.pid === props.record.pid)?.records || [];
    const index = records.findIndex(record => record.run_id === props.runId);
    if (index < 0 || resultTone(records[index]) !== 'failed') {
      streak.value = '最近 10 次结果中未匹配到本次失败';
      return;
    }
    let end = index;
    while (resultTone(records[end]) === 'failed') end++;
    streak.value = '截至本次连续失败或超时 ' + (end === records.length ? '至少 ' : '') + (end - index) + ' 次';
  } catch {
    streak.value = '暂时无法读取最近结果';
  } finally {
    checking.value = false;
  }
}
</script>

<style scoped>
.location { display: flex; gap: 6px 16px; align-items: center; flex-wrap: wrap; font-size: 13px; overflow-wrap: anywhere; }
.location button { border: 0; padding: 3px 0; color: var(--brand-strong); background: transparent; }
.location button:hover { text-decoration: underline; }
.excerpt { margin: 0; background: var(--panel-soft); border-radius: var(--radius); overflow: auto; max-height: 220px; padding: 6px 0; font: 13px/1.65 var(--mono); }
.excerpt span { display: block; min-width: max-content; }
.excerpt i { display: inline-block; min-width: 6ch; margin-right: 2ch; text-align: right; color: var(--muted); font-style: normal; user-select: none; }
.excerpt .target { background: var(--danger-soft); color: var(--danger); }
</style>
