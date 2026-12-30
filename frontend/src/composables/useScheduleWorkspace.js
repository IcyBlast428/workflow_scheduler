import {reactive,onScopeDispose} from 'vue';
import {api} from '../api.js';
import {scheduleRequest} from '../scheduleForm.js';
export function useScheduleWorkspace({view,markBackendHealthy,handleRequestFailure,requestConfirm,pushToast,loadTasks,loadDashboard,onSaved}) {
  let scheduleLoadSeq=0,schedulePreviewSeq=0;
  onScopeDispose(()=>{scheduleLoadSeq++;schedulePreviewSeq++;});
  const scheduleDialog = reactive({
    open: false,
    loading: false,
    saving: false,
    error: '',
    errorStage: '',
    preview: [],
    previewLoading: false,
    previewError: '',
    task: null,
    data: null,
  });

  function isCurrent(seq, taskId) {
    return scheduleDialog.open && seq === scheduleLoadSeq && scheduleDialog.task?.id === taskId;
  }

  function cancelPreview(clear = true) {
    schedulePreviewSeq += 1;
    scheduleDialog.previewLoading = false;
    if (clear) {
      scheduleDialog.preview = [];
      scheduleDialog.previewError = '';
    }
  }

  async function openScheduleDialog(row) {
    const keepData =
      scheduleDialog.open &&
      scheduleDialog.task?.id === row.id &&
      scheduleDialog.data;
    const seq = ++scheduleLoadSeq;
    cancelPreview(!keepData);
    scheduleDialog.open = true;
    scheduleDialog.loading = true;
    scheduleDialog.saving = false;
    scheduleDialog.error = '';
    scheduleDialog.errorStage = '';
    scheduleDialog.task = { ...row };
    if (!keepData) scheduleDialog.data = null;
    try {
      const data = await api.taskSchedule({
        pid: row.id,
      });
      if (!isCurrent(seq, row.id)) return;
      if (data.pid && data.pid !== row.id) {
        throw new Error(
          `后端返回 PID ${data.pid} 与当前任务 ${row.id} 不一致，请刷新页面后重试。`,
        );
      }
      scheduleDialog.task = {
        ...row,
        id: row.id,
        name: data.task_name || row.name,
        group_name: data.group_name || row.group_name || '',
        folder_name: data.folder_name || row.folder_name || '',
      };
      markBackendHealthy();
      scheduleDialog.data = data;
      scheduleDialog.preview = data.preview || [];
      scheduleDialog.previewError = data.preview_error || '';
    } catch (error) {
      if (!isCurrent(seq, row.id)) return;
      scheduleDialog.error = error.message;
      scheduleDialog.errorStage = 'load';
      await handleRequestFailure(error, { toastTitle: '调度配置加载失败' });
    } finally {
      if (isCurrent(seq, row.id)) {
        scheduleDialog.loading = false;
      }
    }
  }

  async function reloadSchedule({ dirty = false } = {}) {
    const task = scheduleDialog.task;
    if (!scheduleDialog.open || !task || scheduleDialog.loading || scheduleDialog.saving) return;
    const seq = scheduleLoadSeq;
    if (dirty && scheduleDialog.data && !(await requestConfirm({
      eyebrow: '未保存的修改',
      title: '放弃修改并重新加载配置？',
      message: '加载成功后，最新保存的配置将覆盖当前修改。',
      confirmText: '放弃修改并重新加载',
      cancelText: '继续编辑',
    }))) return;
    if (isCurrent(seq, task.id) && !scheduleDialog.saving) return openScheduleDialog(task);
  }

  async function closeScheduleDialog(options = {}) {
    if (scheduleDialog.saving) return;
    const seq = scheduleLoadSeq;
    const taskId = scheduleDialog.task?.id;
    if (
      options.dirty &&
      !(await requestConfirm({
        eyebrow: '未保存的修改',
        title: '放弃未保存的配置？',
        message: '当前修改尚未保存。关闭后会恢复已保存的配置。',
        confirmText: '放弃修改',
        cancelText: '继续编辑',
      }))
    )
      return;
    if (!isCurrent(seq, taskId) || scheduleDialog.saving) return;
    scheduleLoadSeq += 1;
    cancelPreview();
    scheduleDialog.open = false;
  }

  async function previewSchedule(form) {
    if (form === null) return cancelPreview();
    if (!scheduleDialog.open || !scheduleDialog.task || scheduleDialog.loading) return;
    cancelPreview();
    const seq = schedulePreviewSeq;
    const taskId = scheduleDialog.task.id;
    const current = () => seq === schedulePreviewSeq && scheduleDialog.open && scheduleDialog.task?.id === taskId;
    scheduleDialog.previewLoading = true;
    try {
      const data = await api.previewTaskSchedule(
        scheduleRequest(taskId, form),
      );
      if (!current()) return;
      scheduleDialog.preview = data.preview || [];
    } catch (error) {
      if (!current()) return;
      scheduleDialog.previewError = error.message;
    } finally {
      if (current()) scheduleDialog.previewLoading = false;
    }
  }

  async function saveSchedule(form) {
    if (!scheduleDialog.open || !scheduleDialog.task || scheduleDialog.loading || scheduleDialog.saving) return;
    const taskId = scheduleDialog.task.id;
    const seq = scheduleLoadSeq;
    scheduleDialog.saving = true;
    scheduleDialog.error = '';
    scheduleDialog.errorStage = '';
    let data;
    try {
      data = await api.updateTaskSchedule(scheduleRequest(taskId, form));
      if (!isCurrent(seq, taskId)) return;
      if (data.pid && data.pid !== taskId) {
        throw new Error(`后端保存 PID ${data.pid} 与当前任务 ${taskId} 不一致。`);
      }
    } catch (error) {
      if (!isCurrent(seq, taskId)) return;
      // 版本过期也可能是 HTTP 200 返回的业务错误。保留原草稿和版本供用户核对。
      const conflict = error.errorCode
        ? error.errorCode === 'VERSION_CONFLICT'
        : error.code === 'HTTP_409' || /配置已被其他操作修改|缺少配置版本|配置版本冲突/.test(error.message);
      scheduleDialog.error = error.message;
      scheduleDialog.errorStage = conflict ? 'conflict' : 'save';
      await handleRequestFailure(error, { toastTitle: conflict ? '配置版本冲突' : '调度策略保存失败' });
      return;
    } finally {
      if (isCurrent(seq, taskId)) scheduleDialog.saving = false;
    }

    markBackendHealthy();
    cancelPreview();
    scheduleDialog.data = data;
    scheduleDialog.preview = data.preview || [];
    scheduleDialog.previewError = data.preview_error || '';
    scheduleDialog.open = false;

    const status = data.application?.status;
    const enabled = data.enabled ?? data.form?.enabled;
    let message = '尚未确认调度器是否已应用配置，请稍后刷新查看。';
    if (status === 'failed') {
      message = '调度配置生效失败，请查看任务详情并重新应用。';
    } else if (status === 'pending') {
      message = '等待调度器应用配置。';
    } else if (status === 'applied') {
      message = '调度器已应用配置。';
      if (enabled === true) message = '自动调度已启用。';
      if (enabled === false) message = '自动调度已暂停。';
    }
    pushToast(status === 'failed' ? 'error' : 'success', '任务配置已保存', `${taskId}：${message}`);

    // 保存已经完成，详情和当前页面的刷新失败不应触发再次保存。
    const refresh = [];
    if (onSaved) refresh.push(() => onSaved(taskId));
    if (view.value === 'tasks') refresh.push(() => loadTasks());
    if (view.value === 'dashboard') refresh.push(() => loadDashboard({ silent: true }));
    try {
      await Promise.all(refresh.map(async (run) => run()));
    } catch (error) {
      if (seq === scheduleLoadSeq && scheduleDialog.data) {
        await handleRequestFailure(error, { toastTitle: '配置已保存，刷新任务信息失败' });
      }
    }
  }

  return {scheduleDialog,openScheduleDialog,reloadSchedule,closeScheduleDialog,previewSchedule,saveSchedule};
}
