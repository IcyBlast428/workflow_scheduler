// Freeze confirmation inputs and recheck them after the user returns from the dialog.
export function useReleaseActions({
  props, api, record, preview, locked, checks, drafts, work, written, generation, current, short,
  versionQuery, pendingRead, message, busyLabel,
}) {
  const {
    canPrepare, canRebuild, editingSource, recoveryConflict, sourceReady, canPublish,
    blockedChecks, rollback, entryDetails, scheduleImpact,
  } = checks;
  const { entry, dependencyText, dependencyForm, entryForm, publishReason } = drafts;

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
    const pid = props.pid, reason = publishReason.value, token = generation();
    const expectedEntry = preview.value.gates?.trial_entry;
    const reverting = rollback.value;
    const accepted = await props.confirm({
      title: props.reinstall ? '发布依赖版本' : reverting ? '回滚任务代码' : '发布任务代码',
      message: props.reinstall ? '确认用当前代码和新依赖环境发布「' + name + '」？' : '确认' + (reverting ? '回滚' : '发布') + ' ' + name + '？',
      details: [
        '任务编号 ' + pid + ' · 当前版本 ' + short(active_version) + ' → 所选版本 ' + short(version),
        ...entryDetails(),
        scheduleImpact.value,
        '新的执行使用所选版本。已排队或运行的实例继续使用原版本。',
        '保留调度配置、历史版本和业务输出。',
        ...(reason ? ['发布说明 ' + reason] : []),
      ],
      confirmText: reverting ? '确认回滚' : '确认发布', danger: reverting,
    });
    if (!accepted || !current(token) || locked.value || !canPublish.value || blockedChecks.value.length ||
        version !== preview.value?.release.version || revision !== record.value?.revision ||
        expectedEntry !== preview.value?.gates?.trial_entry || reverting !== rollback.value) return;
    await work(reverting ? '正在回滚并等待调度器确认…' : '正在发布并等待调度器确认…', async () => {
      await api.packageAction({ action:reverting ? 'rollback' : 'publish', pid, version, revision, reason,
        expected_entry: expectedEntry });
      if (!current(token)) return;
      publishReason.value = '';
      const notice = props.reinstall ? '新依赖版本已发布。失败的任务不会自动重跑。' : reverting ? '代码已回滚。' : '任务代码已发布。';
      await written(notice, version);
    });
  }

  return { prepare, rebuild, publish };
}
