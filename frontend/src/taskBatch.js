import { onScopeDispose, ref, watch } from 'vue';

export const MAX_BATCH = 100;

export function batchBlockReason(row, canManage) {
  if (!canManage && !row.permissions?.includes('schedule')) return '没有此任务的调度权限';
  if (row.state === 'invalid' || row.config_error || row.main_file_error || row.error)
    return '请先修复任务配置错误';
  if (!row.schedule_configured) return '请先配置调度';
  return '';
}

function matchesSelection(items, ids) {
  if (!Array.isArray(items) || items.length !== ids.length) return false;
  const remaining = new Set(ids);
  return items.every(item => remaining.delete(item?.pid));
}

function confirmation(preview, label, enable) {
  const unchanged = preview.filter(item => item.enabled === enable).length;
  const target = enable ? '启用' : '暂停';
  return {
    title: `批量${label}`,
    message: `将对 ${preview.length} 个任务${label}。` +
      (unchanged ? `其中 ${unchanged} 个任务已是目标配置，也会重新应用。` : ''),
    details: [
      '正在执行的实例继续运行。调度版本更新后，尚未派发的旧自动计划可能被取消。',
      ...preview.map(item => {
        const current = item.enabled ? '启用' : '暂停';
        return `${item.name || item.pid} (${item.pid}) · 配置 ${current} → ${target} · 活动 ${item.active}`;
      }),
    ],
    confirmText: label,
    danger: true,
  };
}

export function useTaskBatch({
  identity, selectedTasks, api, requestConfirm, pushToast, handleRequestFailure, loadTasks,
}) {
  const batchBusy = ref(false);
  const batchFailures = ref([]);
  let generation = 0;
  let applyingResult = false;

  function invalidate() {
    generation++;
    batchBusy.value = false;
    batchFailures.value = [];
  }

  // Selection changes replace the array. Paging and live refresh leave it alone.
  // Synchronous invalidation also catches an account or selection changing back.
  watch(identity, invalidate, { flush: 'sync' });
  watch(selectedTasks, () => {
    if (!applyingResult) invalidate();
  }, { flush: 'sync' });
  onScopeDispose(invalidate);

  async function batchTaskAction(action) {
    if (batchBusy.value) return;
    const ids = [...selectedTasks.value];
    if (!ids.length || ids.length > MAX_BATCH || new Set(ids).size !== ids.length ||
        ids.some(pid => typeof pid !== 'string' || !pid) || !['pause', 'start'].includes(action)) {
      pushToast('error', '无法批量操作', `请选择 1 至 ${MAX_BATCH} 个不同的任务，并选择暂停或启用。`);
      return;
    }
    const current = ++generation;
    batchBusy.value = true;
    try {
      const response = await api.batch({ ids, action, preview: true });
      if (current !== generation) return;
      const preview = response?.preview;
      if ((response?.action && response.action !== action) || !matchesSelection(preview, ids) ||
          preview.some(item => !Number.isSafeInteger(item.version) || item.version < 0)) {
        throw new Error('预览未包含所选任务的完整配置版本，请刷新后重新预览。');
      }
      const label = action === 'pause' ? '暂停调度' : '启用调度';
      const versions = Object.fromEntries(preview.map(item => [item.pid, item.version]));
      const confirmed = await requestConfirm(confirmation(preview, label, action === 'start'));
      if (!confirmed || current !== generation) return;
      const result = await api.batch({ ids, action, versions });
      if (current !== generation) return;
      if (!matchesSelection(result?.results, ids) || result.results.some(item => typeof item.ok !== 'boolean')) {
        throw new Error('批量操作结果不完整，请先刷新并核对任务状态。');
      }
      const names = new Map(preview.map(item => [item.pid, item.name]));
      const failures = result.results.filter(item => !item.ok).map(item => ({
        pid: item.pid, name: names.get(item.pid) || item.pid, message: item.message || '调度未能生效。',
      }));
      applyingResult = true;
      try {
        selectedTasks.value = failures.map(item => item.pid);
      } finally {
        applyingResult = false;
      }
      batchFailures.value = failures;
      pushToast(failures.length ? 'error' : 'success', '批量操作结果',
        failures.length ? `成功 ${ids.length - failures.length} 项，失败 ${failures.length} 项。已保留失败项供核对。`
          : `${ids.length} 个任务已${label}`);
      await loadTasks();
    } catch (error) {
      if (current !== generation) return;
      await handleRequestFailure(error, {
        toastTitle: error.code === 'HTTP_409' ? '配置已变化，请重新预览' : '批量操作失败',
      });
    } finally {
      if (current === generation) batchBusy.value = false;
    }
  }

  return { batchTaskAction, batchBusy, batchFailures };
}
