import { requestRejected } from './requestOutcome.js';
import { createRequestId } from './requestId.js';

// 登录身份由会话 Cookie 验证；此令牌只用于 CSRF 校验，不能据此判断角色或权限。
const TOKEN_KEY = 'wfs_csrf_token';

function createError(message, code = 'REQUEST_ERROR', payload) {
  const error = new Error(message);
  error.code = code;
  if (payload?.error_code) error.errorCode = payload.error_code;
  return error;
}

export function getToken() {
  return sessionStorage.getItem(TOKEN_KEY) || '';
}

export function setToken(token) {
  sessionStorage.setItem(TOKEN_KEY, token);
}

export function clearToken() {
  sessionStorage.removeItem(TOKEN_KEY);
}

function appendParams(searchParams, params = {}) {
  Object.entries(params).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') {
      return;
    }
    if (Array.isArray(value)) {
      value
        .filter((item) => item !== undefined && item !== null && item !== '')
        .forEach((item) => searchParams.append(`${key}[]`, item));
      return;
    }
    searchParams.append(key, value);
  });
}

// 统一请求层只做一次请求。超时不代表服务端未执行，写操作不能在这里自动重试。
async function request(path, options = {}) {
  const controller = new AbortController();
  const method = options.method || 'GET';
  const searchParams = new URLSearchParams();
  appendParams(searchParams, options.params);
  const query = searchParams.toString();
  const headers = { 'X-WFS-Error-Contract': '1', ...(options.headers || {}) };
  const token = getToken();

  if (token && !['GET', 'HEAD'].includes(method)) {
    headers['X-CSRF-Token'] = token;
  }

  let body;
  // FormData 的 Content-Type/boundary 必须交给浏览器生成，否则上传内容无法解析。
  if (options.formData !== undefined) {
    body = options.formData;
  } else if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(options.body);
  }

  let response;
  let payload;
  const abort = () => controller.abort();
  if (options.signal?.aborted) abort();
  else options.signal?.addEventListener('abort', abort, {once: true});
  const timeout = window.setTimeout(() => controller.abort(), options.timeout || 15000);
  try {
    response = await fetch(query ? `${path}?${query}` : path, {
      method,
      headers,
      body,
      signal: controller.signal,
      credentials: 'same-origin',
    });
    const contentType = response.headers.get('content-type') || '';
    if (options.starterZip && response.ok && contentType.includes('application/zip')) {
      // Older servers ignore directory parameters and return an unprefixed example.
      if (response.headers.get('X-WFS-Task-Starter') !== '1') {
        throw createError('当前服务只支持原始示例包。请更新 Web 和调度服务后再生成任务目录。', 'STARTER_UNSUPPORTED');
      }
      return await response.blob();
    }
    if (!contentType.includes('application/json')) {
      throw createError('接口返回了页面内容，请确认后端正在运行最新代码。', 'INVALID_JSON_RESPONSE');
    }
    payload = await response.json();
  } catch (error) {
    if (error.code) throw error;
    throw createError(error.name === 'AbortError' ? '请求超时，请稍后重试。' : '无法连接服务，请确认服务已启动。', 'NETWORK_ERROR');
  } finally {
    window.clearTimeout(timeout);
    options.signal?.removeEventListener('abort', abort);
  }

  if (!response.ok && payload.code !== 50008 && !(options.acceptUnavailable && response.status === 503)) {
    throw createError(payload.message || `服务请求失败（HTTP ${response.status}）。`, `HTTP_${response.status}`, payload);
  }
  if (payload.code !== 20000) {
    throw createError(payload.message || '请求失败', payload.code, payload);
  }
  if (options.starterZip) throw createError('未收到任务模板压缩包，请重试。', 'INVALID_ZIP_RESPONSE');
  return payload.data;
}

function requestKey(pid, body) {
  return 'wfs:execution-request:' + getToken() + ':' + pid + ':' + JSON.stringify({kind:body.kind, context:body.context || {}});
}

