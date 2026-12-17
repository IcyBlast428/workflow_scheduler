<template>
  <section class="assistant panel" aria-label="任务助手工作区">
    <aside class="rail" :class="{open:showRail}">
      <button class="btn primary new" :disabled="busy" @click="openChat('')"><span>＋</span> 新建对话</button>
      <div class="rail-title">历史对话 <span>{{ chats.length }}</span></div>
      <div class="history">
        <p v-if="!chats.length" class="muted">完成的对话会保存在这里</p>
        <div v-for="c in chats" :key="c.id" class="history-row" :class="{current:chatId===c.id && !library}">
          <button class="plain title" :disabled="busy" :title="c.title" @click="openChat(c.id)">{{ c.title }}</button>
          <button class="plain delete" :disabled="busy" :aria-label="'删除对话 '+c.title" @click="remove(c)">×</button>
        </div>
      </div>
      <button class="plain meter" @click="openLibrary">
        <span><b>任务知识库</b><span>{{ learned }} / {{ tasks.length }}　›</span></span>
        <progress :value="learned" :max="tasks.length || 1" aria-label="知识覆盖进度" />
        <small>{{ learningText }}</small>
      </button>
    </aside>
    <div class="body">
      <header class="bar">
        <button class="plain mobile" aria-label="历史对话" :aria-expanded="showRail" @click="showRail=!showRail">☰</button>
        <button class="plain tab" :class="{active:!library}" @click="library=false;showRail=false">对话</button>
        <button class="plain tab" :class="{active:library}" @click="openLibrary">知识库</button>
        <span class="model" :title="model"><i :class="{online:ready}" />{{ ready ? model : statusText }}</span>
      </header>
      <p v-if="error" class="inline-alert warning notice" role="alert">{{ error }}
        <button v-if="pendingId && !busy" class="btn" @click="poll">重新获取回答</button>
        <button v-else class="plain" @click="error=''">关闭</button>
      </p>
      <p v-if="loading" class="muted notice" role="status">正在读取任务知识…</p>
      <section v-else-if="library" class="library" aria-label="任务知识库">
        <div class="lib-head">
          <div><h3>任务知识库</h3><p class="muted">已学习 {{ learned }} / {{ tasks.length }} 个任务 · {{ learningText }}</p></div>
          <input class="input" v-model.trim="search" type="search" placeholder="搜索任务或知识" aria-label="搜索知识库">
        </div>
        <p v-if="!filtered.length" class="muted">没有可显示的任务。</p>
        <details v-for="t in filtered" :key="t.pid" class="entry">
          <summary><span>{{ t.name }}</span><small :class="t.state">{{ labels[t.state] }}</small></summary>
          <div class="record">
            <div class="muted info"><code>{{ t.version[1] }}</code> · 版本 {{ t.version[0].slice(0,10) }}
              <template v-if="t.saved_at"> · {{ t.model }} 生成于 {{ date(t.saved_at) }}</template>
            </div>
            <p class="copy">{{ t.summary || (t.state==='failed' ? '学习未完成，稍后可以重试。' : '尚未生成档案，提问时会读取当前发布版本的资料。') }}</p>
            <div v-if="t.files?.length" class="muted">参考文件　{{ t.files.join('、') }}</div>
            <div class="actions">
              <button class="btn" @click="$emit('detail',t.pid)">查看任务</button>
              <button class="btn" :disabled="busy" @click="askAbout(t)">问这个任务</button>
              <button class="btn" :disabled="busy" @click="askAbout(t);question=failureQuestion">问最近失败原因</button>
              <button v-if="admin" class="btn" :disabled="!ready || !!learning || ['running','queued'].includes(t.state)"
                @click="learn(t)">{{ t.summary ? '重新学习' : '立即学习' }}</button>
            </div>
          </div>
        </details>
      </section>
      <template v-else>
        <div ref="feed" class="feed">
          <div v-if="!turns.length && !pending" class="welcome">
            <svg class="mark" viewBox="0 0 64 64" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linejoin="round">
              <path d="M28 10 Q31 32 51 35 Q31 38 28 59 Q25 38 5 35 Q25 32 28 10Z" fill="var(--brand-soft)"/>
              <path d="M49 4 Q50 14 60 15 Q50 16 49 26 Q48 16 38 15 Q48 14 49 4Z"/>
            </svg>
            <h2>想了解哪个任务？</h2>
            <p class="muted" v-if="tasks.length">用 @ 指定任务，或直接问任务名称、最近的失败原因和历史运行情况。</p>
            <p v-else class="muted">暂无可查阅的已发布任务，请确认源码查看权限。</p>
            <div class="suggestions">
              <button v-for="s in suggestions" :key="s.task.pid" class="plain suggestion" @click="suggest(s)">
                <small>{{ s.task.name }} <span>↗</span></small>{{ s.text }}
              </button>
            </div>
          </div>
          <div class="thread" v-else>
            <article v-for="(turn,n) in visibleTurns" :key="n">
              <p class="question copy">{{ turn.question }}</p>
              <div class="signature"><b>✧ AI 助手</b><small>{{ turn.model }}</small>
                <small v-if="turn.timing">{{ (turn.timing.total_ms / 1000).toFixed(1) }} 秒</small>
              </div>
              <p class="copy answer" v-if="turn.answer">{{ turn.answer }}</p>
              <p v-if="turn.pending" class="muted progress-text" role="status">{{ progress }}</p>
              <section v-for="record in turn.runs" :key="record.pid" class="run-card" aria-label="平台执行记录">
                <div class="run-heading"><strong>平台执行记录</strong>
                  <span>{{ turn.sources.find(s=>s.pid===record.pid)?.name }}</span>
                </div>
                <p>{{ record.summary }}</p>
                <button v-for="(run,index) in record.items" :key="run.id" class="plain run-row"
                  :class="{focused:record.focus===run.id && record.log}" @click="$emit('execution',run.id)">
                  <span :class="run.status==='success'?'ready':'failed'">{{ run.label }}</span>
                  <time>{{ run.time }}</time>
                  <small v-if="run.retry">第 {{ run.retry }} 次重试</small>
                  <small v-if="run.seconds != null">{{ run.seconds }} 秒</small>
                  <small v-if="record.focus===run.id && record.log" class="target">{{ record.outside?'统计范围外 · ':'' }}本次分析</small>
                  <small v-else-if="index===0">最近一次</small>
                  <span class="log-link">查看日志 ↗</span>
                </button>
                <small v-if="record.items.length">按创建时间倒序 · 北京时间 · 展示最近 5 条及相关记录</small>
              </section>
              <div class="refs" v-if="turn.sources?.length">
                <span>参考任务</span>
                <button class="plain ref" v-for="s in turn.sources" :key="s.pid" @click="$emit('detail',s.pid)"
                  :title="'参考版本 '+s.version[0]+'，点击查看当前任务'">{{ s.name }} ↗</button>
              </div>
            </article>
          </div>
        </div>
        <div class="bottom">
          <p v-if="!ready" class="muted" role="status">{{ statusText }}，仍可查阅知识库和历史对话。
            <a v-if="admin" href="#admin?section=ai-models">模型设置</a></p>
          <div class="composer" @keydown.esc="picker=false">
            <div v-if="picker" class="picker" role="group" aria-label="选择参考任务">
              <div class="picker-top">
                <input ref="filterInput" v-model="filter" aria-label="筛选任务" class="input" placeholder="搜索任务，最多选择 3 个"
                  @keydown.enter.prevent="matches.length && pick(matches[0])">
                <button class="plain" @click="picker=false">完成</button>
              </div>
              <div class="options">
                <button v-for="t in matches" :key="t.pid" class="plain option" :aria-pressed="selected.includes(t.pid)"
                  :disabled="selected.length>=3 && !selected.includes(t.pid)" @click="pick(t)">
                  <span>{{ t.name }}</span><small>{{ selected.includes(t.pid) ? '✓ 已选择' : labels[t.state] }}</small>
                </button>
                <p class="muted" v-if="!matches.length">未找到匹配的任务</p>
              </div>
            </div>
            <div v-if="chosen.length" class="refs">
              <button class="plain ref" v-for="t in chosen" :key="t.pid" :disabled="busy" @click="pick(t)">@{{ t.name }} ×</button>
              <button v-if="!question && !busy" class="plain shortcut" @click="question=failureQuestion;input?.focus()">问最近失败原因</button>
            </div>
            <textarea ref="input" v-model="question" maxlength="500" rows="2" :disabled="busy"
              aria-label="向任务助手提问" placeholder="输入问题，按 @ 选择任务…" @input="mention" @keydown.enter="onEnter" />
            <div class="tools">
              <button class="plain selector" :disabled="busy" @click="openPicker">@ 指定任务</button>
              <button class="plain mobile" :disabled="busy" @click="openChat('')">新对话</button>
              <small>{{ question.length }} / 500</small>
              <button class="btn primary send" :disabled="!canSend" @click="send">发送 <span>↑</span></button>
            </div>
          </div>
          <div class="disclaimer">AI 回答仅供参考，请核对任务源码。助手不会执行任务。</div>
        </div>
      </template>
    </div>
  </section>
