<template>
  <ModalShell :embedded="embedded" :open="Boolean(pid)" :label="reinstall ? '重装依赖' : '任务代码版本'"
    :panel-class="reinstall ? 'task-release-modal reinstall-modal' : 'task-release-modal'" @close="close">
    <header v-if="!embedded || preview" class="release-top" :class="embedded ? 'history-top' : 'modal-head'">
      <button v-if="embedded" ref="backButton" class="btn" type="button" :disabled="locked" @click="backToHistory">
        <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="m10 3-5 5 5 5"/></svg>
        返回版本列表
      </button>
      <div class="release-title">
        <h3 v-if="!embedded" :title="record?.task_name || candidate?.task_name || pid">{{ reinstall ? '重装依赖 · ' : '' }}{{ record?.task_name || candidate?.task_name || pid }}</h3>
        <div class="release-route">
          <span>当前版本 <strong class="mono" :title="record?.active_version">{{ embedded ? record?.active_version?.slice(0, 12) || '—' : short(record?.active_version) }}</strong></span>
          <span v-if="inspectingOtherVersion">→ 所选版本 <strong class="mono" :title="preview.release.version">{{ embedded ? preview.release.version.slice(0, 12) : short(preview.release.version) }}</strong></span>
          <span v-if="preview" class="tag" :class="releaseTone">{{ label(preview.release.status) }}</span>
        </div>
      </div>
      <div v-if="!currentSummary" class="filter-actions">
        <button v-if="canPrepare && !editingSource" class="btn primary" :disabled="locked || !entry || recoveryConflict" @click="prepare">识别并安装依赖</button>
        <button v-else-if="canPublish && !blockedChecks.length" class="btn" :class="rollback ? 'warning' : 'primary'"
          :disabled="locked" @click="publish">{{ rollback ? '回滚到此版本' : '发布此版本' }}</button>
        <span v-else-if="preview?.release.status === 'preparing'" class="tag warning">{{ preview.release.prepare_stage || '正在准备依赖…' }}</span>
        <button v-else-if="!editingSource && blockedChecks.length" class="btn warning" @click="jump(checklist)">查看阻止项（{{ blockedChecks.length }}）</button>
        <button v-if="!embedded" class="btn" :disabled="busy" @click="close">关闭</button>
      </div>
    </header>
    <div class="release-body" :class="embedded ? 'history-body' : 'modal-body'">
      <LoadingStatus :compact="embedded || (reinstall && !loading)"
        :active="loading || busy" :label="busyLabel || '正在读取任务版本…'" />
      <div v-if="error" ref="failure" class="inline-alert danger" role="alert">
        {{ error }}
        <button v-if="pendingRead" class="btn" :disabled="busy" @click="work('正在重新读取状态…', reloadWritten)">重试读取状态</button>
      </div>
      <p v-if="message" ref="feedback" class="inline-alert success" role="status">{{ message }}</p>
      <template v-if="editingSource">
        <section v-if="preview && sourceReady" class="reinstall-editor" aria-label="当前版本依赖">
          <div class="release-overview">
            <span>任务 <code>{{ pid }}</code></span>
            <span>入口 <code>{{ preview.release.main_file }}</code></span>
          </div>
          <label class="release-reason" for="reinstall-requirements">完整依赖清单
            <textarea id="reinstall-requirements" v-model="dependencyText" class="input mono" rows="6"
              aria-describedby="reinstall-hint" :disabled="locked" spellcheck="false" placeholder="每行一个包，例如 openpyxl>=3.1" />
          </label>
          <p id="reinstall-hint" class="hint">每行一个包。缺包时在末尾追加包名，保留原有依赖和版本要求。</p>
          <details v-if="preview.release.installed_dependencies?.length" class="disclosure">
            <summary>查看当前环境已安装的 {{ preview.release.installed_dependencies.length }} 个包</summary>
            <p class="disclosure-body mono">{{ preview.release.installed_dependencies.map(item => item.name + '==' + item.version).join('，') }}</p>
          </details>
          <div class="reinstall-next">
            <p>使用当前代码创建独立环境，确认发布后生效。失败的任务不会自动重跑。</p>
            <button class="btn primary" type="button" :disabled="locked" @click="rebuild">
              {{ busy ? busyLabel : '创建版本并安装依赖' }}
            </button>
          </div>
        </section>
        <p v-else-if="!loading && !error" class="inline-alert warning" role="alert">
          {{ record?.pending ? '上次发布尚未完成，请稍后重新打开。' : '当前没有可重装依赖的已发布版本，或任务状态已变化。请核对版本历史后重试。' }}
        </p>
      </template>
      <section v-if="candidate" class="surface-card release-candidate" :class="candidate.kind">
        <div class="release-overview">
          <span class="tag" :class="candidate.kind === 'delete' ? 'danger' : candidate.kind === 'new' ? 'success' : 'warning'">
            {{ {new:'新任务待发布', update:'有更新待发布', delete:'GitLab 已删除', recover:'原任务待恢复关联'}[candidate.kind] }}
          </span>
          <span class="mono" :title="candidate.sha">{{ candidate.path }} @ {{ short(candidate.sha) }}</span>
        </div>
        <p v-if="candidate.error" class="danger-text">{{ candidate.error }}</p>
        <p v-if="candidate.kind === 'delete'" class="hint">停止后续调度并移入回收站。</p>
        <div v-if="!['delete','recover'].includes(candidate.kind)" class="gitlab-task-configuration">
          <label>任务标识（自动生成）<input class="input mono" :value="candidate.pid" readonly /></label>
          <label>发布任务名称<input class="input" v-model.trim="taskName" maxlength="200" :disabled="locked" /></label>
          <label>发布 Python 入口<select class="select" v-model="sourceEntry" :disabled="locked"><option value="" disabled>请选择 Python 入口</option><option v-for="file in candidate.main_file_options" :key="file" :value="file">{{ file }}</option></select></label>
          <p v-if="candidate.kind === 'update'" class="hint">名称和入口以调度配置为准。</p>
        </div>
        <p v-if="candidate.recovery" class="hint">原任务 {{ candidate.recovery.pid }} · 恢复后需重新发布</p>
        <div class="filter-actions">
          <template v-if="candidate.kind === 'recover'">
            <button v-if="allowOperations" class="btn primary" :disabled="locked || candidate.blocked" @click="recoverIdentity">确认恢复原任务</button>
            <span v-else class="hint">仅管理员可恢复</span>
          </template>
          <button v-else-if="candidate.kind === 'delete'" class="btn danger" :disabled="locked || candidate.blocked" @click="remove">确认删除任务</button>
          <button v-else class="btn primary" :disabled="locked || candidate.blocked || !taskName || !sourceEntry" @click="stage">
            {{ preview?.release.git_source?.sha === candidate.sha ? '重新获取 GitLab 版本' : '获取 GitLab 版本并查看差异' }}
          </button>
        </div>
      </section>
      <div v-if="record && !editingSource && !embedded" class="release-overview">
        <span v-if="record.deleted_at || !record.active_version" class="tag info">{{ record.deleted_at ? '回收站' : '尚未发布' }}</span>
        <span v-if="record.group_name || record.folder_name" class="hint">{{ record.group_name }} / {{ record.folder_name }}</span>
        <button v-if="record.deleted_at" class="btn" :disabled="locked" @click="restore">恢复任务（暂停）</button>
        <label v-if="!reinstall && versions.length > 8" class="version-filter">
          <input class="input" type="search" aria-label="搜索代码版本" v-model="versionQuery" placeholder="版本号、操作人或发布说明">
          <span class="hint">{{ matchingVersions.length }} / {{ versions.length }}</span>
        </label>
      </div>
      <div v-if="embedded" v-show="!preview">
        <slot name="history" :versions="versions" :current-code="record?.active_version"
          :inspect="selectVersion" :busy="locked" :loading="loading" />
      </div>
      <section v-else-if="!reinstall && versions.length" class="release-history" aria-label="代码版本历史">
        <button v-for="item in matchingVersions.slice(0, versionLimit)" :key="item.version" class="btn"
          :aria-pressed="preview?.release.version === item.version" :title="item.version" :disabled="locked || item.status === 'cleaned'"
          @click="selectVersion(item.version)">
          <strong class="mono">{{ short(item.version) }}</strong>
          <span>{{ record?.active_version === item.version ? '当前版本' : label(item.status) }}</span>
          <small>{{ displayDateTime(item.published_at || item.created_at) }}</small>
        </button>
        <button v-if="matchingVersions.length > versionLimit" class="btn" @click="versionLimit += 24">查看更多版本</button>
      </section>
      <p v-if="versionQuery && !matchingVersions.length" class="hint">未找到匹配的代码版本，当前预览保持不变。</p>
      <dl v-if="currentSummary" class="current-release" aria-label="当前代码详情">
        <div><dt>Python 入口</dt><dd class="mono">{{ preview.release.main_file || '未指定' }}</dd></div>
        <div><dt>运行依赖</dt><dd>{{ preview.release.requirements?.join('，') || '无第三方依赖' }}</dd></div>
        <div v-if="preview.release.git_source?.sha"><dt>GitLab 提交</dt><dd class="mono">{{ preview.release.git_source.sha }}</dd></div>
        <div><dt>创建</dt><dd>{{ displayDateTime(preview.release.created_at) }} · {{ preview.release.actor || '—' }}</dd></div>
        <div v-if="preview.release.published_at"><dt>发布</dt><dd>{{ displayDateTime(preview.release.published_at) }} · {{ preview.release.published_by || '—' }}</dd></div>
        <div v-if="preview.release.publish_reason"><dt>发布说明</dt><dd>{{ preview.release.publish_reason }}</dd></div>
        <div v-if="preview.release.installed_dependencies?.length"><dt>已安装的包</dt><dd class="mono">{{ preview.release.installed_dependencies.map(item => item.name + '==' + item.version).join('，') }}</dd></div>
      </dl>
      <section v-if="!editingSource && !currentSummary && checkGroups.length" ref="checklist" tabindex="-1" class="surface-card release-check-summary" aria-label="发布检查摘要">
        <h4>发布检查摘要</h4>
        <div class="release-check-groups">
          <component v-for="group in checkGroups" :is="group.key === 'passed' ? 'details' : 'div'" :key="group.key" :class="['release-check-group', group.key]">
            <summary v-if="group.key === 'passed'">{{ group.label }} {{ group.items.length }} 项</summary>
            <strong v-else>{{ group.label }} {{ group.items.length }} 项</strong>
            <ul><li v-for="item in group.items" :key="item.label"><span>{{ item.label }}：{{ item.message }}</span><button v-if="item.target && group.key!=='passed'" class="btn" @click="jump(item.target==='entry'?entryField:item.target==='trial'?trialSettings:gatesPanel)">{{ item.action }}</button></li></ul>
          </component>
        </div>
      </section>
      <section v-if="!editingSource && preview && !currentSummary" class="surface-card release-preview" aria-label="发布版本预览">
        <header v-if="!embedded" class="comparison-head">
          <h4>{{ comparisonTitle }}</h4>
          <span class="hint">当前版本 <b class="mono" :title="preview.against_version">{{ short(preview.against_version ?? record?.active_version) }}</b>
            → 所选版本 <b class="mono" :title="preview.release.version">{{ short(preview.release.version) }}</b></span>
        </header>
        <div class="release-overview">
          <span>文件变更 · 新增 {{ counts.added }} · 修改 {{ counts.modified }} · 删除 {{ counts.deleted }}</span>
          <span v-if="preview.release.git_source" class="hint mono" :title="preview.release.git_source.sha">GitLab {{ short(preview.release.git_source.sha) }}</span>
        </div>
        <div class="release-impact" v-if="preview.preflight">
          <span>{{ scheduleImpact }}</span>
          <span>活动实例 {{ preview.preflight.active_instances ?? '—' }}</span>
          <span v-if="preview.preflight.entry_changed">入口变更</span>
          <span v-if="preview.preflight.dependencies_changed">依赖变更</span>
          <span v-if="preview.preflight.shared_sdk_changed">公共 SDK 变更</span>
        </div>
        <p v-if="preview.release.task_name && preview.release.task_name !== (record?.task_name || candidate?.task_name)">发布任务名称 {{ preview.release.task_name }}</p>
        <p v-if="preview.release.message" :class="preview.release.status === 'failed' ? 'inline-alert danger' : 'hint'">{{ preview.release.message }}</p>
        <div ref="entryField" tabindex="-1" class="form-row"><label for="release-entry">Python 入口</label><select id="release-entry" v-model="entry" class="select" :disabled="locked || !['staged','failed'].includes(preview.release.status)"><option v-for="file in (preview.release.manifest || []).filter(f => f.path.endsWith('.py'))" :key="file.path" :value="file.path">{{ file.path }}</option></select></div>
        <section class="release-dependencies" aria-label="任务依赖">
          <h4>运行依赖</h4>
          <p>{{ dependencySource }}：{{ preview.release.requirements?.join('，') || '未识别到第三方依赖' }}</p>
          <details v-if="preview.release.dependency_report?.modules?.length" class="disclosure"><summary>查看识别依据</summary><ul><li v-for="item in preview.release.dependency_report.modules" :key="item.module"><code>{{ item.module }}</code> → {{ item.package }}<span class="hint"> · {{ item.sources.join('、') }}</span></li></ul></details>
          <p v-for="warning in preview.release.dependency_report?.warnings || []" :key="warning" class="hint">{{ warning }}</p>
          <details v-if="canPrepare" :open="reinstall" class="disclosure"><summary>补充或调整依赖（可选）</summary><div class="disclosure-body">
            <label class="release-reason" for="release-dependencies">本版本完整依赖清单<textarea id="release-dependencies" v-model="dependencyText" class="input mono" rows="5" :disabled="locked" placeholder="requests&#10;pandas&#10;例如：openpyxl>=3.1" /></label>
            <p class="hint">每行一个包，可指定版本。安装时保存到本版本。</p>
          </div></details>
          <button v-if="canRebuild && !reinstall" class="btn" :disabled="locked" @click="rebuild">用原代码重新准备依赖</button>
          <details v-if="preview.release.installed_dependencies?.length" class="disclosure"><summary>已安装并锁定 {{ preview.release.installed_dependencies.length }} 个包</summary><p class="mono">{{ preview.release.installed_dependencies.map(item=>`${item.name}==${item.version}`).join('，') }}</p></details>
        </section>
        <details v-if="preview.preflight" class="disclosure" aria-label="发布前检查">
          <summary>检查详情</summary>
          <div class="disclosure-body release-checklist">
            <p>依赖{{ preview.preflight.dependencies_changed ? '有变更' : '未变更' }}</p>
            <p :title="preview.preflight.shared_sdk_candidate">公共 SDK {{ short(preview.preflight.shared_sdk_candidate) }}{{ preview.preflight.shared_sdk_changed ? ' · 有变更，请检查兼容性' : '' }}</p>
            <p>活动实例 {{ preview.preflight.active_instances }} · {{ scheduleImpact }}</p>
          </div>
        </details>
        <section v-if="preview.gates" ref="gatesPanel" tabindex="-1" class="surface-card release-gates">
          <h4>发布门禁 · {{ preview.gates.environment }}</h4>
          <p>{{ preview.gates.window_open ? '发布窗口开放' : '当前窗口外' }} · 试运行{{ preview.gates.require_trial ? '必需' : '可选' }} · {{ preview.gates.trial?.passed ? '已有成功记录' : '尚无成功记录' }}</p>
          <div class="filter-actions">
            <button class="btn" :disabled="locked" @click="refreshChecks">刷新发布检查</button>
          </div>
          <TrialFeedback v-if="allowTrialSettings && ['ready','applied'].includes(preview.release.status)"
            :key="preview.release.version" ref="trialFeedback" :pid="pid" :version="preview.release.version"
            :first-release="!record.active_version" :locked="locked || Boolean(record.pending)"
            :snapshot="requestSnapshot" :receipt="trialReceipts.get(preview.release.version)"
            :evidence="preview.gates.trial" @submit="trial" @refresh="taskOperations?.loadRequests()"
            @settings="jump(trialSettings)" @execution="showTrialExecution" />
        </section>
        <label v-if="canPublish || record?.deleted_at" class="release-reason">发布说明<input v-model="publishReason" :disabled="locked" class="input" maxlength="500" placeholder="变更与验证结果"></label>
        <div class="hint release-metadata">
          <span>创建 {{ preview.release.actor }} · <time>{{ displayDateTime(preview.release.created_at) }}</time></span>
          <span v-if="preview.release.published_at">发布 {{ preview.release.published_by || '历史记录' }} · <time>{{ displayDateTime(preview.release.published_at) }}</time><template v-if="preview.release.publish_reason"> · {{ preview.release.publish_reason }}</template></span>
        </div>
        <AiAnalysis v-if="preview.changes?.length" :key="pid + ':' + preview.release.version + ':' + (record?.active_version || '')"
          kind="release" title="AI 解读本次变更" :context="{pid,version:preview.release.version}" automatic />
        <div v-if="!reinstall || preview.changes?.length" class="file-controls">
          <label class="checkbox-row"><input v-model="changedOnly" type="checkbox">仅显示变更文件</label>
          <input class="input" type="search" v-model="fileQuery" aria-label="筛选发布文件" placeholder="按文件路径筛选" />
          <span class="hint">{{ files.length }} 个文件</span>
        </div>
        <div v-if="!reinstall || preview.changes?.length" class="release-diff">
          <div class="release-files" aria-label="发布文件清单">
            <button v-for="file in files.slice(0, fileLimit)" :key="file.path" class="btn" :title="file.path"
              :aria-pressed="path === file.path" :disabled="locked" @click="inspectFile(file.path)">
              <span :class="file.kind">{{ fileLabels[file.kind] || '未修改' }}</span> <span class="mono">{{ file.path }}</span>
            </button>
            <button v-if="files.length > fileLimit" class="btn" @click="fileLimit += 60">显示更多文件</button>
            <span v-if="!files.length" class="hint">{{ fileQuery ? '没有匹配的文件' : '没有变更文件' }}</span>
          </div>
          <div class="release-code" :aria-busy="diffLoading">
            <p v-if="path" class="mono">{{ path }}</p>
            <LoadingStatus compact :active="diffLoading" label="正在读取差异…" />
            <div v-if="diffError" class="inline-alert danger" role="alert">
              {{ diffError }}
              <button v-if="!staleBase" class="btn" :disabled="locked" @click="inspectFile(path)">重试读取文件</button>
            </div>
            <CodeDiff v-else-if="diff" :text="diff" :key="path" label="发布文件差异" :plain="!isDiff" />
            <p v-else class="hint">{{ diffLoading ? '正在读取差异…' : '选择文件查看差异。' }}</p>
          </div>
        </div>
      </section>
      <details v-if="!editingSource && allowTrialSettings" ref="trialSettings" class="disclosure trial-options"
        @toggle="$event.target.open && (operationsVisited = true)">
        <summary>试运行设置与执行请求</summary>
        <div class="disclosure-body">
          <TrialFeedback v-if="currentSummary && preview.gates && operationsVisited" ref="trialFeedback"
            :key="preview.release.version" :pid="pid" :version="preview.release.version" :first-release="false"
            :locked="locked || Boolean(record.pending)" :snapshot="requestSnapshot"
            :receipt="trialReceipts.get(preview.release.version)" :evidence="preview.gates.trial"
            @submit="trial" @refresh="taskOperations?.loadRequests()" @execution="showTrialExecution" />
          <TaskOperations v-if="!embedded || operationsVisited || (preview && !currentSummary)" ref="taskOperations" :pid="pid" :published="Boolean(record.active_version)"
            :confirm="confirm" @requests-read="updateRequests" @execution="$emit('execution',$event)" />
        </div>
      </details>
      <p v-if="!reinstall && !loading && !candidate && !versions.length && !embedded" class="hint">没有可用代码版本。</p>
    </div>
  </ModalShell>
