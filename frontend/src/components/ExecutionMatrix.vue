<template>
  <section class="matrix-page">
    <div class="matrix-toolbar surface-card">
      <div class="matrix-heading">
        <h2>任务执行矩阵</h2>
        <button class="btn matrix-filter-toggle" :aria-expanded="filtersOpen" aria-controls="matrix-filters"
          @click="filtersOpen = !filtersOpen">{{ filtersOpen ? '收起筛选' : '筛选' }}</button>
      </div>
      <div id="matrix-filters" class="matrix-filters" :class="{ 'is-open': filtersOpen }">
        <input type="search" class="input task-search" v-model="search" aria-label="搜索任务" placeholder="搜索任务名或编号" />
        <select class="select" v-model="displayMode" aria-label="矩阵视图" @change="savePreferences()">
          <option value="2d">二维时间图</option><option value="3d">三维矩阵</option>
        </select>
        <select class="select" aria-label="分类" v-model="category">
          <option value="">全部分类</option>
          <option v-if="category && !allGroups.includes(category)" :value="category">{{ category }}</option>
          <option v-for="group in allGroups" :key="group" :value="group">{{ group }}</option>
        </select>
        <select class="select" aria-label="时间" v-model="timeWindow">
          <option value="day">全天</option><option value="360">最近 6 小时</option><option value="60">最近 1 小时</option>
        </select>
        <input class="input" type="date" aria-label="日期" v-model="date" :max="data?.server_time.slice(0,10)"
          :min="minDate" @change="changeDate" />
        <label class="checkbox-row"><input type="checkbox" v-model="live" @change="changeMode">实时跟随今天</label>
        <label class="checkbox-row"><input type="checkbox" v-model="onlyAbnormal">仅看异常</label>
        <button class="btn" :disabled="loading" @click="load(true)">{{ loading ? '刷新中…' : '刷新' }}</button>
        <button class="btn subtle clear-filters" :disabled="!filtered" @click="clearFilters"><ActionIcon name="close" />清空筛选</button>
      </div>
      <LoadingStatus class="matrix-loading" :active="loading && !data" label="正在读取执行矩阵…" />
    </div>
    <div v-if="error" class="matrix-notice" role="alert">
      {{ error }} <span v-if="data">当前显示 {{ data.date }} 的数据。</span>
      <button class="btn" :disabled="loading" @click="load(true)">重试</button>
    </div>
    <template v-if="visibleData">
      <section class="matrix-summary surface-card" aria-label="当前范围概览">
        <div class="scope">
          <strong>{{ data.date }} · {{ windowName }}</strong>
          <span>{{ live ? '更新于 ' + data.server_time.slice(11, 19) : '自动刷新已暂停' }} · UTC+8</span>
        </div>
        <dl>
          <div data-metric="completed"><dt>已结束</dt><dd>{{ summary.completed }}</dd></div>
          <div data-metric="running"><dt>执行中</dt><dd>{{ summary.running }}</dd></div>
          <div data-metric="abnormal" :class="{ alert: summary.abnormal }"><dt>异常次数</dt><dd>{{ summary.abnormal }}</dd></div>
          <div data-metric="affected"><dt>异常任务</dt><dd>{{ summary.affected }}</dd></div>
        </dl>
        <button type="button" class="btn locate-issue" :disabled="!summary.affected" @click="locateIssue">定位异常任务</button>
        <small v-if="onlyAbnormal">概览保留当前范围的全部统计。下方仅展示含失败、超时、中断、跳过、错过调度或未知状态的记录。</small>
      </section>
      <p class="matrix-notice" v-if="data.aggregated">
        每 {{ data.bucket_minutes }} 分钟合并一次。按每片最后完成时间筛选并归入小时，次数包含整片记录。
      </p>
      <div class="matrix-notice" v-for="warning in data.warnings" :key="warning">{{ warning }}</div>
      <MatrixHeatmap v-if="displayMode === '2d'" ref="heatmap" :data="visibleData" :key="filterKey"
        :selected-pid="selectedPid" :selected-record="selectedRecord" :only-abnormal="onlyAbnormal" :filtered="filtered"
        @task="$emit('task', $event)" @select="selectRecord" />
      <div v-show="displayMode === '3d'" class="matrix-surface">
        <div class="matrix-legend glass-surface glass-floating"><span v-for="item in legend" :key="item[0]"><i :class="item[0]"></i>{{ item[1] }}</span></div>
        <canvas ref="canvas" aria-label="任务执行三维视图，可通过下方任务选择框查看任务及执行记录"></canvas>
        <MatrixTooltip ref="sceneTip" />
        <div v-if="!visibleData.tasks.length" class="matrix-empty">{{ onlyAbnormal ? '当前范围没有异常执行' : '没有匹配的任务' }}</div>
        <div v-else-if="!visibleData.records.length && !visibleData.active.length && !visibleData.pending.length" class="matrix-empty matrix-empty-small">当前范围暂无执行记录</div>
        <div v-if="selectedTask" class="matrix-selection glass-surface glass-floating"><strong>{{ selectedTask.name }}</strong></div>
        <div class="matrix-surface-note glass-surface glass-floating">时间由左向右 · 00:00 → {{ data.date === data.server_time.slice(0, 10) ? '当前 → 未来 2 小时内的计划' : '24:00' }}</div>
        <div class="matrix-camera-bar glass-surface glass-floating"><span>按住 Alt：左键旋转 · 右键向右放大、向左缩小 · 中键平移</span><button class="btn" @click="scene?.restore()" @keydown="scene?.keyboard($event)" title="键盘：Alt + 方向键旋转，Alt + 加减号缩放">恢复全景</button></div>
      </div>
      <div class="matrix-details" v-if="visibleData.tasks.length" :class="{ idle: !selectedTask }">
        <section class="matrix-card surface-card matrix-locator">
          <h3>任务定位 <small>{{ visibleData.tasks.length }} 个任务 · {{ groups.length }} 个类别</small></h3>
          <select class="select" aria-label="选择任务" v-model="selectedPid" @change="selectTask">
            <option value="">选择任务…</option>
            <optgroup v-for="group in groups" :key="group.name" :label="group.name + ' (' + group.tasks.length + ')'">
              <option v-for="task in group.tasks" :key="task.pid" :value="task.pid">{{ task.name || task.pid }}</option>
            </optgroup>
          </select>
          <template v-if="selectedTask">
            <p>{{ selectedTask.group }} · {{ selectedTask.invalid ? '配置异常' : !selectedTask.configured ? '尚未配置调度策略' : selectedTask.enabled ? '调度已启用' : '调度未运行' }}</p>
            <button class="btn subtle" @click="$emit('task', selectedPid)"><ActionIcon name="task" />任务详情</button>
            <label v-if="displayMode === '3d'" class="matrix-focus"><input type="checkbox" v-model="focus">突出所选任务</label>
          </template>
          <p v-else>选择任务后，可按时间浏览该任务的执行轨迹。</p>
        </section>

        <section ref="currentPanel" class="matrix-card matrix-current surface-card" aria-label="所选记录" v-if="selectedTask">
          <h3>所选记录 <small>{{ selectedTask.name || selectedPid }}</small></h3>
          <template v-if="selectedRecord">
            <div class="record-heading" aria-live="polite">
              <span class="matrix-status" :class="selectedRecord.status">{{ statusLabel(selectedRecord.status) }}</span>
              <strong>{{ recordAggregated ? '片内最后完成 ' : '' }}{{ selectedRecord.time.slice(11, 19) }}</strong>
            </div>
            <template v-if="recordAggregated">
              <p>{{ displayDateTime(selectedRecord.start_time) }} — {{ displayDateTime(selectedRecord.end_time) }}</p>
              <p class="bucket-details">
                <span>共 {{ selectedRecord.count }} 次</span>
                <span>成功 {{ selectedRecord.success || 0 }}</span>
                <span>异常 {{ abnormalCount(selectedRecord) }}</span>
                <span v-if="selectedRecord.failed">失败 {{ selectedRecord.failed }}（含超时 {{ selectedRecord.timed_out || 0 }}）</span>
                <span v-if="selectedRecord.cancelled">取消 {{ selectedRecord.cancelled }}</span>
                <span v-if="selectedRecord.interrupted">中断 {{ selectedRecord.interrupted }}</span>
                <span v-if="selectedRecord.skipped">跳过 {{ selectedRecord.skipped }}</span>
                <span v-if="selectedRecord.missed">错过 {{ selectedRecord.missed }}</span>
              </p>
            </template>
            <p v-else-if="selectedRecord.status === 'pending'">{{ displayDateTime(selectedRecord.time) }} 为下次计划时间，实际执行时间以调度结果为准。</p>
            <template v-else>
              <p>开始 {{ displayDateTime(selectedRecord.start_time) }}<template v-if="selectedRecord.end_time"> · 结束 {{ displayDateTime(selectedRecord.end_time) }}</template></p>
              <p v-if="selectedRecord.duration != null">耗时 {{ selectedRecord.duration.toFixed(2) }} 秒</p>
            </template>
            <button v-if="isRun(selectedRecord)" class="btn subtle" @click="$emit('execution', selectedRecord.run_id)"><ActionIcon name="log" />执行详情</button>
            <button v-else-if="selectedRecord.end_time" class="btn subtle" @click="$emit('logs', selectedRecord)"><ActionIcon name="log" />查看{{ recordAggregated ? '该时间段' : '原始' }}日志</button>
          </template>
          <p v-else>选择一条执行记录，查看状态和时间。</p>
        </section>

        <section v-if="selectedTask" class="matrix-card surface-card">
          <h3>任务执行轨迹 <small>{{ taskRecords.length }} 条</small></h3>
          <div class="matrix-record-list" ref="recordList">
            <button v-for="record in listedRecords" :key="record.key" :class="{ chosen: selectedKey === record.key }"
              :aria-pressed="selectedKey === record.key" @click="selectRecord(record, true)">
              <i :class="record.status"></i>
              <span>{{ record.time.slice(11,19) }} · {{ statusLabel(record.status) }}</span>
              <small v-if="record.count > 1">{{ record.count }} 次</small>
            </button>
            <button v-if="taskRecords.length > recordLimit" class="btn subtle" @click="recordLimit += 200"><ActionIcon name="down" />显示更多记录（已显示 {{ recordLimit }} 片）</button>
            <p v-if="!taskRecords.length">当前范围暂无执行记录或计划。</p>
          </div>
        </section>
      </div>
    </template>
  </section>
