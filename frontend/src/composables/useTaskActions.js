import {reactive,ref} from 'vue';
import {api} from '../api.js';
import {canTrigger,callTaskTitle} from '../executionLabels.js';
export function useTaskActions({view,taskLogs,loadTasks,loadTaskLogs,markBackendHealthy,handleRequestFailure,requestConfirm,pushToast,openExecution}) {
  const pendingActions=reactive({}),retryingExecution=ref(false);
  const replayPending = ref(false);

  async function editTask(row, state) {
    if (pendingActions[row.id]) return;
    if (state === 'kill') {
      const confirmed = await requestConfirm({
        title: `强制停止任务 ${row.id}`,
        message: '该操作会终止正在运行的任务进程，并将任务加入暂停列表。',
        details: [
          `任务名称：${row.name}`,
          `组名：${row.group_name || '-'}`,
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
      markBackendHealthy('后端连接正常');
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
    return submitManualTask(row.id);
  }

  async function submitManualTask(pid) {
    if (pendingActions[pid]) return;
    pendingActions[pid] = true;
    try {
      const message = await api.callTask({ pid });
      markBackendHealthy('后端连接正常');
      pushToast('success', message.replayed ? '已找到原执行' : '任务已排队', message.message || message);
      if (message.run_id) openExecution(message.run_id);
      if (view.value === 'tasks') await loadTasks();
      else if (view.value === 'taskLogs' && taskLogs.params.currentPage === 1) {
        await loadTaskLogs(false, { silent: true });
      }
    } catch (error) {
      await handleRequestFailure(error, { toastTitle: '任务触发失败' });
      if (error.code === 'HTTP_409' && await requestConfirm({title:'核对原执行请求',message:'请先查看执行记录，确认原请求是否已经执行。',details:['只在确认需要新的执行后清除原请求编号，否则再次点击会继续核对原请求。','清除后再次手动执行可能重复业务操作。'],confirmText:'已核对，允许新请求',cancelText:'继续保留原请求',danger:true})) api.discardManualRequest(pid);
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

  async function retryExecution(record) {
    if (retryingExecution.value) return;
    const confirmed = await requestConfirm({
      title: '再次执行任务',
      message: `按当前发布版本和默认参数手动执行 ${record.pid}。若上次手动请求尚未确认，将先核对原请求。`,
      details: [
        '请先确认上次执行是否已写入业务数据；系统不会自动重试或补跑重启前的执行。',
      ],
      confirmText: '再执行一次',
      danger: true,
    });
    if (!confirmed) return;
    retryingExecution.value = true;
    try {
      await submitManualTask(record.pid);
    } finally {
      retryingExecution.value = false;
    }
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

  async function replayExecution(runId) {
    if (replayPending.value) return;
    replayPending.value = true;
    try {
      const history = await api.replayPreview(runId);
      const details = [
        `业务日期：${history.business_date || '原执行未指定'}`,
        `代码版本：${history.version}`,
        `入口：${history.entry}`,
        `参数：${JSON.stringify(history.parameters)}`,
      ];
      if (history.test_connections) {
        const mappings = Object.entries(history.test_connections).map(([original, test]) => `${original} → ${test}`);
        details.push(`测试连接：${mappings.join('、') || '无映射'}`);
      } else {
        details.push('使用任务现行的业务连接授权。');
      }
      if (!await requestConfirm({
        title: '按历史参数重跑',
        message: `将任务 ${history.pid} 送入执行队列。请核对上次运行已产生的业务数据。`,
        details, confirmText: '确认重跑', danger: true,
      })) return;
      const result = await api.submitExecutionRequest(history.pid, {
        kind: 'replay', context: { run_id: runId },
      });
      pushToast('success', '历史重跑已入队', `可在执行队列查看请求 ${result.id}。`);
    } catch (error) {
      await handleRequestFailure(error, { toastTitle: '历史重跑失败' });
    } finally {
      replayPending.value = false;
    }
  }

  return {pendingActions,retryingExecution,replayPending,editTask,handleCallTask,pauseTask,retryExecution,replayExecution,confirmRestore};
}