</template>
<script setup>
import { computed, ref, watch, nextTick, onBeforeUnmount, defineAsyncComponent } from 'vue';
import {useRefreshLoop} from '../composables/useRefreshLoop.js';
import { api } from '../api';
import { displayDateTime } from '../timebase.js';
import {confirmUnsaved,useUnsavedChanges} from '../composables/useUnsavedChanges';
import ModalShell from './ModalShell.vue';
import AiAnalysis from './AiAnalysis.vue';
import LoadingStatus from './LoadingStatus.vue';
import CodeDiff from './CodeDiff.vue';
const TaskOperations=defineAsyncComponent(()=>import('./TaskOperations.vue'));
const TrialFeedback = defineAsyncComponent(() => import('./TrialFeedback.vue'));
const props = defineProps({ allowOperations:Boolean, embedded: Boolean, reinstall: Boolean, pid: { type: String, default: '' }, confirm: { type: Function, required: true } });
const emit = defineEmits(['close', 'changed', 'execution']);
const record = ref(null), candidate = ref(null), versions = ref([]), preview = ref(null), entry = ref('');
const loading = ref(false), busy = ref(false), busyLabel = ref(''), error = ref(''), message = ref('');
const path = ref(''), diff = ref(''), diffLoading = ref(false);
let generation = 0, alive = true, diffSequence = 0, previewSequence = 0;
const short = value => value?.slice(0, 8) || '—';
const label = value => ({ staged:'待检查', preparing:'检查中', ready:'检查通过', applied:'已发布', failed:'检查失败',cleaned:'已清理' }[value] || value);
const pendingRead = ref(null), failure = ref(null), feedback = ref(null);
const locked = computed(() => busy.value || loading.value || Boolean(pendingRead.value));
const versionQuery = ref(''), versionLimit = ref(24);
const matchingVersions = computed(() => {
  const query = versionQuery.value.trim().toLowerCase();
  if (!query) return versions.value;
  return versions.value.filter(item => [item.version, item.actor, item.published_by, item.publish_reason, item.git_source?.sha]
    .some(value => value?.toLowerCase().includes(query)));
});
watch(versionQuery, () => { versionLimit.value = 24; });
const reasonDrafts = ref({});
const reasonKey = computed(() => record.value?.deleted_at ? 'restore' : preview.value?.release.version);
const publishReason = computed({
  get: () => reasonDrafts.value[reasonKey.value] || '',
  set(value) {
    if (value) reasonDrafts.value[reasonKey.value] = value;
    else delete reasonDrafts.value[reasonKey.value];
  },
});
const reasonForm = useUnsavedChanges(() => reasonDrafts.value);
const isDiff = ref(false), diffError = ref(''), staleFile = ref(false);
const fileQuery = ref(''), fileLimit = ref(60), changedOnly = ref(true);
const fileLabels = { added:'新增', modified:'修改', deleted:'删除' };
const counts = computed(() => Object.fromEntries(Object.keys(fileLabels).map(kind =>
  [kind, (preview.value?.changes || []).filter(file => file.kind === kind).length])));
