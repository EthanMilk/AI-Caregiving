import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import { createRequire } from 'node:module';
import { mergeContext, requestedContext, contextQuery, contextStorageKey, normalizeContext, resolveDevice, resolveFamilyContext, rememberContext } from '../src/utils/associationContext.mjs';

const selected = { familyId:'family-a', childId:'child-a', agentId:'agent-a', deviceId:'device-two', deviceMac:'30:ed:a0:2b:76:d0' };

test('resolving the same agent family preserves the chosen device instead of choosing the first device', () => {
  const next = mergeContext({ agentId:'agent-a', deviceId:selected.deviceId, deviceMac:selected.deviceMac }, selected);
  assert.equal(next.deviceId, 'device-two');
  const resolved = mergeContext(next, { familyId:'family-a', childId:'child-a', agentId:'agent-a' });
  assert.equal(resolved.deviceId, 'device-two');
});
test('a different agent retires the old family child and physical device', () => {
  assert.deepEqual(mergeContext(selected,{agentId:'agent-b'}),normalizeContext({agentId:'agent-b'}));
});
test('a family change without a canonical child binding clears stale identities', () => {
  assert.deepEqual(mergeContext(selected,{familyId:'family-b'}),normalizeContext({familyId:'family-b'}));
});
test('changing a child to an unbound profile clears the previous physical device', () => {
  const next=mergeContext(selected,{familyId:'family-a',childId:'unbound',agentId:''});
  assert.equal(next.agentId,'');assert.equal(next.deviceId,'');assert.equal(next.deviceMac,'');
});
test('an explicit route for another agent cannot inherit the old child or device', () => {
  const next=requestedContext({state:{deviceContext:selected}},{agentId:'agent-b'});
  assert.equal(next.agentId,'agent-b');assert.equal(next.childId,'');assert.equal(next.deviceMac,'');
});
test('a route with a new MAC does not retain a conflicting stored device id', () => {
  const next=requestedContext({state:{deviceContext:selected}},{deviceMac:'02:00:00:00:00:82'});
  assert.equal(next.deviceId,'');assert.equal(next.deviceMac,'02:00:00:00:00:82');
});
test('multiple devices require an explicit choice and unavailable devices never select another device', () => {
  const devices=[{id:'one',macAddress:'02:00:00:00:00:81'},{id:'two',macAddress:'02:00:00:00:00:82'}];
  assert.equal(resolveDevice(devices,{}),null);
  assert.equal(resolveDevice(devices,{deviceId:'two'}).id,'two');
  assert.equal(resolveDevice([devices[0]],{deviceId:'removed'}),null);
});
test('a different account has a different selection storage key', () => {
  assert.notEqual(contextStorageKey({id:'1'}),contextStorageKey({id:'2'}));assert.equal(contextStorageKey(null),'');
});
test('family resolution matches the actual agent binding rather than the first child', async () => {
  const family={id:'family-a',children:[{id:'child-a',agentId:'agent-a'},{id:'child-b',agentId:'agent-b'}]};
  const next=await resolveFamilyContext([{id:family.id}],{agentId:'agent-b'},async()=>family);
  assert.equal(next.childId,'child-b');assert.equal(next.unresolved,false);
});
test('an agent not bound to any accessible child does not select another child', async () => {
  const next=await resolveFamilyContext([{id:'family-a'}],{agentId:'unknown'},async()=>({id:'family-a',children:[{id:'child-a',agentId:'agent-a'}]}));
  assert.equal(next.childId,'');assert.equal(next.unresolved,true);
});
test('an inaccessible family id is never used to send an API request', async () => {
  let calls=0;const next=await resolveFamilyContext([{id:'family-a'}],{familyId:'forbidden'},async()=>{calls++;});
  assert.equal(calls,0);assert.equal(next.unresolved,true);assert.equal(next.family,null);
});
test('inconsistent explicit child and agent values do not fall back to either child', async () => {
  const next=await resolveFamilyContext([{id:'family-a'}],{childId:'child-a',agentId:'agent-b'},async()=>({id:'family-a',children:[{id:'child-a',agentId:'agent-a'},{id:'child-b',agentId:'agent-b'}]}));
  assert.equal(next.childId,'');assert.equal(next.unresolved,true);
});
test('switching accounts and logging out clear the active selection without mixing stored identities', () => {
  const data=new Map(),localStorage={getItem:k=>data.get(k)||null,setItem:(k,v)=>data.set(k,v),removeItem:k=>data.delete(k)};
  const source=fs.readFileSync(new URL('../src/store/index.js',import.meta.url),'utf8').replace(/^import .*;?\r?$/gm,'').replace('export default new Vuex.Store','globalThis.config = new Vuex.Store');
  const sandbox={Vue:{use(){}},Vuex:{Store:function(config){return config;}},localStorage,mergeContext,normalizeContext,contextStorageKey};
  vm.runInNewContext(source,sandbox);const {state,mutations}=sandbox.config;
  mutations.setUserInfo(state,{id:'user-a'});mutations.setDeviceContext(state,selected);
  mutations.setUserInfo(state,{id:'user-b'});assert.equal(state.deviceContext.agentId,'');
  mutations.setDeviceContext(state,{agentId:'agent-b'});mutations.setUserInfo(state,{id:'user-a'});
  assert.equal(state.deviceContext.agentId,'agent-a');mutations.clearAuth(state);assert.equal(state.deviceContext,null);
  assert.equal(data.has(contextStorageKey({id:'user-a'})),false);assert.equal(data.has(contextStorageKey({id:'user-b'})),true);
});