</template>

<script setup>
import { computed, ref, onMounted, onBeforeUnmount, nextTick } from 'vue';
import { api } from '../api';
const props = defineProps({admin:Boolean, username:String, confirm:Function});
defineEmits(['detail','execution']);
const failureQuestion='最近为什么执行失败？之后有成功过吗？';
const labels = {pending:'待学习', queued:'排队中', running:'学习中', ready:'已学习', failed:'学习失败'};
const tasks=ref([]), chats=ref([]), chatId=ref(''), selected=ref([]), question=ref(''), search=ref('');
const error=ref(''), loading=ref(true), busy=ref(false), library=ref(false), showRail=ref(false);
const model=ref(''), service=ref('checking'), auto=ref(false), learning=ref('');
const pending=ref(null), pendingId=ref(''), filter=ref(''), picker=ref(false);
const input=ref(), feed=ref(), filterInput=ref();
const ready=computed(()=>service.value==='ready');
const statusText=computed(()=>({disabled:'AI 已停用',checking:'正在连接', unavailable:'AI 暂不可用'}[service.value] || 'AI 暂不可用'));
const learned=computed(()=>tasks.value.filter(t=>t.summary).length);
const learningText=computed(()=>{
  const n=tasks.value.filter(t=>t.state==='failed').length;
  if (tasks.value.some(t=>t.state==='running')) return '正在学习任务';
  if(n) return n+' 个任务学习失败';
  if(!auto.value) return '后台学习已关闭';
  return learned.value===tasks.value.length ? '已同步发布版本' : '空闲时自动学习';
});
const turns=computed(()=>chats.value.find(c=>c.id===chatId.value)?.turns || []);
const visibleTurns=computed(()=>pending.value ? [...turns.value,pending.value] : turns.value);
const progress=computed(()=>pending.value?.status==='queued' ? '正在排队 · 第 '+pending.value.position+' 位' :
  pending.value?.answer ? '正在生成…' : pending.value?.runs ? '正在分析执行记录和日志…' : '正在阅读任务资料…');