const allFiles = computed(() => {
  const changes = new Map((preview.value?.changes || []).map(f => [f.path, f.kind]));
  const names = new Set([...(preview.value?.release.manifest || []).map(f => f.path), ...changes.keys()]);
  return [...names].sort().map(path => ({ path, kind: changes.get(path) }));
});
const files = computed(() => {
  const query = fileQuery.value.trim().toLowerCase();
  return allFiles.value.filter(file => (!changedOnly.value || file.kind) && file.path.toLowerCase().includes(query));
});
watch([fileQuery, changedOnly], () => {
  fileLimit.value = 60;
  if (path.value && !files.value.some(file => file.path === path.value)) resetFile();
});
const inspectingOtherVersion = computed(() => preview.value && preview.value.release.version !== record.value?.active_version);
const currentSummary = computed(() => props.embedded && preview.value && !inspectingOtherVersion.value &&
  ['applied','ready'].includes(preview.value.release.status));
const backButton = ref(null), operationsVisited = ref(false);
let historyTrigger = null;
// The shortcut must never pick an unpublished GitLab change or a newer draft.
const rebuiltVersion = ref('');
const editingSource = computed(() => props.reinstall && !rebuiltVersion.value);
const rollback = computed(() => Boolean(preview.value?.release.published_at));
const comparisonTitle = computed(() => !inspectingOtherVersion.value ? '当前版本' : rollback.value ? '回滚对比' : '发布对比');
const releaseTone = computed(() => ({ failed:'danger', preparing:'warning', staged:'warning', ready:'success', applied:'success' })[preview.value?.release.status] || 'info');
function differentBase(data) {
  return (data.against_version !== undefined && (data.against_version || '') !== (record.value?.active_version || '')) ||
    (data.current_revision != null && record.value?.revision != null && data.current_revision !== record.value.revision);
}
const staleBase = computed(() => staleFile.value || Boolean(preview.value && differentBase(preview.value)));
const recoveryConflict = computed(() => {
  if (!rebuiltVersion.value || !preview.value) return false;
  const release = preview.value.release;
  return staleBase.value || record.value?.pending || release.version !== rebuiltVersion.value ||
    (inspectingOtherVersion.value && (release.base_version !== record.value?.active_version ||
      release.base_revision !== record.value?.revision));
});
const canPublish = computed(() => !editingSource.value && record.value && !record.value.deleted_at && inspectingOtherVersion.value &&
  ['ready', 'applied'].includes(preview.value.release.status) && preview.value.preflight?.entry_present !== false);