function panel(request) {
  const source=fs.readFileSync(new URL('../src/components/DeviceAssociationPanel.vue',import.meta.url),'utf8').match(/<script>([\s\S]*?)<\/script>/)[1].replace(/^import .*;\r?$/gm,'').replace('export default','globalThis.component =');
  const sandbox={associationRequest:request,rememberContext,requestedContext,resolveDevice,resolveFamilyContext,contextStorageKey};vm.runInNewContext(source,sandbox);
  const store={state:{token:'first-token',userInfo:{id:'user-a'},deviceContext:{...selected}},commit(_type,changes){this.state.deviceContext=mergeContext(this.state.deviceContext,changes);}};
  const value={...sandbox.component.data(),agentId:selected.agentId,childId:selected.childId,familyId:selected.familyId,childName:'Test child',$store:store,$route:{query:{...selected},fullPath:'/learning?agentId=agent-a'}};
  for(const [name,method] of Object.entries(sandbox.component.methods))value[name]=method.bind(value);
  return value;
}
function delayed(){let resolve;const promise=new Promise(done=>{resolve=done;});return {promise,resolve};}

test('a late association response cannot overwrite an incoming forbidden-family navigation',async()=>{
  const pending=delayed(),value=panel(()=>pending.promise);const loading=value.load();
  value.$route={query:{familyId:'forbidden'},fullPath:'/learning?familyId=forbidden'};
  await value.load();pending.resolve([{id:'agent-a',agentName:'Previous agent'}]);await loading;
  assert.equal(value.items.length,0);assert.equal(value.loading,false);assert.equal(value.$store.state.deviceContext.deviceId,selected.deviceId);
});
test('an ordinary token refresh does not discard a same-account association load',async()=>{
  const pending=delayed(),value=panel(path=>path==='/agent/list'?pending.promise:Promise.resolve([{id:selected.deviceId,macAddress:selected.deviceMac}]));
  const loading=value.load();value.$store.state.token='refreshed-token';pending.resolve([{id:'agent-a',agentName:'Current agent'}]);await loading;
  assert.equal(value.selectedId,selected.deviceId);assert.equal(value.loading,false);
});
test('a late previous-account response cannot publish a selection into the next account',async()=>{
  const pending=delayed(),value=panel(()=>pending.promise);const loading=value.load();
  value.$store.state.userInfo={id:'user-b'};value.$store.state.deviceContext=normalizeContext({agentId:'agent-b'});
  pending.resolve([{id:'agent-a',agentName:'Old account agent'}]);await loading;
  assert.equal(value.items.length,0);assert.equal(value.$store.state.deviceContext.agentId,'agent-b');
});
test('a family member resolves a non-owned agent only through the authorized child metadata endpoint',async()=>{
  const requests=[],value=panel(path=>{requests.push(path);return Promise.resolve(path==='/agent/list'?[]:{id:selected.childId,agentId:selected.agentId,familyId:selected.familyId,devices:[{id:selected.deviceId,macAddress:selected.deviceMac}]});});
  await value.load();assert.equal(value.selectedId,selected.deviceId);assert.equal(requests.some(path=>path.startsWith('/device/bind/')),false);
});
test('a changed child binding cannot expose devices from another agent',async()=>{
  const value=panel(path=>Promise.resolve(path==='/agent/list'?[]:{id:selected.childId,agentId:'another-agent',familyId:selected.familyId,devices:[{id:'another-device',macAddress:'02:00:00:00:00:81'}]}));
  await value.load();assert.equal(value.items.length,0);assert.match(value.error,/关联已发生变化/);
});

