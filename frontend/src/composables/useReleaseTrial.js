import { ref } from 'vue';
import { confirmUnsaved } from './useUnsavedChanges.js';
import { requestRejected } from '../requestOutcome.js';

export function useReleaseTrial({ props, emit, api, preview, locked, checks, work, generation, current }) {
  const { allowTrialSettings, entryDetails } = checks;
  const taskOperations = ref(null), trialFeedback = ref(null);
  const requestSnapshot = ref({ loading: true }), trialReceipts = ref(new Map());
  function updateRequests(snapshot) {
    if (snapshot.pid === props.pid && allowTrialSettings.value) requestSnapshot.value = snapshot;
  }
  async function showTrialExecution(runId) {
    const token = generation(), version = preview.value.release.version;
    if (props.embedded && !await confirmUnsaved(props.confirm)) return;
    if (current(token) && allowTrialSettings.value && preview.value?.release.version === version) emit('execution', runId);
  }
  async function trial(requestId) {
    if (!allowTrialSettings.value || !trialFeedback.value?.canSubmit) return;
    const pid = props.pid, version = preview.value.release.version, token = generation();
    const expectedEntry = preview.value.gates?.trial_entry;
    if (!await props.confirm({
      title:'试运行候选版本', message:'此操作会执行候选代码，只提供运行策略中配置的测试连接。',
      details:['任务 ' + pid + ' · 版本 ' + version, ...entryDetails(), '请先确认脚本不会自行连接生产系统或产生外部副作用。',
        '使用已保存的运行策略和参数，不包含尚未保存的修改。',
        '试运行结果单独记录，不替换当前发布版本。'],
      confirmText:'提交试运行', danger:true,
    })) return;
    if (!current(token) || locked.value || version !== preview.value?.release.version ||
        expectedEntry !== preview.value?.gates?.trial_entry || !allowTrialSettings.value || !trialFeedback.value?.canSubmit) return;
    await work('正在提交试运行…', async () => {
      try {
        const result = await api.submitExecutionRequest(pid, { kind:'trial', context:{ version }, request_id:requestId,
          expected_entry: expectedEntry });
        if (!current(token)) return;
        if (!result?.id) throw new Error('未收到请求编号。');
        trialReceipts.value.set(version, { id: result.id });
        taskOperations.value?.loadRequests();
      } catch (err) {
        if (!current(token)) return;
        const rejected = requestRejected(err);
        trialReceipts.value.set(version, rejected ? { error: err.message } :
          { id: err.requestId || requestId, uncertain: true, error: err.message });
      }
    });
  }

  function resetTrial() {
    requestSnapshot.value = { loading: true };
    trialReceipts.value.clear();
  }

  return { taskOperations, trialFeedback, requestSnapshot, trialReceipts, updateRequests, showTrialExecution, trial, resetTrial };
}
