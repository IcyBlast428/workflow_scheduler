export const statusLabels = {
  queued: '排队中', running: '执行中', success: '成功', failed: '脚本失败',
  timed_out: '超时或资源终止', cancelled: '已取消', interrupted: '重启中断', skipped: '已跳过', missed:'错过调度窗口', unknown:'未知',pending:'待执行',
};
const finished = new Set(['success', 'failed', 'timed_out', 'interrupted', 'cancelled', 'skipped', 'missed']);
export function canCompareExecution(record, id = record?.run_id) {
  return Boolean(record?.pid) && typeof id === 'string' && /^[a-f0-9]{32}$/.test(id)
    && (record.run_id == null || record.run_id === id) && finished.has(record.status)
    && record.source !== 'trial' && record.original_source !== 'trial';
}
export function statusLabel(status) { return statusLabels[status] || status || '未知'; }
export function executionResult(record) {
  return ({launch_timeout:'启动超时',timeout:'执行超时', signal:'信号终止', resource_limit:'资源限制信号',
    launch_error:'启动失败', executor_error:'执行器异常', scheduler_shutdown:'服务停止中断',
  })[record.exit_cause] || statusLabel(record.status);
}
export function executionSource(record) {
  if (record.replay_of) return record.source === 'trial' ? '历史试运行重跑' : '历史重跑';
  return ({manual:'手动',trial:'试运行',retry:'自动重试',backfill:'业务日期补跑'})[record.source] || '自动调度';
}
export function emptyExecutionLog(status) {
  if (status && !['queued', 'running'].includes(status)) return '本次执行没有日志输出。';
  return '等待任务输出…';
}
export function statusClass(status) {
  if (['success', '成功'].includes(status)) return 'success';
  if (['failed', '失败', '脚本失败', '信号终止', '启动失败', '执行器异常'].includes(status)) return 'danger';
  if (['timed_out', '执行超时', '启动超时', '超时/终止', statusLabels.timed_out].includes(status)) return 'warning';
  if (['queued', 'pending', statusLabels.pending, statusLabels.queued].includes(status)) return 'queued';
  if (['running', statusLabels.running].includes(status)) return 'active running';
  return 'info';
}
export function exitClass(state) {
  if (state === null || state === undefined || state === '') return 'info';
  const value = Number(state);
  if (value === -9) return 'warning';
  return value === 0 ? 'success' : [-15, -1, -10001, -10002].includes(value) || Number.isNaN(value) ? 'info' : 'danger';
}
export function exitLabel(state) {
  if (state === null || state === undefined || state === '') return '暂无';
  if (Number(state) === -10003) return '信号终止';
  if (Number(state) === -10004) return '资源限制信号';
  return ({ 0: '成功', '-9': '超时或资源终止', '-15': '已取消', '-1': '重启中断', '-10001':'已跳过','-10002':'错过调度' })[state] || `失败（${state}）`;
}
export function canTrigger(row) {
  return row.state !== 'invalid' && (row.running_instances || 0) < (row.max_instances || 1);
}
export function callTaskTitle(row) {
  if (row.state === 'invalid') return '入口文件或任务配置错误，不能手动触发';
  if (!canTrigger(row)) return '并发名额已满，请等待正在运行的实例结束';
  if (!row.schedule_configured) return '尚未配置调度，也可以手动执行一次';
  if (row.state === 'pause') return '暂停任务也可以手动执行一次';
  return '立即执行一次任务';
}
export function actionLabel(action) {
  const packages = {package_upload:'上传任务包',package_import:'导入任务版本',package_prepare:'检查任务依赖',package_publish:'发布任务版本',package_rollback:'回滚任务代码',package_trash:'任务移入回收站',package_restore:'恢复任务'};
  if (packages[action]) return packages[action];
  return ({maintenance:'切换维护模式',task_connections:'修改任务连接授权','/api/admin/admission':'切换维护模式',login:'登录',logout:'退出','/api/taskinfo/editTask':'任务启停或刷新','/api/taskinfo/call_task':'手动执行','/api/taskinfo/schedule':'修改调度配置','/api/taskinfo/restore':'恢复配置','/api/taskinfo/overloading':'同步或重载任务','/api/taskinfo/updatecode':'检查版本','/api/admin/users':'维护账户'})[action] || action;
}