export const api = {
  aiConfig() { return request('/api/admin/ai-config'); },
  aiMetrics() { return request('/api/admin/ai-config/metrics'); },
  aiProfileContext(profileId, revision) {
    return request('/api/admin/ai-config/context', {params:{profile_id:profileId, revision}});
  },
  saveAiConfig(body) { return request('/api/admin/ai-config', {method:'POST',body}); },
  testAiProfile(body) { return request('/api/admin/ai-config/test', {method:'POST',body}); },
  startAiGenerationTest(body) { return request('/api/admin/ai-config/generation-test', {method:'POST',body}); },
  aiReviewFiles(pid, signal) { return request('/api/ai/review-files', {params:{pid}, signal}); },
  startAiAnalysis(body) { return request('/api/ai/jobs', { method: 'POST', body, timeout: 30000 }); },
  savedAiAnalysis(body) { return request('/api/ai/result', { method: 'POST', body, timeout: 30000 }); },
  aiAnalysisStatus(id) { return request('/api/ai/job', { params: { id } }); },
  aiServiceStatus(verify = false) { return request('/api/ai/status', { params: verify ? { verify: 1 } : {} }); },
  taskTags(pid) {return request('/api/taskinfo/tags',{params:{pid}});},
  saveTaskTags(pid,body) {return request('/api/taskinfo/tags',{method:'POST',params:{pid},body});},
  taskDdl(pid) {return request('/api/taskinfo/ddl',{params:{pid}});},
  changeTaskDdl(pid,body) {return request('/api/taskinfo/ddl',{method:'POST',params:{pid},body});},
  dispatchStatus(params={}) { return request('/api/admin/operational/dispatch',{params}); },
  operationalPolicy(kind,pid='') { return request(`/api/admin/operational/policy/${kind}`,{params:{pid}}); },
  taskConnections(pid) { return request('/api/admin/task-connections',{params:{pid}}); },
  saveOperationalPolicy(kind,body,pid='') { return request(`/api/admin/operational/policy/${kind}`,{method:'POST',params:{pid},body}); },
  reconcileDispatch(body) {return request('/api/admin/operational/dispatch/reconcile',{method:'POST',body});},
  cancelExecutionRequest(id) {return request('/api/admin/operational/requests',{method:'POST',body:{action:'cancel',id}});},
  /** @returns {Promise<import('./contracts').ExecutionRequest[]>} */
  executionRequests(pid='') { return request('/api/admin/operational/requests',{params:{pid}}); },
  // 同一会话、任务和执行上下文复用请求编号，让结果不确定后的重试取回原回执。
  // 仅成功或明确拒绝时清除；网络超时保留编号，避免下一次点击启动重复任务。
  async submitExecutionRequest(pid,body) {
    const storageKey = requestKey(pid, body);
    let identifier=sessionStorage.getItem(storageKey);
    if(!identifier){identifier=body.request_id || createRequestId();sessionStorage.setItem(storageKey,identifier);}
    try {
      const result=await request('/api/admin/operational/requests',{method:'POST',params:{pid},body:{...body,request_id:identifier}});
      sessionStorage.removeItem(storageKey);return result;
    } catch(error) {
      error.requestId = identifier;
      if (requestRejected(error)) sessionStorage.removeItem(storageKey);
      throw error;
    }
  },
  // The matching request list row can also acknowledge a lost POST response.
  acknowledgeTrial(pid, version, id) {
    const key = requestKey(pid, { kind: 'trial', context: { version } });
    if (sessionStorage.getItem(key) === id) sessionStorage.removeItem(key);
  },
  connectionUsage() { return request('/api/admin/operational/connections'); },
  connectionLifecycle(body) { return request('/api/admin/operational/connection',{method:'POST',body}); },
  notificationQueue(params = {}) { return request('/api/admin/operational/notifications', { params }); },
  resolveNotification(body) { return request('/api/admin/operational/notifications',{method:'POST',body}); },
  cleanupPlan(keep) { return request('/api/admin/operational/cleanup',{params:{keep},timeout:20000}); },
  cleanupVersions(body) { return request('/api/admin/operational/cleanup',{method:'POST',body,timeout:65000}); },
  resolveIssue(body) { return request('/api/admin/operational/issue',{method:'POST',body}); },
  backupStatus() { return request('/api/admin/operational/backup'); },
  isolationProbe() { return request('/api/admin/operational/isolation-probe',{method:'POST',body:{},timeout:20000}); },
  taskAccess(username) { return request('/api/admin/task-access',{params:{username}}); },
  saveTaskAccess(username,body) { return request('/api/admin/task-access',{method:'POST',params:{username},body}); },
  admission() { return request('/api/admin/admission'); },
  setAdmission(body) { return request('/api/admin/admission', {method:'POST',body}); },
  gitlabConfiguration() { return request('/api/admin/gitlab-updates/configuration'); },
  saveGitlabConfiguration(body) { return request('/api/admin/gitlab-updates/configuration', { method: 'POST', body }); },
  gitlabState(brief = false) { return request('/api/admin/gitlab-updates/state', { params: { brief } }); },
  scanGitlab() { return request('/api/admin/gitlab-updates/scan', { method: 'POST', body: {} }); },
  acknowledgeGitlab(fingerprint) { return request('/api/admin/gitlab-updates/acknowledge', { method: 'POST', body: { fingerprint } }); },
  gitlabDiff(id, index) { return request('/api/admin/gitlab-updates/diff', { params: { id, index } }); },
  taskStarter(params, signal) {
    return request('/api/taskinfo/packages/example', { params, signal, starterZip: true });
  },
  taskExamples() { return request('/api/admin/task-publishing/examples'); },
  saveTaskExample(body) { return request('/api/admin/task-publishing/examples', {method:'POST', body}); },
  packageRepository() { return request('/api/admin/task-publishing/repository'); },
  savePackageRepository(body) { return request('/api/admin/task-publishing/repository', {method:'POST', body}); },
  nacos() { return request('/api/admin/nacos'); },
  changeNacos(action, body) { return request(`/api/admin/nacos/${action}`, {method:'POST',body,timeout:65000}); },
  nacosReconciliation() { return request('/api/admin/nacos/reconciliation'); },
  previewNacos(body) { return request('/api/admin/nacos/preview', {method:'POST',body,timeout:65000}); },
  platformDatabase() { return request('/api/admin/platform-database'); },
  changePlatformDatabase(action, body) { return request(`/api/admin/platform-database/${action}`, {method:'POST',body,timeout:65000}); },
  historyStorage() { return request('/api/admin/operational/history-storage'); },
  saveHistoryStorage(body) { return request('/api/admin/operational/history-storage', {method:'POST',body}); },
  databaseConnections() { return request('/api/admin/database-connections'); },
  changeDatabaseConnection(action, body) { return request(`/api/admin/database-connections/${action}`, {method: 'POST', body, timeout: 65000}); },
  attention() { return request('/api/taskinfo/attention'); },
  storage(keep) { return request('/api/admin/storage', {params:{keep},timeout:20000}); },
  packages(pid = '', before = '') { return request('/api/taskinfo/packages', { params: before ? { pid, before } : { pid } }); },
  packagePreview(pid, version, path) { return request('/api/taskinfo/packages/preview', { params: { pid, version, path } }); },
  gitlabTasks() { return request('/api/taskinfo/packages/gitlab'); },
  gitlabTaskAction(body) { return request('/api/taskinfo/packages/gitlab', { method: 'POST', body, timeout: 65000 }); },
  packageAction(body) { return request('/api/taskinfo/packages/action', { method: 'POST', body, timeout: 65000 }); },
  health() {
    return request('/api/user/health');
  },
  readiness() {
    return request('/api/user/ready', { acceptUnavailable: true });
  },
  login(credentials) {
    return request('/api/user/login', { method: 'POST', body: credentials });
  },
  logout() {
    return request('/api/user/logout', { method: 'POST' });
  },
  userInfo() {
    return request('/api/user/info');
  },
  /** @returns {Promise<{items: import('./contracts').TaskSummary[], total: number}>} */
  taskState(params) {
    return request('/api/taskinfo/state', { params });
  },
  dashboard(params = {}, signal) {
    return request('/api/taskinfo/dashboard', { params, signal });
  },
  resourcePeak(at, from, signal) {
    return request('/api/taskinfo/resource-peak', { params: { at, from }, signal });
  },
  events(params = {}) {
    return request('/api/taskinfo/events', { params });
  },
  taskSchedule(params) {
    return request('/api/taskinfo/schedule', { params });
  },
  taskOwners(pid) {
    return request('/api/taskinfo/owners', { params: { pid } });
  },
  previewTaskSchedule(payload) {
    return request('/api/taskinfo/schedule', { method: 'POST', body: payload });
  },
  updateTaskSchedule(payload) {
    return request('/api/taskinfo/schedule', { method: 'PUT', body: payload });
  },
  editTask(params) {
    return request('/api/taskinfo/editTask', { method: 'POST', params });
  },
  taskLogs(params) {
    return request('/api/taskinfo/taskLogs', { method: 'POST', params });
  },
  taskLogDetail(params) {
    return request('/api/taskinfo/taskLogDetail', { method: 'POST', params });
  },
  systemLogs(params) {
    return request('/api/taskinfo/systemLogs', { method: 'POST', params });
  },
  groups() {
    return request('/api/taskinfo/groups', { method: 'POST' });
  },
  systemIds() {
    return request('/api/taskinfo/systemids', { method: 'POST' });
  },
  discardManualRequest(pid) { sessionStorage.removeItem('wfs:manual:' + getToken() + ':' + pid); },
  async callTask(params) {
    const storageKey = 'wfs:manual:' + getToken() + ':' + params.pid;
    let requestId = sessionStorage.getItem(storageKey);
    if (!requestId) { requestId = createRequestId(); sessionStorage.setItem(storageKey, requestId); }
    const data = await request('/api/taskinfo/call_task', { method: 'POST', params, body: { request_id: requestId } });
    sessionStorage.removeItem(storageKey); return data;
  },
  taskDetail(pid, section = 'summary') { return request('/api/taskinfo/detail', { params: { pid, section } }); },
  taskDescription(pid) { return request('/api/taskinfo/description', { params: { pid } }); },
  saveTaskDescription(body) { return request('/api/taskinfo/description', { method: 'POST', body }); },
  executionMatrix(params = {}) { return request('/api/taskinfo/matrix', { params, timeout: 30000 }); },
  recentExecutionMatrix(limit, cursor) { return request('/api/taskinfo/matrix-recent', {params:cursor ? {limit,cursor} : {limit},timeout:30000}); },
  taskRecentResults(ids, signal) {
    return request('/api/taskinfo/matrix-recent', { params: { limit: 10, ids }, signal, timeout: 8000 });
  },
  taskSources(pid, dir = '', offset = 0) { return request('/api/taskinfo/source', { params: { pid, dir, offset } }); },
  taskSource(pid, file) { return request('/api/taskinfo/source', { params: { pid, file } }); },
  /** @returns {Promise<import('./contracts').ExecutionRun[]>} */
  runs(pid) { return request('/api/taskinfo/runs', { params: { pid } }); },
  execution(run_id, offset = 0) { return request('/api/taskinfo/run', { params: { run_id, offset } }); },
  logStorage(days) { return request('/api/admin/operational/log-storage', {params:{days}}); },
  cleanLogs(body) { return request('/api/admin/operational/log-storage', {method:'POST',body,timeout:65000}); },
  artifacts(run_id, dir = '', offset = 0) { return request('/api/taskinfo/artifacts', {params:{run_id,dir,offset}}); },
  artifactPreview(run_id, file) { return request('/api/taskinfo/artifacts', {params:{run_id,file}}); },
  restore(payload) { return request('/api/taskinfo/restore', { method: 'POST', body: payload }); },
  users() { return request('/api/admin/users'); },
  saveUser(payload) { return request('/api/admin/users', { method: 'POST', body: payload }); },
  audit() { return request('/api/admin/audit'); },
  runtime() { return request('/api/admin/runtime'); },
  batch(payload) { return request('/api/taskinfo/batch',{method:'POST',body:payload}); },
};