const canPrepare=computed(()=>['staged','failed'].includes(preview.value?.release.status) && !record.value?.deleted_at);
const canRebuild=computed(()=>['ready','applied'].includes(preview.value?.release.status) && record.value && !record.value.deleted_at && !record.value.pending);
const sourceReady = computed(() => canRebuild.value && !inspectingOtherVersion.value && !staleBase.value);
const dependencySource=computed(()=>({auto:'自动识别',file:'requirements.txt',manual:'页面配置'}[preview.value?.release.requirements_source] || '原版本依赖'));
const dependencyText=ref('');
let dependencyVersion='';
const dependencyForm=useUnsavedChanges(()=>dependencyText.value,()=>Boolean((canPrepare.value || editingSource.value) && !loading.value));
const entryForm = useUnsavedChanges(() => entry.value, () => Boolean(canPrepare.value && !loading.value));
const checklist=ref(null),entryField=ref(null),gatesPanel=ref(null),trialSettings=ref(null);
function jump(element){if(!element)return;if(element.tagName==='DETAILS')element.open=true;(element.tagName==='DETAILS'?element.querySelector('summary'):element)?.focus({preventScroll:true});element.scrollIntoView({block:'nearest'});}
const checks=computed(()=>{
  const p=preview.value?.preflight,g=preview.value?.gates;
  if(!preview.value)return [];
  const items=[];
  if (recoveryConflict.value) items.push({ label:'重装依赖', state:'blocked', message:'任务版本已变化，请关闭窗口并重新核对当前版本。' });
  else if (staleBase.value) items.push({ label:'比较基准', state:'blocked', message:'任务状态已变化，请刷新发布检查后重新核对差异。' });
  if (record.value?.pending) items.push({ label:'调度器', state:'blocked', message:'上一次版本切换尚未完成，请稍后刷新发布检查。' });
  if(p){items.push({label:'任务入口',state:p.entry_present?'passed':'blocked',message:p.entry_present?p.entry:'缺少调度使用的入口文件',target:'entry',action:'查看入口'});items.push({label:'依赖环境',state:p.environment_ready?'passed':'pending',message:p.environment_ready?'检查通过':'请完成依赖环境检查',target:'entry',action:'查看依赖'});}
  if(g){
    items.push({label:'发布窗口',state:g.window_open?'passed':'blocked',message:g.window_open?'允许发布':'请等待允许发布的时间段',target:'gates',action:'查看发布窗口'});
    if(g.require_trial)items.push({label:'候选版本试运行',state:g.trial?.passed?'passed':'blocked',message:g.trial?.passed?'已有成功记录':'需要同一版本的成功试运行',target:allowTrialSettings.value?'trial':'gates',action:allowTrialSettings.value?'打开试运行设置':'查看试运行条件'});
  }
  return items;
});
const allowTrialSettings=computed(()=>props.allowOperations && record.value && !record.value.deleted_at);
const taskOperations = ref(null), trialFeedback = ref(null);
const requestSnapshot = ref({ loading: true }), trialReceipts = ref(new Map());
function updateRequests(snapshot) {
  if (snapshot.pid === props.pid && allowTrialSettings.value) requestSnapshot.value = snapshot;
}
async function showTrialExecution(runId) {
  const token = generation, version = preview.value.release.version;
  if (props.embedded && !await confirmUnsaved(props.confirm)) return;
  if (current(token) && allowTrialSettings.value && preview.value?.release.version === version) emit('execution', runId);
}
const blockedChecks=computed(()=>checks.value.filter(item=>item.state==='blocked'));
const checkGroups=computed(()=>[['blocked','阻止发布'],['pending','待完成'],['passed','已通过']].map(([key,label])=>({key,label,items:checks.value.filter(item=>item.state===key)})).filter(group=>group.items.length));
const scheduleImpact = computed(() => {
  const plan = preview.value?.preflight;
  if (!plan?.schedule_enabled) return '自动调度保持暂停或未配置';
  if (plan.next_run_time) return `下次计划执行时间为 ${displayDateTime(plan.next_run_time)}`;
  return '自动调度保持启用，暂无下次执行时间';
});
async function close() { if (!busy.value && await confirmUnsaved(props.confirm)) emit('close'); }
function changed() { emit('changed'); window.dispatchEvent(new Event('wfs:task-releases-refresh')); }
const taskName=ref(''),sourceEntry=ref('');
const publicationForm=useUnsavedChanges(()=>({taskName:taskName.value,main_file:sourceEntry.value}),()=>Boolean(candidate.value && !['delete','recover'].includes(candidate.value.kind) && !loading.value));
let configurationId='';
async function refresh() {
  const token = generation, pid = props.pid;
  const [detail, state] = await Promise.all([api.packages(pid), props.embedded || props.reinstall ? null : api.gitlabTasks()]);
  if (!alive || token !== generation) return;
  candidate.value = state?.items.find(i => i.pid === pid) || null;
  if(configurationId!==candidate.value?.id){configurationId=candidate.value?.id || '';taskName.value=candidate.value?.task_name || '';sourceEntry.value=candidate.value?.main_file || '';publicationForm.saved();}
  record.value = detail.task || null;
  versions.value = detail.versions || [];
}
function resetFile() {
  diffSequence++;
  path.value = diff.value = diffError.value = '';
  diffLoading.value = isDiff.value = false;
}
async function inspect(version, resetDependencies = false) {
  if (!version) return;
  const token = generation, request = ++previewSequence;
  const data = await api.packagePreview(props.pid, version);
  if (!alive || token !== generation || request !== previewSequence) return;
  const changedVersion = dependencyVersion !== version;
  const reset = resetDependencies || changedVersion;
  if (reset || staleFile.value || data.against_version !== preview.value?.against_version ||
      data.current_revision !== preview.value?.current_revision) resetFile();
  if (changedVersion) fileQuery.value = '';
  if (reset || !entryForm.dirty.value) {
    entry.value = data.release.main_file;
    entryForm.saved();
  }
  if (reset || !dependencyForm.dirty.value) {
    dependencyText.value = (data.release.requirements || []).join('\n');
    dependencyForm.saved();
  }
  dependencyVersion = version;
  preview.value = data;
  staleFile.value = false;
}
async function allowVersionChange() {
  if (!dependencyForm.dirty.value && !entryForm.dirty.value) return true;
  const token = generation;
  const accepted = await props.confirm({ title: '放弃未保存的修改？', message: '切换版本会放弃当前入口和依赖清单的修改。',
    confirmText: '放弃修改并离开', cancelText: '继续编辑', danger: true });
  return accepted && current(token) && !locked.value;
}
async function selectVersion(version, trigger) {
  if (locked.value || (version !== preview.value?.release.version && !await allowVersionChange())) return;
  const ok = await work('正在读取代码版本…', async () => {
    await inspect(version);
  });
  if (!alive || ok === false || preview.value?.release.version !== version) return;
  if (props.embedded) {
    historyTrigger = trigger;
    backButton.value?.focus({ preventScroll:true });
    backButton.value?.scrollIntoView({ block:'nearest' });
  } else {
    checklist.value?.scrollIntoView({ block:'nearest' });
  }
}
async function backToHistory() {
  if (locked.value || !await allowVersionChange()) return;
  previewSequence++;
  resetFile();
  preview.value = null;
  dependencyVersion = '';
  message.value = error.value = '';
  await nextTick();
  historyTrigger?.focus();
  historyTrigger = null;
}
function refreshHistory() {
  if (locked.value) return;
  return work('正在刷新版本记录…', async token => {
    await refresh();
    if (current(token) && preview.value) await inspect(preview.value.release.version);
  });
}
defineExpose({ refreshHistory });
function refreshChecks() {
  const version = preview.value.release.version;
  return work('正在刷新发布检查…', async token => {
    taskOperations.value?.loadRequests();
    if (staleBase.value || record.value?.pending) await refresh();
    if (current(token) && version === preview.value?.release.version) await inspect(version);
  });
}
function current(token) { return alive && token === generation; }
async function work(text, action) {
  if (busy.value) return;
  const token = generation;
  busy.value = true;
  busyLabel.value = text;
  message.value = error.value = '';
  try { await action(token); }
  catch (err) { if (current(token)) error.value = err.message; return false; }
  finally {
    if (current(token)) {
      busy.value = false;
      busyLabel.value = '';
      await nextTick();
      (failure.value || feedback.value)?.scrollIntoView({ block: 'nearest' });
    }
  }
}
async function inspectFile(filename) {
  const token = generation, request = ++diffSequence;
  const version = preview.value.release.version;
  path.value = filename;
  diff.value = diffError.value = '';
  diffLoading.value = true;
  try {
    const data = await api.packagePreview(props.pid, version, filename);
    if (!current(token) || request !== diffSequence) return;
    if (differentBase(data) || (data.release?.version && data.release.version !== version)) {
      staleFile.value = true;
      diffError.value = '比较基准已变化，请刷新发布检查后重新选择文件。';
      return;
    }
    isDiff.value = Boolean(data.diff);
    diff.value = data.diff || data.content || '文件为空或没有变更。';
  } catch (err) {
    if (current(token) && request === diffSequence) diffError.value = err.message;
  } finally {
    if (current(token) && request === diffSequence) diffLoading.value = false;
  }
}