const chosen=computed(()=>selected.value.map(pid=>tasks.value.find(t=>t.pid===pid)).filter(Boolean));
const matches=computed(()=>tasks.value.filter(t=>t.name.toLowerCase().includes(filter.value.toLowerCase())));
const filtered=computed(()=>tasks.value.filter(t=>(t.name+' '+(t.summary||'')).toLowerCase().includes(search.value.toLowerCase())));
const canSend=computed(()=>ready.value && !busy.value && tasks.value.length && !!question.value.trim());
const suggestions=computed(()=>tasks.value.slice(0,3).map((task,i)=>({task,text:[
  failureQuestion,'最近 10 次执行的成功率和平均耗时是多少？','这个任务有哪些输入和输出？'][i]})));
const date=t=>new Date(t*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});
let disposed=false, timer, refreshTimer, loadId=0;
const key='wfs-assistant-job:'+props.username;
function bottom(){
  nextTick(()=>{
    const el=feed.value;
    if(!el)return;
    const latest=el.querySelector('article:last-child');
    if(latest?.querySelector('.run-card')){
      // Keep the answer readable when several referenced runs fill the viewport.
      el.scrollTop+=latest.getBoundingClientRect().top-el.getBoundingClientRect().top-12;
    }else el.scrollTop=el.scrollHeight;
  });
}
function showError(e){
  error.value=e.message;
  if(['HTTP_403','HTTP_401'].includes(e.code)){
    tasks.value=[]; chats.value=[]; selected.value=[]; pending.value=null; chatId.value='';
  }
}
async function refresh(history=true){
  const id=++loadId;
  try {
    const data=await api.assistantData(history);
    if(disposed || id!==loadId)return;
    tasks.value=data.tasks; auto.value=data.precompute; model.value=data.model;
    if(history) chats.value=data.chats;
    else {
      const allowed=new Set(data.tasks.map(t=>t.pid));
      chats.value=chats.value.filter(c=>c.turns.every(t=>t.sources.every(s=>allowed.has(s.pid))));
    }
    selected.value=chosen.value.map(t=>t.pid);
    return true;
  } catch(e){
    if(['HTTP_403','HTTP_401'].includes(e.code))forgetJob();
    showError(e);
    return false;
  }
  finally{loading.value=false;}
}
async function check(){
  try{service.value=(await api.aiServiceStatus(true)).status;}
  catch{service.value='unavailable';}
}
function openChat(id){
  chatId.value=id; question.value=''; selected.value=[]; error.value='';
  library.value=false; picker.value=false; showRail.value=false; bottom();
}
function openLibrary(){library.value=true;showRail.value=false;picker.value=false;if(!busy.value)refresh(false);}
function askAbout(t){openChat('');selected.value=[t.pid];nextTick(()=>input.value?.focus());}
function suggest(s){askAbout(s.task);question.value=s.text;}
function pick(t){
  if(selected.value.includes(t.pid)) selected.value=selected.value.filter(p=>p!==t.pid);
  else if(selected.value.length<3) selected.value.push(t.pid);
  picker.value=false;nextTick(()=>input.value?.focus());
}
function openPicker(){filter.value='';picker.value=true;nextTick(()=>filterInput.value?.focus());}
function mention(e){
  if(!e.isComposing && question.value.endsWith('@')){question.value=question.value.slice(0,-1);openPicker();}
}
function onEnter(e){if(!e.shiftKey&&!e.isComposing){e.preventDefault();send();}}
async function remove(chat){
  if(!await props.confirm({title:'删除对话？',message:'删除后无法恢复这段对话。',confirmText:'删除',danger:true}))return;
  try{
    await api.assistantRequest({action:'delete',chat_id:chat.id});
    if(chatId.value===chat.id)openChat('');
    await refresh();
  }catch(e){showError(e);}
}
async function learn(t){
  learning.value=t.pid;error.value='';
  try{
    const job=await api.assistantRequest({action:'learn',pid:t.pid});
    t.state=job.status;
    await refresh(false);
  }catch(e){showError(e);check();}
  finally{learning.value='';}
}
function forgetJob(){pendingId.value='';sessionStorage.removeItem(key);}
async function receive(job){
  if(disposed)return;
  if(job.status==='done'){
    pendingId.value=job.id;
    sessionStorage.setItem(key,job.id);
    chatId.value=job.chat_id;
    if(await refresh()){
      forgetJob();pending.value=null;
    }else if(pendingId.value){
      pending.value={...pending.value,...job,pending:false};
    }
    busy.value=false;
    bottom();return;
  }
  if(job.status==='failed'){
    forgetJob();throw new Error(job.message || '回答未完成，请重试。');
  }
  if(!pending.value)chatId.value=job.chat_id;
  pending.value={...pending.value,...job,pending:true};
  pendingId.value=job.id;
  sessionStorage.setItem(key,job.id);
  bottom();timer=setTimeout(poll,1800);
}
function failed(e){
  if(['HTTP_403','HTTP_401','HTTP_404','HTTP_409'].includes(e.code))forgetJob();
  busy.value=false;question.value=pending.value?.question || question.value;pending.value=null;
  showError(e);check();
}
async function poll(){
  busy.value=true;error.value='';
  try{await receive(await api.aiAnalysisStatus(pendingId.value));}
  catch(e){failed(e);}
}
async function send(){
  if(!canSend.value)return;
  const body={action:'ask',question:question.value.trim(),pids:selected.value,chat_id:chatId.value,turn:turns.value.length};
  error.value='';busy.value=true;picker.value=false;forgetJob();
  pending.value={question:body.question,pending:true};question.value='';bottom();
  try{await receive(await api.assistantRequest(body));}
  catch(e){failed(e);}
}
onMounted(async()=>{
  await Promise.all([refresh(),check()]);
  if(disposed)return;
  pendingId.value=sessionStorage.getItem(key)||'';
  if(pendingId.value)poll();
  refreshTimer=setInterval(()=>{
    if(!document.hidden){check();if(!busy.value)refresh(false);}
  },12000);
});
onBeforeUnmount(()=>{disposed=true;clearTimeout(timer);clearInterval(refreshTimer);});
</script>

