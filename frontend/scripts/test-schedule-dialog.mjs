import assert from 'node:assert/strict';
import {readFile,writeFile,unlink} from 'node:fs/promises';
import {parse,compileScript} from '@vue/compiler-sfc';
import {createSSRApp} from 'vue';
import {renderToString} from '@vue/server-renderer';

// Compile the real component tree, including extracted sections, for SSR assertions.
const compiled = new Map();
async function compileComponent(path) {
  if (compiled.has(path.href)) return compiled.get(path.href);
  const target = new URL(`.schedule-component-test-${process.pid}-${compiled.size}.mjs`,import.meta.url);
  compiled.set(path.href,target);
  const {descriptor}=parse(await readFile(path,'utf8'),{filename:path.pathname});
  let source=compileScript(descriptor,{id:`schedule-regression-${compiled.size}`,inlineTemplate:true}).content;
  const imports=[...source.matchAll(/from\s+(['"])(\.[^'"]+)\1/g)];
  for (const [,quote,relative] of imports) {
    let resolved=new URL(relative,path);
    if (relative.endsWith('.vue')) resolved=await compileComponent(resolved);
    else if (!relative.endsWith('.js')) resolved=new URL(relative+'.js',path);
    source=source.replaceAll(quote+relative+quote,JSON.stringify(resolved.href));
  }
  await writeFile(target,source);
  return target;
}
try {
  const compiledPath=await compileComponent(new URL('../src/components/ScheduleDialog.vue',import.meta.url));
  const {default:Dialog}=await import(compiledPath.href);
  const renderDialog=props=>renderToString(createSSRApp(Dialog,props).directive('glass',{}));
  const props={open:true,loading:false,saving:false,task:{id:'second'},error:'配置已被其他操作修改',schedule:{form:{version:1,task_name:'保留的修改',schedule_type:'interval_minutes',interval_minutes:3}}};
  const savedError=await renderDialog(props);
  assert.match(savedError,/配置保存失败/);
  assert.match(savedError,/class="schedule-form"/,'A failed save must retain the form');
  assert.match(savedError,/value="保留的修改"/);
  assert.match(savedError,/id="interval-minutes"[^>]*value="3"/);
  assert.match(savedError,/type="submit" disabled>保存配置<\/button>/);
  assert.match(savedError,/重新加载配置/);
  const loadError=await renderDialog({...props,schedule:null});
  assert.match(loadError,/配置加载失败/);
  assert.doesNotMatch(loadError,/class="schedule-form"/);
  assert.match(loadError,/重新加载配置/);
  const multiple=await renderDialog({...props,error:'',schedule:{source:'database',form:{schedule_type:'daily_times',daily_times:['05:05','06:55'],owner:'责任人',memory_mb:512}},preview:[{date:'2026-11-15',time:'05:05:00',datetime:'2026-11-15 05:05:00'}]});
  assert.match(multiple,/id="daily-time-0"[^>]*value="05:05"/);
  assert.match(multiple,/id="daily-time-1"[^>]*value="06:55"/);
  assert.match(multiple,/id="task-memory"[^>]*value="512"/);
  assert.match(multiple,/原负责人为 责任人/);
  assert.match(multiple,/<button[^>]*id="schedule-owner"/);
  assert.doesNotMatch(multiple,/<input[^>]*id="schedule-owner"/,'The owner field accepts directory selections only');
  assert.match(multiple,/<fieldset[^>]*disabled>/,'A legacy name alone cannot enable notification delivery');
  assert.match(multiple,/class="[^"]* modal-drawer"/);
  assert.doesNotMatch(multiple,/配置分工/);
  assert.match(multiple,/aria-label="未来执行时间"/);
  assert.match(multiple,/05:05:00/);
  const selectedOwners=await renderDialog({...props,error:'',schedule:{source:'database',form:{
    owner:'王明、赵宁',owner_ids:['contact-a','contact-b'],owner_email_on_failure:true,
  }}});
  assert.match(selectedOwners,/aria-label="移除王明"/);
  assert.match(selectedOwners,/aria-label="移除赵宁"/);
  assert.match(selectedOwners,/<input[^>]*type="checkbox"[^>]*checked[^>]*>\s*执行失败或超时时发送错误信息/);
  assert.doesNotMatch(selectedOwners,/本次将修改/,'Opening a saved multi-owner schedule leaves its draft clean');
  const unsavedDefaults=await renderDialog({...props,error:'',schedule:{
    source:'unconfigured',configured:false,form:{version:0,task_name:'首次配置'},
  }});
  assert.match(unsavedDefaults,/可以保存当前默认配置/);
  assert.match(unsavedDefaults,/type="submit">保存配置<\/button>/);
  const previewError=await renderDialog({...props,error:'',previewError:'规则尚未填写完整'});
  assert.match(previewError,/预览失败/);
  assert.match(previewError,/规则尚未填写完整/);
  console.log('Split schedule sections retain edits, strategy fields, resources and preview behavior.');
} finally {
  await Promise.all([...compiled.values()].map(path=>unlink(path).catch(error=>{if(error.code!=='ENOENT')throw error;})));
}
