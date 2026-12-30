import { computed, reactive, ref, watch } from 'vue';
import { api } from '../api.js';
import { copyText } from '../clipboard.js';
import { confirmUnsaved } from './useUnsavedChanges.js';

export function useWorkspaceDialogs({
  token, canPublish, switchView, requestConfirm, pushToast, handleRequestFailure, loadTasks, loadGroups,
}) {
  const packageDialog = ref(null);
  // Keep the directory draft when returning from code review, never across sessions.
  const starterDraft = ref({});
  watch(token, () => { starterDraft.value = {}; });
  const detailPid = ref('');
  const taskDetail = ref(null);
  const executionRunId = ref('');
  const executionHistory = ref(null);
  const drawerRunId = computed(() => {
    const id = executionHistory.value?.logid;
    return executionRunId.value || (/^[a-f0-9]{32}$/.test(id) ? id : '');
  });
  const modal = reactive({
    open: false,
    title: '',
    content: '',
    wrap: true,
  });

  function showModal(title, content) {
    modal.title = title;
    modal.content = formatModalContent(content);
    modal.wrap = true;
    modal.open = true;
  }

  function formatModalContent(content) {
    if (content === undefined || content === null || content === '') {
      return ' ';
    }
    if (typeof content === 'string') {
      return content;
    }
    try {
      return JSON.stringify(content, null, 2);
    } catch (error) {
      return String(content);
    }
  }

  function closeModal() {
    modal.open = false;
  }

  function toggleWrap() {
    modal.wrap = !modal.wrap;
  }

  async function copyModalContent() {
    if (await copyText(modal.content || '')) {
      pushToast('success', '复制成功', '日志内容已复制到剪贴板。');
    } else {
      pushToast('error', '复制失败', '请选中日志文字，再用系统的复制命令。');
    }
  }

  function openPackages(pid) {
    detailPid.value = '';
    if (pid) packageDialog.value = { pid };
    else switchView('packages');
  }
  async function openReinstall(pid) {
    if (!pid || !canPublish.value || packageDialog.value) return;
    const session = token.value;
    if (!await confirmUnsaved(requestConfirm) || session !== token.value || !canPublish.value) return;
    detailPid.value = '';
    packageDialog.value = { pid, reinstall: true };
  }
  async function refreshPackageTasks() {
    await Promise.all([loadTasks(), loadGroups()]);
  }

  function openTaskLog(row) {
    openExecution('', row);
  }

  function openExecution(runId, history = null) {
    detailPid.value = '';
    executionHistory.value = history;
    executionRunId.value = runId;
  }
  function linkExecutionHistory(runId) {
    if (executionHistory.value?.logid === runId) executionRunId.value = runId;
  }
  function closeExecution() {
    executionRunId.value = '';
    executionHistory.value = null;
  }
  /** @param {import('../contracts').TaskSummary} row */
  async function openActiveExecution(row) {
    const session = token.value;
    try {
      const runs = await api.runs(row.id);
      if (token.value !== session) return;
      const active = runs.find((run) =>
        ['running', 'queued'].includes(run.status),
      );
      if (active) openExecution(active.run_id);
      else detailPid.value = row.id;
    } catch (error) {
      if (token.value === session) await handleRequestFailure(error, { toastTitle: '执行记录读取失败' });
    }
  }
  function openHistoryRecord(record) {
    openTaskLog({id:record.pid,name:record.name,logid:record.run_id,datetime:record.query_end || record.end_time});
  }

  function closeDialogs() {
    packageDialog.value = null;
    detailPid.value = '';
    closeExecution();
    closeModal();
  }

  return {
    packageDialog, starterDraft, openPackages, openReinstall, refreshPackageTasks, detailPid, taskDetail,
    executionRunId, executionHistory, drawerRunId, openExecution, linkExecutionHistory, closeExecution,
    openTaskLog, openHistoryRecord, openActiveExecution, modal, showModal, closeModal, toggleWrap,
    copyModalContent, closeDialogs,
  };
}