</template>

<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import ActionIcon from './ActionIcon.vue';
import { displayDateTime } from '../timebase';
import { timelineView, heatmapRows, abnormalCount } from '../heatmapData.js';
import MatrixHeatmap from './MatrixHeatmap.vue';
import MatrixTooltip from './MatrixTooltip.vue';
import { ref, shallowRef, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue';
import {useRefreshLoop} from '../composables/useRefreshLoop.js';
import { api } from '../api';
import LoadingStatus from './LoadingStatus.vue';
import { createMatrixScene, layoutTasks } from '../executionMatrixScene';
import { statusLabel } from '../executionLabels';
import { readPreference, writePreference, mergeMatrixSnapshot, matrixQuery, matrixViewMode } from '../workspacePreferences';
const props = defineProps({userKey:{type:String,default:''},active:Boolean});
defineEmits(['task', 'execution', 'logs']);
const canvas = ref(null), sceneTip = ref(null), data = shallowRef(null);
const date = ref(''), loading = ref(false), error = ref('');
const selectedPid = ref(''), selectedKey = ref('');
const focus = useViewPreference('timeline.focus', false);
const filtersOpen = useViewPreference('timeline.filters', false);
const recordLimit=ref(200);
const displayMode=ref(matrixViewMode());
const live=ref(true),category=ref(''),timeWindow=ref('day'),onlyAbnormal=ref(false);
const preferenceKey=()=>`wfs:matrix:${props.userKey || 'anonymous'}`;
let savedCamera;
function restorePreferences(){const value=readPreference(preferenceKey(),{});displayMode.value=matrixViewMode(value.displayMode);category.value=typeof value.category==='string'?value.category:'';timeWindow.value=['day','360','60'].includes(value.timeWindow)?value.timeWindow:'day';onlyAbnormal.value=Boolean(value.onlyAbnormal);savedCamera=value.orientation==='horizontal-time-v1'?value.camera:undefined;scene?.setCamera(savedCamera);}
function savePreferences(camera=scene?.getCamera()){writePreference(preferenceKey(),{orientation:'horizontal-time-v1',displayMode:displayMode.value,category:category.value,timeWindow:timeWindow.value,onlyAbnormal:onlyAbnormal.value,camera});}
let scene=null,serial=0,disposed=false,inFlight=false;
const allGroups=computed(()=>[...new Set((data.value?.tasks || []).map(task=>task.group))]);
const search = ref(''), heatmap = ref(null), currentPanel = ref(null), recordList = ref(null);
const filtered = computed(() => Boolean(search.value || category.value || onlyAbnormal.value || timeWindow.value !== 'day'));
const filterKey = computed(() => JSON.stringify([data.value?.date, category.value, timeWindow.value, onlyAbnormal.value, search.value]));
const windowName = computed(() => ({ day: '全天', 360: '最近 6 小时', 60: '最近 1 小时' })[timeWindow.value]);
const visibleData = computed(() => timelineView(data.value, {
  category: category.value, timeWindow: timeWindow.value, search: search.value, onlyAbnormal: onlyAbnormal.value,
}));
const summary = computed(() => visibleData.value?.summary);
const groups = computed(() => layoutTasks(visibleData.value?.tasks || []).groups);
const selectedTask = computed(() => visibleData.value?.tasks.find(task => task.pid === selectedPid.value));
const taskRecords = computed(() => {
  if (!selectedTask.value) return [];
  const { records, active, pending } = visibleData.value;
  return [...records, ...active, ...pending].filter(item => item.pid === selectedPid.value)
    .sort((a, b) => b.time.localeCompare(a.time) || (b.query_end || '').localeCompare(a.query_end || '')
      || (b.run_id || '').localeCompare(a.run_id || ''));
});
const selectedRecord = computed(() => taskRecords.value.find(record => record.key === selectedKey.value));
const listedRecords = computed(() => {
  const rows = taskRecords.value.slice(0, recordLimit.value);
  // Selecting an older hour should not require mounting thousands of buttons.
  if (selectedRecord.value && !rows.includes(selectedRecord.value)) rows.unshift(selectedRecord.value);
  return rows;
});
const recordAggregated = computed(() => {
  const record = selectedRecord.value;
  return record && (record.count > 1 || (data.value.aggregated && !record.run_id && record.status !== 'pending'));
});
function clearFilters() {
  category.value = search.value = selectedPid.value = selectedKey.value = '';
  timeWindow.value = 'day';
  onlyAbnormal.value = false;
}
function selectTask() {
  selectedKey.value = '';
  heatmap.value?.reveal(selectedPid.value);
}
async function selectRecord(record, reveal = false) {
  selectedPid.value = record.pid;
  selectedKey.value = record.key || '';
  if (reveal) {
    const hour = record.status === 'pending' ? undefined : Number(record.time.slice(11, 13));
    await heatmap.value?.reveal(record.pid, hour);
  }
  await nextTick();
  const list = recordList.value;
  const chosen = list?.querySelector('.chosen');
  if (chosen) list.scrollTop = chosen.offsetTop - (list.clientHeight - chosen.offsetHeight) / 2;
  currentPanel.value?.scrollIntoView({ block: 'nearest' });
}
function locateIssue() {
  const view = visibleData.value;
  const latest = new Map();
  for (const record of view.records) {
    if (!abnormalCount(record)) continue;
    const hour = Number(record.time.slice(11, 13));
    latest.set(record.pid, Math.max(hour, latest.get(record.pid) ?? -1));
  }
  const tasks = view.tasks.filter(task => latest.has(task.pid));
  if (!tasks.length) return;
  const index = tasks.findIndex(task => task.pid === selectedPid.value);
  const task = tasks[(index + 1) % tasks.length];
  const [row] = heatmapRows({ ...view, tasks: [task] }, 1);
  selectRecord(row.cells[latest.get(task.pid)].record, true);
}
const minDate=computed(()=>{if(!data.value)return '';const value=new Date(`${data.value.server_time.slice(0,10)}T12:00:00Z`);value.setUTCDate(value.getUTCDate()-89);return value.toISOString().slice(0,10);});
const legend=['success','running','failed','timed_out','interrupted','skipped','missed','pending','queued','cancelled','unknown'].map(status=>[status,statusLabel(status)]);
const isRun=record=>record.inspectable && /^[a-f0-9]{32}$/.test(record.run_id||'');
function updateScene() {
  if (displayMode.value === '3d') scene?.update(visibleData.value, selectedPid.value, focus.value, selectedKey.value);
}
function previewMark(record, pointer) {
  if (!canvas.value || !sceneTip.value) return;
  canvas.value.style.cursor = record ? 'pointer' : '';
  if (!record) return sceneTip.value.hide();
  const task = visibleData.value.tasks.find(item => item.pid === record.pid);
  const amount = record.count > 1 ? ' · 共 ' + record.count + ' 次' : '';
  sceneTip.value.show(canvas.value, {
    title: task?.name || record.pid,
    detail: record.key ? statusLabel(record.status) + amount : task?.group,
    tone: abnormalCount(record) ? 'failed' : record.status === 'success' ? 'success' : '',
    meta: record.time || record.pid,
  }, pointer);
}
function ensureScene() {
  if (displayMode.value !== '3d' || scene || !canvas.value) return;
  scene = createMatrixScene(canvas.value, record => {
    selectedPid.value = record.pid;
    selectedKey.value = record.key || '';
  }, { camera: savedCamera, onCamera: savePreferences, onHover: previewMark });
}
async function load(force=false){
  if(disposed||inFlight&&!force)return;
  const current=++serial;inFlight=true;if(!data.value || force===true)loading.value=true;
  try{
    const result=await api.executionMatrix(matrixQuery(live.value,date.value,data.value?.cursor||''));
    if(disposed||current!==serial)return;
    if (data.value?.date !== result.date || data.value?.bucket_minutes !== result.bucket_minutes) selectedKey.value = '';
    data.value = mergeMatrixSnapshot(data.value, result);
    date.value = result.date;
    error.value = '';
    await nextTick();
    ensureScene();
    updateScene();
  }catch(exc){if(!disposed&&current===serial)error.value=exc.message||'暂时无法读取执行矩阵。';return false;}
  finally{if(current===serial){loading.value=false;inFlight=false;}}
}
function refresh(event){if(props.active)load(event?.detail?.silent!==true);}
function changeDate() {
  if (!date.value) { date.value = data.value?.date || ''; return; }
  live.value = false;
  load(true);
}
function changeMode() { load(true); }
watch(visibleData, view => {
  if (view && selectedPid.value && !selectedTask.value) selectedPid.value = '';
  if (!selectedRecord.value) selectedKey.value = '';
});
watch([selectedPid, selectedKey, focus, search], updateScene);
watch(displayMode, async () => {
  sceneTip.value?.hide();
  await nextTick();
  ensureScene();
  updateScene();
  if (selectedPid.value) heatmap.value?.reveal(selectedPid.value, Number(selectedRecord.value?.time.slice(11, 13)));
});
watch([category,timeWindow,onlyAbnormal],()=>{updateScene();savePreferences();});
watch(()=>props.userKey,restorePreferences,{immediate:true});
watch(selectedPid,()=>{recordLimit.value=200;});
useRefreshLoop({load,enabled:()=>props.active,interval:()=>live.value?10000:0});
onMounted(()=>{window.addEventListener('wfs:matrix-refresh',refresh);});
onBeforeUnmount(()=>{disposed=true;++serial;window.removeEventListener('wfs:matrix-refresh',refresh);scene?.dispose();});
</script>
<style scoped>
.matrix-page {
  --matrix-grid: #70849b;
  --matrix-label: #202d3d;
  --matrix-symbol: var(--ink);
  --matrix-badge-ink: #172a28;
  --matrix-success: #40cf88;
  --matrix-failed: #f16d78;
  --matrix-running: #f6cf54;
  --matrix-pending: #9cacbf;
  --matrix-queued: #bdc8d6;
  --matrix-cancelled: #91a1b7;
  --matrix-timed_out: #e45364;
  --matrix-interrupted: #ae8ad8;
  --matrix-skipped: #8897aa;
  --matrix-missed: #a397c1;
  --matrix-unknown: #a397c1;
}
:global(:root[data-theme='light'] .matrix-page) {
  --matrix-grid: #8a8276;
  --matrix-label: var(--panel-soft);
  --matrix-symbol: #fff;
  --matrix-badge-ink: #fff;
  --matrix-success: #21764d;
  --matrix-failed: #ab3246;
  --matrix-running: #94600d;
  --matrix-pending: #5c6979;
  --matrix-queued: #576b7f;
  --matrix-cancelled: #53665d;
  --matrix-timed_out: #a92f45;
  --matrix-interrupted: #7247a4;
  --matrix-skipped: #5f7084;
  --matrix-missed: #675481;
  --matrix-unknown: #675481;
}
.success { --matrix-marker: var(--matrix-success); }
.failed { --matrix-marker: var(--matrix-failed); }
.running { --matrix-marker: var(--matrix-running); }
.queued { --matrix-marker: var(--matrix-queued); }
.cancelled { --matrix-marker: var(--matrix-cancelled); }
.timed_out { --matrix-marker: var(--matrix-timed_out); }
.interrupted { --matrix-marker: var(--matrix-interrupted); }
.skipped { --matrix-marker: var(--matrix-skipped); }
.missed { --matrix-marker: var(--matrix-missed); }
.matrix-legend i, .matrix-record-list i, .matrix-status {
  background: var(--matrix-marker, var(--matrix-unknown));
}
.pending { --matrix-marker: transparent; border: 1px solid var(--matrix-pending); }
.matrix-page { display: grid; gap: 14px; grid-template-columns: minmax(0, 1fr); }
.matrix-toolbar { position: relative; }
.matrix-heading, .matrix-filters, .record-heading, .matrix-focus { display: flex; gap: 10px; align-items: center; }
.matrix-heading { justify-content: space-between; }
.matrix-heading h2, .matrix-card h3 { margin: 0; color: var(--ink-strong); font-size: 16px; font-weight: 600; }
.matrix-filter-toggle { display: none; }
.matrix-filters { flex-wrap: wrap; margin-top: 12px; }
.matrix-filters > *, .matrix-summary .btn { min-height: 36px; font-size: 13px; }
.matrix-filters .input, .matrix-filters .select, .matrix-page .btn { padding-block: 6px; }
.matrix-filters .input, .matrix-filters .select { min-width: 0; width: auto; }
.matrix-filters .select { max-width: 160px; }
.matrix-filters .task-search { flex: 1 1 164px; max-width: 300px; }
.matrix-filters label { white-space: nowrap; }
.matrix-toolbar .matrix-loading { position:absolute; bottom:0; left:0; right:0; height:3px; padding:0; pointer-events:none; }
.matrix-loading :deep(.loading-status-content > span) { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }

.matrix-summary {
  display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: 10px 24px;
  padding-block: 14px; font-size: 13px; font-variant-numeric: tabular-nums;
}
.matrix-summary .scope { display: grid; gap: 4px; }
.matrix-summary .scope span, .matrix-summary small, .matrix-card small { font-size: 12px; color: var(--muted); font-weight: 400; }
.matrix-summary dl { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); margin: 0; }
.matrix-summary dl > div { padding-left: clamp(12px, 1.5vw, 24px); border-left: 1px solid var(--line); }
.matrix-summary dt { color: var(--muted-strong); font-size: 12px; }
.matrix-summary dd { margin: 1px 0 0; font-size: 19px; font-weight: 600; overflow-wrap: anywhere; }
.matrix-summary .alert dd { color: var(--danger); }
.matrix-summary small { grid-column: 1 / -1; }
.matrix-notice { margin: 0; color: var(--muted-strong); font-size: 13px; overflow-wrap: anywhere; }
.matrix-notice[role='alert'] { background: var(--danger-soft); padding: 8px 14px; border-radius: var(--radius); }