function header(router) {
  const require=createRequire(import.meta.url),Vue=require('vue/dist/vue.common.js');
  const source=fs.readFileSync(new URL('../src/components/HeaderBar.vue',import.meta.url),'utf8').match(/<script>([\s\S]*?)<\/script>/)[1].replace(/^import[^\r\n]*/gm,'').replace('export default','globalThis.component =');
  const sandbox={contextQuery,contextStorageKey,mapState:()=>({}),mapActions:()=>({}),ChangePasswordDialog:{},PetPanel:{}};vm.runInNewContext(source,sandbox);
  const value={...sandbox.component.data(),$router:router,$store:{state:{userInfo:{id:'user-a'},deviceContext:{...selected}}},$nextTick:callback=>Vue.nextTick(callback)};
  Object.defineProperty(value,'$route',{get:()=>router.currentRoute});
  for(const [name,method] of Object.entries(sandbox.component.methods))value[name]=method.bind(value);
  sandbox.component.created.call(value);
  return {value,component:sandbox.component,Vue};
}

test('association URL synchronization waits for a lazy device-management navigation',async()=>{
  const require=createRequire(import.meta.url),Vue=require('vue/dist/vue.common.js'),VueRouter=require('vue-router');Vue.use(VueRouter);
  const pending=delayed(),router=new VueRouter({mode:'abstract',routes:[{path:'/home',component:{}},{path:'/device-management',component:()=>pending.promise}]});
  await router.push('/home');const {value,component}=header(router);
  try {
    component.watch['$store.state.deviceContext'].handler.call(value);
    const navigation=router.push({path:'/device-management',query:{agentId:selected.agentId}});navigation.catch(()=>{});
    await Vue.nextTick();assert.equal(router.currentRoute.path,'/home');assert.equal(router.currentRoute.query.agentId,undefined);
    pending.resolve({render(){}});await navigation;await Vue.nextTick();
    assert.equal(router.currentRoute.path,'/device-management');assert.equal(router.currentRoute.query.deviceId,selected.deviceId);
  } finally {component.beforeDestroy.call(value);}
  assert.equal(router.beforeHooks.length,0);assert.equal(router.afterHooks.length,0);
});

test('a destroyed header cannot rewrite the incoming page from its queued selection update',async()=>{
  const require=createRequire(import.meta.url),VueRouter=require('vue-router');
  const router=new VueRouter({mode:'abstract',routes:[{path:'/home',component:{}},{path:'/learning',component:{}}]});await router.push('/home');
  const {value,component,Vue}=header(router);
  component.watch['$store.state.deviceContext'].handler.call(value);component.beforeDestroy.call(value);
  await router.push({path:'/learning',query:{familyId:'explicit-family'}});await Vue.nextTick();
  assert.equal(router.currentRoute.query.familyId,'explicit-family');assert.equal(router.currentRoute.query.agentId,undefined);
});