// A confirmed write must never be repeated just to recover a failed follow-up read.
async function written(notice, version, mode = 'refresh', requirements) {
  message.value = notice;
  pendingRead.value = { notice, version, mode, requirements };
  if (mode !== 'check') changed();
  await reloadWritten();
}
async function reloadWritten() {
  const token = generation;
  const { notice, version, mode, requirements } = pendingRead.value;
  try {
    if (mode === 'scan') {
      await api.scanGitlab();
      if (current(token)) emit('close');
    } else {
      if (mode !== 'check') await refresh();
      if (current(token) && version) await inspect(version, mode === 'check');
    }
    if (current(token)) {
      if (mode === 'reinstall') {
        rebuiltVersion.value = version;
        // If a read failed after creating the version, keep the edits on retry.
        // The retry itself must not create a second version or start installation.
        if (requirements !== undefined) dependencyText.value = requirements;
      }
      pendingRead.value = null;
      message.value = notice;
    }
  } catch (err) {
    if (!current(token)) return;
    message.value = '';
    error.value = notice + ' 状态刷新失败，无需重复提交。' + err.message;
  }
}
async function stage() {
  const item = candidate.value;
  if (!item || item.blocked || locked.value || !await allowVersionChange() || item !== candidate.value) return;
  await work('正在获取并校验 GitLab 代码…', async token => {
    const data = await api.gitlabTaskAction({ action:'stage', id:item.id,
      configuration:{ task_name:taskName.value, main_file:sourceEntry.value } });
    if (!current(token)) return;
    publicationForm.saved();
    versionQuery.value = '';
    await written('已获取 GitLab 版本，请核对差异并检查依赖。', data.version);
  });
}
async function prepare() {
  if (locked.value || editingSource.value || recoveryConflict.value || !canPrepare.value) return;
  await work('正在识别并安装任务依赖…', submitPreparation);
}
async function submitPreparation(token) {
  const fields = { action:'prepare', pid:props.pid, version:preview.value.release.version, main_file:entry.value };
  if (dependencyForm.dirty.value) fields.requirements = dependencyText.value;
  await api.packageAction(fields);
  if (!current(token)) return;
  dependencyForm.saved();
  entryForm.saved();
  await written('已提交依赖检查。', fields.version, 'check');
}
async function rebuild() {
  if (locked.value || !canRebuild.value || (props.reinstall && (!editingSource.value || !sourceReady.value))) return;
  await work('正在用原代码创建候选版本…', async token => {
    const requirements = dependencyForm.dirty.value ? dependencyText.value : undefined;
    const data = await api.packageAction({ action:'rebuild', pid:props.pid,
      version:preview.value.release.version, revision:record.value.revision });
    if (!current(token)) return;
    versionQuery.value = '';
    const notice = props.reinstall ? '已使用当前代码创建候选版本。' : '已使用原代码创建候选版本。核对依赖后点击“识别并安装依赖”，通过后再发布。';
    await written(notice, data.version,
      props.reinstall ? 'reinstall' : 'refresh', requirements);
    if (!props.reinstall || !current(token) || pendingRead.value) return;
    if (!canPrepare.value || recoveryConflict.value) {
      throw new Error('候选版本已创建，但任务状态已变化。请先核对版本历史。');
    }
    message.value = '';
    busyLabel.value = '正在识别并安装任务依赖…';
    await submitPreparation(token);
  });
}
async function publish() {
  if (locked.value || !canPublish.value || blockedChecks.value.length) return;
  const release = preview.value.release;
  const { version } = release;
  const { revision, active_version } = record.value;
  const name = release.task_name || record.value.task_name || props.pid;
  const pid = props.pid, reason = publishReason.value, token = generation;
  const reverting = rollback.value;
  const accepted = await props.confirm({
    title: props.reinstall ? '发布依赖版本' : reverting ? '回滚任务代码' : '发布任务代码',
    message: props.reinstall ? '确认用当前代码和新依赖环境发布「' + name + '」？' : '确认' + (reverting ? '回滚' : '发布') + ' ' + name + '？',
    details: [
      '任务编号 ' + pid + ' · 当前版本 ' + short(active_version) + ' → 所选版本 ' + short(version),
      '入口 ' + (preview.value.preflight?.entry || release.main_file) + ' · ' + scheduleImpact.value,
      '新的执行使用所选版本。已排队或运行的实例继续使用原版本。',
      '保留调度配置、历史版本和业务输出。',
      ...(reason ? ['发布说明 ' + reason] : []),
    ],
    confirmText: reverting ? '确认回滚' : '确认发布', danger: reverting,
  });
  if (!accepted || !current(token) || locked.value || !canPublish.value || blockedChecks.value.length ||
      version !== preview.value?.release.version || revision !== record.value?.revision || reverting !== rollback.value) return;
  await work(reverting ? '正在回滚并等待调度器确认…' : '正在发布并等待调度器确认…', async () => {
    await api.packageAction({ action:reverting ? 'rollback' : 'publish', pid, version, revision, reason });
    if (!current(token)) return;
    publishReason.value = '';
    const notice = props.reinstall ? '新依赖版本已发布。失败的任务不会自动重跑。' : reverting ? '代码已回滚。' : '任务代码已发布。';
    await written(notice, version);
  });
}
async function trial(requestId) {
  if (!allowTrialSettings.value || !trialFeedback.value?.canSubmit) return;
  const pid = props.pid, version = preview.value.release.version, token = generation;
  if (!await props.confirm({
    title:'试运行候选版本', message:'此操作会执行候选代码，只提供运行策略中配置的测试连接。',
    details:['任务 ' + pid + ' · 版本 ' + version, '请先确认脚本不会自行连接生产系统或产生外部副作用。',
      '使用已保存的运行策略和参数，不包含尚未保存的修改。',
      '试运行结果单独记录，不替换当前发布版本。'],
    confirmText:'提交试运行', danger:true,
  })) return;
  if (!current(token) || locked.value || version !== preview.value?.release.version || !allowTrialSettings.value || !trialFeedback.value?.canSubmit) return;
  await work('正在提交试运行…', async () => {
    try {
      const result = await api.submitExecutionRequest(pid, { kind:'trial', context:{ version }, request_id:requestId });
      if (!current(token)) return;
      if (!result?.id) throw new Error('未收到请求编号。');
      trialReceipts.value.set(version, { id: result.id });
      taskOperations.value?.loadRequests();
    } catch (err) {
      if (!current(token)) return;
      const rejected = ['HTTP_400','HTTP_401','HTTP_403','HTTP_404','HTTP_413'].includes(err.code);
      trialReceipts.value.set(version, rejected ? { error: err.message } :
        { id: err.requestId || requestId, uncertain: true, error: err.message });
    }
  });
}
async function remove() {
  const item = candidate.value, token = generation;
  if (!item || item.kind !== 'delete' || item.blocked || locked.value) return;
  if (!await props.confirm({title:'确认删除任务',message:`GitLab 已删除 ${item.task_name}，确认停止后续调度并移入回收站？`,details:['代码历史、日志和输出文件保留，不清理运行中的目录。','已排队或运行的实例继续完成。'],confirmText:'确认删除',danger:true})) return;
  if (!current(token) || locked.value || item.id !== candidate.value?.id || candidate.value.blocked) return;
  await work('正在删除任务…', async () => {
    await api.gitlabTaskAction({ action:'delete', id:item.id });
    if (current(token)) await written('任务已移入回收站，输出文件已保留。');
  });
}
async function recoverIdentity() {
  const item = candidate.value, token = generation;
  if (locked.value || item?.blocked) return;
  if(!item?.recovery || !await props.confirm({title:'恢复原任务',message:`将 ${item.path} 重新关联到原任务 ${item.recovery.pid}？`,details:['保留原任务编号、调度配置、历史版本、日志和输出。','自动调度先暂停。恢复关联后重新获取代码、检查依赖并发布，再手动启用调度。'],confirmText:'确认恢复关联'}))return;
  if (!current(token) || locked.value || item.id !== candidate.value?.id || candidate.value.blocked) return;
  await work('正在恢复原任务关联…', async () => {
    await api.gitlabTaskAction({ action:'recover', id:item.id });
    if (current(token)) await written('已恢复原任务关联。', null, 'scan');
  });
}
async function restore() {
  await work('正在恢复任务…', async token => {
    await api.packageAction({ action:'restore', pid:props.pid, revision:record.value.revision, reason:publishReason.value });
    if (!current(token)) return;
    publishReason.value = '';
    await written('任务已恢复，自动调度保持暂停。', preview.value?.release.version);
  });
}
watch(() => props.pid, async pid => {
  const token = ++generation;
  rebuiltVersion.value = '';
  operationsVisited.value = false;
  historyTrigger = null;
  requestSnapshot.value = { loading: true };
  trialReceipts.value.clear();
  resetFile();
  record.value = candidate.value = preview.value = pendingRead.value = null;
  configurationId = dependencyVersion = entry.value = dependencyText.value = '';
  reasonDrafts.value = {};
  reasonForm.saved();
  versions.value = [];
  versionQuery.value = fileQuery.value = error.value = message.value = '';
  loading.value = busy.value = staleFile.value = false;
  if (!pid) return;
  loading.value = true;
  try {
    await refresh();
    // Opening the history tab only requests the list. Reviewing a version is explicit.
    if (props.embedded) return;
    const version = props.reinstall ? record.value?.active_version : versions.value.find(item => item.status !== 'cleaned')?.version;
    if (current(token) && version && !(props.reinstall && record.value.deleted_at)) await inspect(version);
  } catch (err) { if (current(token)) error.value = err.message; }
  finally { if (current(token)) loading.value = false; }
}, { immediate:true });
useRefreshLoop({
  load: () => work('正在读取依赖检查结果…', async token => {
    await inspect(preview.value?.release.version);
    if (current(token)) await refresh();
  }),
  enabled: () => Boolean(props.pid && !pendingRead.value && preview.value?.release.status === 'preparing'),
  interval: 2000, immediate:false,
});
onBeforeUnmount(() => { alive = false; generation++; });
</script>
<style>
.task-release-modal { width: min(1200px,100%) !important; }
.task-release-modal.reinstall-modal { width: min(820px,100%) !important; }
.task-release-modal.modal .release-top { padding-block: 12px; }
.task-release-modal .release-top h3 { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
@media (max-width: 720px) {
  .modal-backdrop:has(> .task-release-modal) { padding: 0; }
  .task-release-modal.modal { max-height: 100dvh; height: 100dvh; border-radius: 0; }
}
</style>
<style scoped>
.release-top, .release-route, .release-overview, .comparison-head, .file-controls,
.release-impact, .release-metadata, .version-filter {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px 14px; min-width: 0;
}
.release-top { justify-content: space-between; flex-direction: row; }
.history-top { gap:8px 14px; padding:0 0 10px; margin-bottom:10px; border-bottom:1px solid var(--line); }
.history-top > .btn { padding:5px 9px; font-size:13px; min-height:32px; }
.history-top .release-title { flex-basis:240px; }
.release-body.history-body { position:relative; gap:10px; }
.history-body > .loading-status.is-compact { position:absolute; inset:0 0 auto; }
.history-body .release-preview, .history-body .release-check-summary,
.history-body .release-dependencies, .history-body .release-gates {
  padding:0; border:0; box-shadow:none; background:transparent;
}
.history-body .release-gates, .history-body .release-dependencies { padding-top:12px; border-top:1px solid var(--line); border-radius:0; }
.history-body .trial-options { border:none; background:transparent; }
.history-body .trial-options > summary { padding:6px 0; color:var(--muted-strong); font-size:13px; }
.history-body .trial-options > .disclosure-body { padding:8px 0; }
.current-release { display:grid; margin:0; font-size:14px; }
.current-release > div { display:grid; grid-template-columns: minmax(76px, 112px) minmax(0, 1fr); gap:8px; padding:10px 2px; border-bottom:1px solid var(--line); }
.current-release dt { color:var(--muted-strong); }
.current-release dd { margin:0; overflow-wrap:anywhere; }
.release-title { min-width: 0; flex: 1 1 270px; }
.reinstall-modal .release-title { flex-basis: 180px; }
.reinstall-modal .release-body, .reinstall-modal .release-preview { gap: 10px; }
.reinstall-modal .release-body { position: relative; }
.reinstall-modal .release-body > .loading-status.is-compact { position: absolute; inset: 0 0 auto; }
.release-route { color: var(--muted-strong); font-size: 13px; gap: 4px 10px; }
.release-title h3 + .release-route { margin-top: 5px; }
.release-route strong, .comparison-head b { color: var(--ink-strong); }
.release-body, .release-preview, .release-dependencies, .release-gates, .release-checklist, .release-reason {
  display: grid; grid-template-columns: minmax(0,1fr); align-content: start; gap: 16px; min-width: 0; overflow-wrap: anywhere;
}
.release-body > *, .release-preview > *, .release-check-group, .release-code, .release-files,
.release-body .input, .release-body .select { min-width: 0; max-width: 100%; }
.release-body h4, .release-body p { margin: 0; }
.release-body .inline-alert { justify-items: start; }
.reinstall-editor { display:grid; gap:10px; min-width:0; }
.reinstall-editor .release-overview { font-size:13px; color:var(--muted-strong); }
.reinstall-editor code { color:var(--ink); }
.reinstall-editor textarea { resize:vertical; line-height:1.6; min-height:110px; }
.reinstall-editor .hint { font-size:13px; }
.reinstall-next { display:flex; align-items:center; flex-wrap:wrap; gap:12px; padding-top:12px; border-top:1px solid var(--line); }
.reinstall-next p { flex:1 1 260px; color:var(--muted-strong); font-size:13px; line-height:1.6; }
.reinstall-next .btn { margin-inline-start:auto; }
.release-top .btn, .release-body .btn { min-height: 34px; padding: 6px 10px; font-size: 13px; white-space: normal; }
.gitlab-task-configuration { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(235px, 100%), 1fr)); gap: 12px; }
.gitlab-task-configuration label { display: grid; gap: 6px; min-width: 0; }
.gitlab-task-configuration p { grid-column: 1 / -1; }
.release-candidate { display: grid; gap: 12px; grid-template-columns: minmax(0,1fr); }
.release-candidate.delete { border-color: var(--danger); }
.release-history {
  display: grid; grid-template-columns: repeat(auto-fill,minmax(min(175px,100%),1fr)); gap: 6px;
  max-height: 155px; overflow: auto;
}
.release-history .btn { display: grid; grid-template-columns: auto 1fr; text-align: left; gap: 3px 8px; }
.release-history small { grid-column: 1 / -1; color: var(--muted-strong); font-variant-numeric: tabular-nums; }
.release-history [aria-pressed="true"], .release-files [aria-pressed="true"] {
  border-color: var(--brand); color: var(--brand-strong); background: var(--brand-soft);
}
.version-filter { margin-left: auto; flex-wrap: nowrap; }
.version-filter .hint { white-space: nowrap; }
.release-check-summary h4 { margin: 0 0 12px; }
.release-check-groups { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(185px, 100%), 1fr)); gap: 12px; }
.release-check-group { border: 1px solid var(--line); border-radius: 10px; padding: 12px; min-width: 0; }
.release-check-group.blocked > strong { color: var(--danger); }
.release-check-group.pending > strong { color: var(--warning); }
.release-check-group.passed > summary { color: var(--success); cursor: pointer; font-weight: 700; }
.release-check-group ul { padding-left: 16px; margin: 0; }
.release-check-group li { overflow-wrap: anywhere; margin-top: 8px; }
.release-check-group .btn { display: flex; margin-top: 5px; }
.release-check-group ul { padding-left: 16px; }
.release-check-group.passed:not([open]) { align-self: start; }
.release-impact { background: var(--panel-soft); border-radius: var(--radius); padding: 10px 12px; font-size: 13px; }
.release-impact span:nth-child(n+3) { color: var(--warning-ink); }
.release-impact, .release-metadata, .comparison-head { font-variant-numeric: tabular-nums; }
.release-reason { gap: 8px; }
.release-dependencies, .release-gates { gap: 12px; padding: 16px; border: 1px solid var(--line); border-radius: 10px; }
.release-dependencies > .btn { justify-self: start; }
.release-dependencies textarea { width: 100%; resize: vertical; min-height: 110px; }
.release-dependencies ul { padding-left: 20px; }
.release-dependencies li { margin: 8px 0; overflow-wrap: anywhere; }
.file-controls { padding-top: 14px; border-top: 1px solid var(--line); }
.file-controls .input { width: min(100%,240px); min-height: 34px; }
.release-diff { display: grid; grid-template-columns: minmax(170px,30%) minmax(0,1fr); gap: 14px; }
.release-files { display: grid; grid-template-columns: minmax(0,1fr); gap: 6px; align-content: start; max-height: 480px; overflow: auto; }
.release-files .btn { align-items: baseline; text-align: left; justify-content: flex-start; overflow-wrap: anywhere; }
.release-files .btn > span:first-child { flex: none; font-weight: 600; }
.release-files .added { color: var(--success); }
.release-files .modified { color: var(--warning-ink); }
.release-files .deleted { color: var(--danger); }
.release-code > p { overflow-wrap: anywhere; margin-bottom: 6px; }
@media (max-width: 720px) {
  .release-top { gap: 8px; }
  .release-body { padding: 12px; gap: 12px; }
  .release-body .surface-card, .release-dependencies { padding: 12px; }
  .release-diff { grid-template-columns: minmax(0,1fr); }
  .release-files { max-height: 190px; }
  .version-filter, .version-filter .input { margin-left: 0; width: 100%; }
  .release-top .filter-actions { gap: 6px; }
}
</style>
