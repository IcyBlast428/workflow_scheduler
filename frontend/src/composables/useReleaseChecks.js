import { computed, ref } from 'vue';
import { displayDateTime } from '../timebase.js';

export function useReleaseChecks({ props, record, preview, staleFile, pendingRead }) {
  const inspectingOtherVersion = computed(() => preview.value && preview.value.release.version !== record.value?.active_version);
  const currentSummary = computed(() => props.embedded && preview.value && !inspectingOtherVersion.value &&
    ['applied','ready'].includes(preview.value.release.status));
  // The shortcut must never pick an unpublished GitLab change or a newer draft.
  const rebuiltVersion = ref('');
  const editingSource = computed(() => props.reinstall && !rebuiltVersion.value);
  const rollback = computed(() => Boolean(preview.value?.release.published_at));
  const comparisonTitle = computed(() => !inspectingOtherVersion.value ? '当前版本' : rollback.value ? '回滚对比' : '发布对比');
  const effectiveEntry = computed(() => preview.value?.preflight?.entry || preview.value?.release?.main_file);
  const entryOverridden = computed(() => effectiveEntry.value && effectiveEntry.value !== preview.value?.release?.main_file);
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
  const allowTrialSettings=computed(()=>props.allowOperations && record.value && !record.value.deleted_at);
  const checks=computed(()=>{
    const p=preview.value?.preflight,g=preview.value?.gates;
    if(!preview.value)return [];
    const items=[];
    if (recoveryConflict.value) items.push({ label:'重装依赖', state:'blocked', message:'任务版本已变化，请关闭窗口并重新核对当前版本。' });
    else if (staleBase.value) items.push({ label:'比较基准', state:'blocked', message:'任务状态已变化，请刷新发布检查后重新核对差异。' });
    if (record.value?.pending) items.push({ label:'调度器', state:'blocked', message:'上一次版本切换尚未完成，请稍后刷新发布检查。' });
    if(p){items.push({label:'任务入口',state:p.entry_present?'passed':'blocked',message:p.entry_present?p.entry:'缺少调度使用的入口文件',target:'entry',action:'查看入口'});items.push({label:'依赖环境',state:p.environment_ready?'passed':'pending',message:p.environment_ready?'检查通过':'请完成依赖环境检查',target:'dependencies',action:'查看依赖'});}
    if(g){
      items.push({label:'发布窗口',state:g.window_open?'passed':'blocked',message:g.window_open?'允许发布':'请等待允许发布的时间段',target:'gates',action:'查看发布窗口'});
      if(g.require_trial)items.push({label:'候选版本试运行',state:g.trial?.passed?'passed':'blocked',message:g.trial?.passed?'已有成功记录':'需要同一版本的成功试运行',target:allowTrialSettings.value?'trial':'gates',action:allowTrialSettings.value?'打开试运行设置':'查看试运行条件'});
    }
    return items;
  });
  const blockedChecks=computed(()=>checks.value.filter(item=>item.state==='blocked'));
  const checkGroups=computed(()=>[['blocked','阻止发布'],['pending','待完成'],['passed','已通过']].map(([key,label])=>({key,label,items:checks.value.filter(item=>item.state===key)})).filter(group=>group.items.length));
  const decision = computed(() => {
    if (pendingRead.value) return '请先重新读取提交结果';
    if (preview.value?.release.status === 'preparing') return '正在准备独立环境';
    if (canPrepare.value) return '核对入口和依赖后准备环境';
    if (blockedChecks.value.length) return '还有 ' + blockedChecks.value.length + ' 项阻止发布';
    if (canPublish.value) return rollback.value ? '核对差异后确认回滚' : '请核对变更和业务结果';
    return comparisonTitle.value;
  });
  const scheduleImpact = computed(() => {
    const plan = preview.value?.preflight;
    if (plan?.schedule_enabled == null) return '自动调度状态待确认';
    if (!plan.schedule_enabled) return '自动调度保持暂停或未配置';
    if (plan.next_run_time) return `下次计划执行时间为 ${displayDateTime(plan.next_run_time)}`;
    return '自动调度保持启用，暂无下次执行时间';
  });
  function entryDetails() {
    return [
      '版本默认入口 ' + preview.value.release.main_file,
      '生效入口和试运行入口 ' + effectiveEntry.value + (entryOverridden.value ? '（由调度配置指定）' : ''),
    ];
  }

  return {
    inspectingOtherVersion, currentSummary, rebuiltVersion, editingSource, rollback, comparisonTitle,
    effectiveEntry, entryOverridden, releaseTone, differentBase, staleBase, recoveryConflict, canPublish,
    canPrepare, canRebuild, sourceReady, allowTrialSettings, blockedChecks, checkGroups, decision,
    scheduleImpact, entryDetails,
  };
}