.matrix-details { display: grid; grid-template-columns: 1fr 1.25fr 1fr; gap: 14px; }
.matrix-details.idle { grid-template-columns: minmax(0,1fr); }
.matrix-card { min-width: 0; overflow-wrap: anywhere; }
.matrix-card h3 { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 10px; margin-bottom: 12px; }
.matrix-card p { color: var(--muted-strong); font-size: 13px; line-height: 1.65; margin: 10px 0; }
.matrix-card .select { width: 100%; min-width: 0; }
.idle .matrix-locator { display: flex; align-items: center; flex-wrap: wrap; gap: 10px 18px; }
.idle h3, .idle p { margin: 0; }
.idle .select { width: min(100%, 300px); }
.matrix-focus { display: inline-flex; margin: 8px; font-size: 12px; }
.matrix-status { padding: 4px 9px; border-radius: 5px; color: var(--matrix-badge-ink); font-size: 12px; }
.matrix-status.pending { color: var(--ink); }
.matrix-current { scroll-margin-block: 14px; font-variant-numeric: tabular-nums; }
.bucket-details { display: flex; flex-wrap: wrap; gap: 4px 14px; }
.matrix-record-list { max-height: 205px; overflow: auto; position: relative; }
.matrix-record-list button:not(.btn) {
  display: flex; align-items: center; gap: 9px; width: 100%; padding: 8px 10px; min-height: 36px;
  color: var(--ink); background: transparent; border: 0; border-bottom: 1px solid var(--line); font-size: 13px;
  font-variant-numeric: tabular-nums; text-align: left;
}
.matrix-record-list small { margin-left: auto; }
.matrix-record-list button:not(.btn):hover { background: var(--row-hover); }
.matrix-record-list .btn { margin-block: 6px; white-space: normal; }
.matrix-record-list button.chosen { color: var(--brand-strong); background: var(--brand-soft); border-radius: 5px; }
@media (max-width: 900px) {
  .matrix-details { grid-template-columns: minmax(0,1fr); }
  .matrix-current { order: -1; }
  .matrix-summary { grid-template-columns: minmax(0,1fr) auto; }
  .matrix-summary dl { grid-row: 2; grid-column: 1 / -1; }
  .matrix-summary dl > div:first-child { padding-left: 0; border: 0; }
}
@media (max-width: 760px) {
  .matrix-toolbar, .matrix-card, .matrix-summary { padding: 12px; }
  .matrix-filter-toggle { display: inline-flex; }
  .matrix-filters:not(.is-open) { display: none; }
  .matrix-filters { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 8px; }
  .matrix-filters .select, .matrix-filters .input { width: 100%; max-width: none; padding-inline-start: 8px; }
  .task-search { grid-column: 1 / -1; }
  .matrix-summary { column-gap: 8px; }
  .matrix-summary .btn { padding-inline: 8px; font-size: 12px; }
  .matrix-summary dd { font-size: 16px; }
  .matrix-summary dl > div { padding-left: 8px; }
}
@media (max-width: 360px) {
  .matrix-filters { grid-template-columns: minmax(0,1fr); }
  .matrix-summary dl { grid-template-columns: repeat(2,minmax(0,1fr)); row-gap: 8px; }
  .matrix-summary dl > div:nth-child(odd) { padding-left: 0; border: 0; }
}

