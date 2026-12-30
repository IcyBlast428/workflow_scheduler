import {reactive} from 'vue';
import {api} from '../api.js';
import {canTrigger,callTaskTitle} from '../executionLabels.js';
import {displayDateTime} from '../timebase.js';

export function shortRequestId(id) {
  // Scheduled requests share a prefix. Show the identifying end instead.
  if (!id) return '—';
  return id.length > 12 ? '…' + id.slice(-12) : id;
}

export function missedRequestPrompt(item) {
  return {
    title: '确认停机补跑', message: `仅补跑任务 ${item.pid} 最近一次错过的计划？`,
    details: [item.message, '使用已保存的参数和原计划日期，请先核对业务数据。'],
    confirmText: '提交补跑', danger: true,
  };
}

export function cancelRequestPrompt(item, kind) {
  return {
    title: '取消待派发请求',
    message: `仅取消任务 ${item.task_name || item.pid} 的这一次请求，不停用调度，也不停止已运行的任务。`,
    details: [
      `${kind || item.kind} · 请求 ${shortRequestId(item.id)}`,
      `最晚启动时间 ${displayDateTime(item.expires_at, '未设期限')}`,
    ],
    confirmText: '取消此请求',
    danger: true,
  };
}

export function useTaskActions({view,taskLogs,loadTasks,loadTaskLogs,markBackendHealthy,handleRequestFailure,requestConfirm,pushToast,openExecution}) {
  const pendingActions=reactive({});

  async function editTask(row, state) {
    if (pendingActions[row.id]) return;
    if (state === 'kill') {
      const confirmed = await requestConfirm({
        title: `强制停止任务 ${row.id}`,
        message: '将暂停后续自动调度，并请求停止该任务的全部活动实例，包括已占用名额但还未启动的实例。',
        details: [
          `任务名称：${row.name}`,
          `组名：${row.group_name || '-'}`,
          '尚未派发的参数化执行、补跑等请求需在执行队列中另行取消。',
          '如果脚本正在写入数据，请确认它具备幂等或补偿能力。',
        ],
        confirmText: '强制停止',
        danger: true,
      });
      if (!confirmed) {
        return;
      }
    }
    pendingActions[row.id] = state;
    try {
      const message = await api.editTask({
        id: row.id,
        state,
      });
      markBackendHealthy();
      pushToast('success', '操作成功', message);
      await loadTasks();
    } catch (error) {
      await handleRequestFailure(error, { toastTitle: '操作失败' });
    } finally {
      delete pendingActions[row.id];
    }
  }

  async function handleCallTask(row) {
    if (!canTrigger(row)) {
      pushToast('error', '无法触发任务', callTaskTitle(row));
      return;
    }
    const pid = row.id;
    if (pendingActions[pid]) return;
    pendingActions[pid] = true;
    try {
      const message = await api.callTask({ pid });
      markBackendHealthy();
      pushToast('success', message.replayed ? '已找到原执行' : '任务已排队', message.message || message);
      if (message.run_id) openExecution(message.run_id);
      if (view.value === 'tasks') await loadTasks();
      else if (view.value === 'taskLogs' && taskLogs.params.currentPage === 1) {
        await loadTaskLogs(false, { silent: true });
      }
    } catch (error) {
      await handleRequestFailure(error, { toastTitle: '任务触发失败' });
      const uncertain = error.errorCode ? error.errorCode === 'OUTCOME_UNKNOWN' : error.code === 'HTTP_409';
      if (uncertain && await requestConfirm({title:'核对原执行请求',message:'请先查看执行记录，确认原请求是否已经执行。',details:['只在确认需要新的执行后清除原请求编号，否则再次点击会继续核对原请求。','清除后再次手动执行可能重复业务操作。'],confirmText:'已核对，允许新请求',cancelText:'继续保留原请求',danger:true})) api.discardManualRequest(pid);
    } finally {
      delete pendingActions[pid];
    }
  }

  async function pauseTask(row) {
    if (row.pending) {
      const confirmed = await requestConfirm({
        title: `任务 ${row.id} 正在执行`,
        message: '当前执行会继续运行。暂停后，后续计划将停止触发。',
        confirmText: '仅暂停',
        eyebrow: '暂停调度',
      });
      if (!confirmed) return;
    }
    return editTask(row, 'pause');
  }

  async function confirmRestore(payload) {
    const confirmed = await requestConfirm({
      title: '恢复调度配置',
      message: `将 ${payload.pid} 恢复为历史版本 ${payload.restore_version}，并生成新版本。`,
      details: ['会沿用所选版本的调度启用状态；正在执行的实例继续运行。'],
      confirmText: '恢复配置',
      danger: true,
    });
    if (!confirmed) return;
    try {
      const result = await api.restore({
        pid: payload.pid,
        version: payload.version,
        restore_version: payload.restore_version,
      });
      pushToast(
        result.application?.status === 'failed' ? 'error' : 'success',
        '配置已恢复',
        result.application?.message || '已生成新版本并应用调度。',
      );
      payload.done();
      loadTasks();
    } catch (error) {
      await handleRequestFailure(error, { toastTitle: '恢复配置失败' });
    }
  }

  return {pendingActions,editTask,handleCallTask,pauseTask,confirmRestore};
}