<style scoped>
.assistant{height:calc(100dvh - 64px - 2 * var(--page-padding));min-height:560px;display:grid;grid-template-columns:clamp(208px,19vw,280px) minmax(0,1fr);overflow:hidden;position:relative;color:var(--ink);font-size:14px}
.assistant p,.assistant h2,.assistant h3{margin:0}
.plain{cursor:pointer;background:none;border:0;color:inherit;font:inherit;padding:0;text-align:left}
.assistant button:disabled{cursor:default;opacity:.55}
.muted,.assistant small,.disclaimer{color:var(--muted);font-size:13px;line-height:1.6}
.rail,.body{display:flex;min-height:0;min-width:0;flex-direction:column}
.rail{background:var(--panel-soft);border-right:1px solid var(--line);padding:18px 14px;gap:12px}
.new{gap:8px;justify-content:center}.new span,.send span{font-size:18px;line-height:1}
.rail-title,.meter>span,.bar,.tools,.lib-head,.picker-top,.option,.history-row,.signature,.model,.refs,.actions{display:flex;align-items:center;gap:10px}
.rail-title,.meter>span,.lib-head,.option{justify-content:space-between}
.rail-title{padding:14px 8px 0;color:var(--muted);font-size:13px}
.history{overflow:auto;flex:1}.history p{padding:4px 8px}
.history-row{border-radius:8px;gap:0;margin-bottom:3px}
.title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;padding:12px 9px}
.delete{padding:6px 9px;color:var(--muted);font-size:18px}
.delete:hover{color:var(--danger)}
.history-row:hover,.option:hover{background:var(--row-hover)}
.current,.option[aria-pressed=true]{background:var(--brand-soft);color:var(--brand-strong)}
.meter{padding:16px 7px 2px;border-top:1px solid var(--line)}
.meter span span{color:var(--muted);font-size:13px}
.meter progress{display:block;appearance:none;width:100%;height:5px;border:0;border-radius:8px;overflow:hidden;margin:12px 0 8px;background:var(--line);accent-color:var(--brand)}
.meter progress::-webkit-progress-bar{background:var(--line)}.meter progress::-webkit-progress-value{background:var(--brand)}
.bar{height:62px;flex:none;border-bottom:1px solid var(--line);padding-inline:26px;gap:25px}
.tab{height:100%;border-bottom:2px solid transparent;color:var(--muted-strong);padding-inline:4px}
.active{color:var(--brand-strong);font-weight:600;border-color:var(--brand)}
.model{margin-left:auto;font-size:13px;color:var(--muted-strong);gap:8px;overflow:hidden;white-space:nowrap}
.model i{width:7px;height:7px;background:var(--muted);border-radius:50%;flex:none}.model .online{background:var(--success)}
.feed,.library{flex:1;min-height:0;overflow:auto;overscroll-behavior:contain}
.feed{display:flex;flex-direction:column}
.welcome,.thread,.bottom{width:min(840px,calc(100% - 64px));margin-inline:auto}
.welcome{margin-block:auto;text-align:center;padding-block:36px}
.mark{color:var(--brand-strong);width:64px;height:64px}
.welcome h2{font-size:clamp(22px,2.2vw,30px);letter-spacing:.01em;margin:14px 0 10px;color:var(--ink-strong)}
.welcome p{font-size:14px}
.suggestions{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-top:34px}
.suggestion{border:1px solid var(--line);border-radius:12px;padding:17px 16px;line-height:1.65;background:var(--panel-soft);overflow-wrap:anywhere}
.suggestion small{display:block;margin-bottom:9px;white-space:nowrap;text-overflow:ellipsis;overflow:hidden}
.suggestion small span{float:right;color:var(--brand-strong)}
.suggestion:hover,.composer:focus-within{border-color:var(--brand)}
.suggestion:hover,.selector:hover,.ref:hover{background:var(--brand-soft)}
.bottom{padding:12px 0 15px}.bottom p{margin-bottom:9px}.bottom a{color:var(--brand-strong)}
.composer{border:1px solid var(--line-strong);border-radius:16px;background:var(--panel);padding:13px 16px;position:relative;box-shadow:0 4px 18px #00000008}
.composer textarea{width:100%;resize:none;background:transparent;color:var(--ink);font:inherit;font-size:15px;line-height:1.7;border:none;padding:0;margin:4px 0 6px;outline:none}
.tools small{margin-left:auto;font-variant-numeric:tabular-nums;font-size:12px}
.selector,.ref{background:var(--panel-soft);border:1px solid var(--line);border-radius:8px;padding:6px 10px;font-size:13px}
.send{min-height:34px;gap:8px;padding:6px 15px}
.disclaimer{text-align:center;margin-top:10px;font-size:12px}
.picker{position:absolute;bottom:calc(100% + 6px);left:0;width:min(390px,100%);padding:12px;box-shadow:var(--menu-shadow);border:1px solid var(--line);border-radius:12px;background:var(--panel);z-index:2}
.picker-top button{flex:none;padding-inline:6px;color:var(--brand-strong)}
.picker-top input{min-width:0;flex:1}.options{max-height:min(240px,31dvh);overflow:auto;margin-top:8px}
.option{width:100%;padding:10px;border-radius:6px;overflow-wrap:anywhere}.option small{flex:none}
.notice{margin:12px 18px!important}.notice button{margin-left:10px}
.thread{padding-top:24px}.thread article{margin-bottom:32px}
.copy{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.85;font-size:15px}
.thread .question{width:fit-content;max-width:85%;margin:0 0 24px auto;background:var(--brand-soft);padding:10px 16px;border-radius:14px 14px 2px 14px}
.signature{margin:0 0 10px;color:var(--brand-strong);flex-wrap:wrap}
.run-card{border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin-top:14px;font-size:13px}
.run-heading,.run-row{display:flex;align-items:center;flex-wrap:wrap;gap:6px 14px}
.run-heading span,.run-card p,.run-card small{color:var(--muted);overflow-wrap:anywhere}
.run-card p{margin:8px 0;line-height:1.65}
.run-row{width:100%;border-top:1px solid var(--line);padding:10px 4px;font-variant-numeric:tabular-nums}
.run-row.focused{background:var(--brand-soft)}
.run-row:hover{text-decoration:underline}
.run-row .target,.shortcut,.log-link{color:var(--brand-strong);font-size:12px}
.log-link{margin-left:auto}
.run-card>small{display:block;margin-top:9px}
.refs,.actions{flex-wrap:wrap;gap:8px}
.refs{margin:12px 0 4px;font-size:12px;color:var(--muted)}.ref{color:var(--ink);overflow-wrap:anywhere}
.composer .refs{margin:0 0 8px}
.library{padding:24px 30px}.lib-head{margin-bottom:20px;flex-wrap:wrap}.lib-head h3{font-size:19px;margin-bottom:6px}
.lib-head input{width:min(100%,280px)}
.entry{border-top:1px solid var(--line)}
.entry summary{cursor:pointer;padding:17px 2px;font-weight:600;overflow-wrap:anywhere}
.entry small{float:right;font-weight:400}.ready{color:var(--success)}.running{color:var(--brand-strong)}.failed{color:var(--danger)}
.record{padding:0 16px 22px;display:grid;gap:12px;overflow-wrap:anywhere}
.mobile{display:none}
@media(max-width:980px){
  .assistant{height:calc(100dvh - 174px);min-height:520px;grid-template-columns:minmax(0,1fr)}
  .rail{display:none}.rail.open{display:flex;position:absolute;inset:58px 0 0 0;z-index:3}
  .mobile{display:inline-flex}.bar{padding-inline:14px;gap:14px;height:58px}.tab{flex:none}
  .welcome,.thread,.bottom{width:calc(100% - 32px)}
  .library{padding:16px}.model{max-width:35vw}
}
@media(max-width:650px){
  .suggestions{grid-template-columns:1fr;gap:7px;margin-top:14px}.suggestion{padding:9px 12px}
  .suggestion small{margin-bottom:0;font-size:12px}
  .mark{width:36px;height:36px}.welcome{padding-block:18px}.welcome h2{margin:6px 0}
  .tools small{display:none}.send{margin-left:auto}.bottom{padding-bottom:6px}.composer{padding:9px 10px}
  .tools{gap:8px;font-size:12px}.selector{padding:5px 8px}
  .disclaimer{font-size:11px}.record{padding-inline:2px}
}
</style>