.matrix-surface {
  position: relative; overflow: hidden; border: 1px solid var(--line); border-radius: var(--panel-radius);
  background: var(--panel) radial-gradient(var(--line) .7px, transparent .7px); background-size: 22px 22px;
}
.matrix-surface canvas { display: block; width: 100%; height: clamp(450px,62vh,780px); touch-action: none; }
.matrix-legend, .matrix-camera-bar { display: flex; align-items: center; flex-wrap: wrap; font-size: 12px; }
.matrix-legend { position: absolute; z-index: 1; left: 20px; top: 16px; pointer-events: none; }
.matrix-legend span { display: flex; gap: 7px; align-items: center; }
.matrix-legend i, .matrix-record-list i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; flex: none; }
.matrix-surface-note { position: absolute; left: 20px; font-size: 11px; color: var(--muted); pointer-events: none; }
.matrix-empty {
  position: absolute; left: 50%; top: 50%; transform: translate(-50%,-50%);
  padding: 12px; background: var(--panel); color: var(--muted); pointer-events: none;
}
.matrix-empty-small { top: auto; bottom: 40px; transform: translateX(-50%); font-size: 12px; white-space: nowrap; }
@media(max-width:900px) { .matrix-surface canvas { height: 460px; } }
.matrix-legend { max-width:calc(100% - 40px); padding:12px 16px; gap:12px 18px; border:1px solid var(--surface-glass-edge); }
.matrix-surface-note { padding:10px 14px; bottom:18px; max-width:calc(100% - 40px); border:1px solid var(--surface-glass-edge); }
.matrix-camera-bar { position:absolute; right:20px; bottom:18px; padding:8px 10px 8px 16px; gap:12px; border:1px solid var(--surface-glass-edge); font-size:11px; }
.matrix-camera-bar .btn { min-height:var(--compact-height); padding:5px 10px; }
.matrix-selection { position:absolute; right:20px; top:112px; max-width:min(340px,calc(100% - 40px)); padding:14px 18px; display:grid; gap:6px; border:1px solid var(--surface-glass-edge); pointer-events:none; }
.matrix-selection strong { font-size:13px; overflow-wrap:anywhere; }
@media (max-width:1100px) { .matrix-camera-bar span { display:none; } .matrix-surface-note { max-width:calc(100% - 150px); } }
@media (max-width:560px) { .matrix-legend { top:12px; left:12px; max-width:calc(100% - 24px); padding:10px 12px; gap:8px 12px; font-size:11px; } .matrix-selection { right:12px; top:auto; bottom:90px; } .matrix-camera-bar { right:12px; bottom:12px; padding:6px; } .matrix-surface-note { left:12px; bottom:12px; padding:8px 10px; } }
</style>
