import { computed, ref } from 'vue';
import { useUnsavedChanges } from './useUnsavedChanges.js';

export function useReleaseDrafts({ record, preview, candidate, loading, checks }) {
  const { canPrepare, editingSource } = checks;
  const entry = ref('');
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
  const dependencySource=computed(()=>({auto:'自动识别',file:'requirements.txt',manual:'页面配置'}[preview.value?.release.requirements_source] || '原版本依赖'));
  const dependencyText=ref('');
  let dependencyVersion='';
  const dependencyForm=useUnsavedChanges(()=>dependencyText.value,()=>Boolean((canPrepare.value || editingSource.value) && !loading.value));
  const entryForm = useUnsavedChanges(() => entry.value, () => Boolean(canPrepare.value && !loading.value));
  const taskName=ref(''),sourceEntry=ref('');
  const publicationForm=useUnsavedChanges(()=>({taskName:taskName.value,main_file:sourceEntry.value}),()=>Boolean(candidate.value && !['delete','recover'].includes(candidate.value.kind) && !loading.value));
  let configurationId='';

  function resetDrafts() {
    configurationId = dependencyVersion = entry.value = dependencyText.value = '';
    taskName.value = sourceEntry.value = '';
    reasonDrafts.value = {};
    reasonForm.saved();
    entryForm.saved();
    dependencyForm.saved();
    publicationForm.saved();
  }

  function syncCandidate(item) {
    if (configurationId === item?.id) return;
    configurationId = item?.id || '';
    taskName.value = item?.task_name || '';
    sourceEntry.value = item?.main_file || '';
    publicationForm.saved();
  }

  function syncInputs(version, data, resetDependencies) {
    const changedVersion = dependencyVersion !== version;
    const reset = resetDependencies || changedVersion;
    if (reset || !entryForm.dirty.value) {
      entry.value = data.release.main_file;
      entryForm.saved();
    }
    if (reset || !dependencyForm.dirty.value) {
      dependencyText.value = (data.release.requirements || []).join('\n');
      dependencyForm.saved();
    }
    dependencyVersion = version;
    return { changedVersion, reset };
  }

  function leaveVersion() {
    dependencyVersion = '';
  }

  return {
    entry, entryForm, dependencyText, dependencyForm, dependencySource, taskName, sourceEntry, publicationForm,
    publishReason, resetDrafts, syncCandidate, syncInputs, leaveVersion,
  };
}
