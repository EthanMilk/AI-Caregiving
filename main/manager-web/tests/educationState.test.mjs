import { requestedContext, rememberContext, mergeContext, resolveFamilyContext } from '../src/utils/associationContext.mjs';
import { needsChildSelection } from '../src/utils/workspacePresentation.mjs';
import { dictionaryExamples } from '../src/utils/dictionaryPresentation.mjs';
import { dictionaryInteraction } from '../src/utils/dictionaryInteraction.mjs';
import { mallShelfLocation, mallShelfSelection } from '../src/utils/mallShelfRoute.mjs';
import { requestedAgeStage, rememberAgeStage, ageStagePath } from '../src/utils/ageStages.mjs';
import * as deviceWorkspace from '../src/utils/deviceWorkspace.mjs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

function source(path) {
  return fs.readFileSync(new URL(path,import.meta.url),'utf8')
    .match(/<script>([\s\S]*?)<\/script>/)[1].replace(/^import .*;\r?$/gm,'').replace('export default','globalThis.component =');
}
const learningSource=source('../src/views/LearningManagement.vue');
const shelfSource=source('../src/components/mall/MallBookshelf.vue');
function screen(request,timers={setInterval,clearInterval},services={}){
  const context=vm.createContext({request,monitorRequest:request,getWorkspaceDevices:services.getWorkspaceDevices||(()=>request('/device/child-contexts')),...deviceWorkspace,api:services.api,...timers,window:{crypto:{randomUUID:()=> 'software-test-event'}},HeaderBar:{},FamilyMallPoints:{},AccessibleDrawer:{},LearningWordCard:{},DictionaryBooks:{},DictionaryActivity:{},ReadingExplanation:{},OfflineLearningPanel:{},LearningJourney:{},LearningHome:{},LearningPlans:{},KnowledgeReadingMaterials:{},EducationCourseEditor:{},AgeStagePanel:{},WorkspaceDevicePicker:{},requestedContext,rememberContext,resolveFamilyContext,requestedAgeStage,rememberAgeStage,ageStagePath,needsChildSelection,dictionaryExamples,dictionaryInteraction,mallShelfLocation,mallShelfSelection});
  vm.runInContext(services.source || learningSource,context);
  const component=context.component;
  const value={...Object.assign({},...component.mixins.map(use=>use.data())),...component.data(),$refs:{},$nextTick:async()=>{},$message:{error(){throw new Error('Unexpected UI error');}}};
  const methods=Object.assign({},...component.mixins.map(use=>use.methods),component.methods);
  for(const [name,method] of Object.entries(methods))value[name]=method.bind(value);
  Object.defineProperty(value,'dictionaryActive',{get:component.computed.dictionaryActive.bind(value)});
  value.mount=component.mounted.bind(value);value.cleanup=component.beforeDestroy.bind(value);
  value.childId='first-child';value.tab='dictionary';return value;
}
function shelf(request){
  return screen(request,undefined,{source:shelfSource});
}
function deferred(){let resolve,reject;return {promise:new Promise((done,fail)=>{resolve=done;reject=fail;}),resolve:value=>resolve(value),reject:error=>reject(error)};}

test('switching child replaces stale route context before navigating or refreshing',async()=>{
  const page=screen(async()=>({})), calls=[];
  page.familyId='family';page.children=[{id:'second-child',agentId:'second-agent'}];page.refresh=async()=>{};
  page.$store={state:{deviceContext:{familyId:'family',childId:'first-child',agentId:'first-agent',deviceId:'old-device'}},commit(_,changes){this.state.deviceContext=mergeContext(this.state.deviceContext,changes);}};
  page.$route={query:{familyId:'family',childId:'first-child',agentId:'first-agent',deviceId:'old-device',section:'home'}};
  page.$router={async replace(route){calls.push('replace');page.$route=route;},async push(route){calls.push('push');page.$route=route;}};
  page.tab='home';await page.selectChild('second-child');await page.navigate('courses');
  assert.equal(page.$route.query.childId,'second-child');assert.equal(page.$route.query.agentId,'second-agent');assert.equal(page.$route.query.deviceId,'');
  assert.deepEqual(calls,['replace','push']);
  await page.navigate('courses');assert.equal(calls.length,2);
});

test('browser route-driven tab changes do not rewrite a previous child into history',async()=>{
  const page=screen(async()=>({}));let writes=0;
  page.$store={state:{deviceContext:{childId:'old-child'}}};page.$route={query:{childId:'new-child',section:'records'}};page.$router={replace(){writes++;},push(){writes++;}};
  page.tab='records';await page.tabChanged();assert.equal(writes,0);
});

test('an explicit study action from the mall is scoped to the child loaded by Learning Center', async () => {
  const page=screen(async()=>({}), {setInterval:()=>1,clearInterval:()=>{}});
  const calls=[];
  page.familyId='family';page.writable=true;page.canStudy=true;
  page.initialize=async()=>{};
  page.planWord=async target=>calls.push(target);
  const study={familyId:'family',childId:'first-child',action:'planWord',target:{query:'明',goal:'meaning'}};
  page.$route={query:{section:'plans'},params:{readingStudy:study}};
  await page.mount();
  assert.deepEqual(calls,[study.target]);
  page.childId='other-child';
  await page.mount();
  assert.equal(calls.length,1);
  page.cleanup();
});

test('home daily task opens the actual run without requiring the old course tab',async()=>{
  const page=screen(async path=>path.endsWith('/today/start')?{id:'daily-run',status:'ACTIVE'}:{today:{tasks:[]}});
  page.tab='home';page.canStudy=true;page.writable=true;page.workspace={};
  await page.startToday('task-one');
  assert.equal(page.tab,'home');assert.equal(page.lessonRun.id,'daily-run');assert.equal(page.workspaceRevision,1);
});

test('a delayed home task cannot open after selecting a different child',async()=>{
  const pending=deferred(),page=screen(()=>pending.promise);page.tab='home';page.canStudy=true;page.writable=true;page.workspace={};
  const work=page.startToday('old-task');page.childId='next-child';page.epoch++;pending.resolve({id:'old-run'});await work;
  assert.equal(page.lessonRun,null);
});

test('home review navigation exposes and focuses the full review list',async()=>{
  const page=screen(async()=>({}));let focused=0,scrolled=0;
  page.$refs.reviewsPanel={focus(){focused++;},scrollIntoView(){scrolled++;}};
  await page.navigate('reviews');assert.equal(page.tab,'records');assert.equal(focused,1);assert.equal(scrolled,1);
});

test('destroyed initialization cannot select a family or send another request',async()=>{
  const pending=deferred(),requests=[],page=screen(path=>{requests.push(path);return pending.promise;});
  const loading=page.initialize();page.cleanup();pending.resolve([{id:'previous-family'}]);await loading;
  assert.equal(requests.length,1);assert.equal(page.familyId,'');assert.equal(page.workspaceDevices.length,0);
});

test('preschool profile starts at the suggested stage and keeps an existing zero grade',()=>{
  const page=screen(()=>{});page.workspace={suggestedGrade:0};page.profile=null;page.openProfile();
  assert.equal(page.profileForm.grade,0);assert.equal(page.gradeLabel(0),'学前启蒙');
  assert.equal(page.profileForm.enabled,false);assert.equal(page.profileForm.cloudConsent,false);
  page.workspace={suggestedGrade:3};page.profile={grade:0,enabled:1,cloudConsent:1};page.openProfile();
  assert.equal(page.profileForm.grade,0);assert.equal(page.profileForm.enabled,true);
});

test('a late family response cannot overwrite the more recently selected hardware', async () => {
  const old = deferred();
  const first = { id: 'd1', agentId: 'a1', childId: 'c1', familyId: 'f1' };
  const second = { id: 'd2', agentId: 'a2', childId: 'c2', familyId: 'f2' };
  const page = screen(path => path.endsWith('/f1') ? old.promise : Promise.resolve({
    id: 'f2', children: [{ id: 'c2', agentId: 'a2' }]
  }), undefined, { getWorkspaceDevices: async () => [first, second] });
  page.selectChild = async id => { page.childId = id; };
  page.$route = { query: { deviceId: 'd1' } };
  const pending = page.initialize();
  await Promise.resolve();
  page.$route = { query: { deviceId: 'd2' } };
  await page.initialize();
  old.resolve({ id: 'f1', children: [{ id: 'c1', agentId: 'a1' }] });
  await pending;
  assert.equal(page.childId, 'c2');
  assert.equal(page.workspaceDevice.id, 'd2');
});

test('opening unassigned hardware never loads a child from a stale bookmark URL', async () => {
  const requests = [];
  const page = screen(async (...args) => requests.push(args), undefined, {
    getWorkspaceDevices: async () => [{ id: 'unassigned', agentId: 'fresh' }]
  });
  page.$route = { query: { deviceId: 'unassigned', childId: 'someone-else' } };
  await page.initialize();
  assert.equal(page.childId, '');
  assert.equal(page.workspaceDevice.id, 'unassigned');
  assert.equal(requests.length, 0);
});

test('only the latest same-page record response can replace the current rows',async()=>{
  const first=deferred(),second=deferred();let calls=0;
  const page=screen(()=>++calls===1?first.promise:second.promise);
  const a=page.loadRecords(),b=page.loadRecords();second.resolve({items:[{id:'latest'}],total:2});await b;
  first.resolve({items:[{id:'stale'}],total:1});await a;
  assert.equal(page.records[0].id,'latest');assert.equal(page.recordTotal,2);
});

test('switching child releases an old busy operation without unlocking the new operation',async()=>{
  const old=deferred(),current=deferred(),page=screen(()=>{});page.refresh=async()=>{};
  const a=page.perform(()=>old.promise);assert.equal(page.busy,true);
  await page.selectChild('second-child');assert.equal(page.busy,false);
  const b=page.perform(()=>current.promise);assert.equal(page.busy,true);
  old.resolve();await a;assert.equal(page.busy,true);
  current.resolve();await b;assert.equal(page.busy,false);
});

test('late book results cannot replace the newly selected child bookshelf',async()=>{
  const pending=deferred(),page=shelf(()=>pending.promise);page.bookQuery='test';
  const request=page.searchBooks();page.epoch++;page.childId='second-child';page.books=[{title:'Current family book'}];
  pending.resolve([{title:'Previous family book'}]);await request;
  assert.equal(page.books[0].title,'Current family book');
});
test('late lesson responses cannot open a previous child lesson',async()=>{
  const pending=deferred(),page=screen(()=>pending.promise);const request=page.startLesson('primary-pinyin');
  page.epoch++;page.childId='second-child';pending.resolve({id:'old-run',status:'ACTIVE'});await request;
  assert.equal(page.lessonRun,null);
});
test('changing the dictionary query discards a pending previous pronunciation',async()=>{
  const pending=deferred(),page=screen(()=>pending.promise);page.entry={query:'ship'};page.query='ship';
  const request=page.playPronunciation('spell');page.query='window';pending.resolve({mime:'audio/wav',data:'unused-old-audio'});await request;
  assert.equal(page.audioUrl,'');
});

test('new queries keep only the latest queued lookup while one request is pending',{timeout:3000},async()=>{
  const first=deferred(),latest=deferred(),nextStarted=deferred(),requests=[];
  const page=screen(path=>{requests.push(path);if(requests.length===1)return first.promise;nextStarted.resolve();return latest.promise;});
  page.query='cat';const a=page.lookup();await Promise.resolve();
  page.query='dog';const b=page.lookup();
  page.query='ship';const c=page.lookup();
  assert.equal(requests.length,1);
  first.resolve({query:'cat'});await nextStarted.promise;
  assert.equal(requests.length,2);
  assert.match(requests[1],/query=ship$/);
  latest.resolve({query:'ship'});await Promise.all([a,b,c]);
  assert.equal(page.entry.query,'ship');assert.equal(page.dictionaryLoading,false);
});

test('failed new lookup clears the old card instead of retaining another word picture',async()=>{
  const errors=[],page=screen(async()=>{throw new Error('temporary failure');});
  page.$message.error=message=>errors.push(message);
  page.entry={query:'cat'};page.query='dog';await page.lookup();
  assert.equal(page.entry,null);assert.equal(page.dictionaryStatus,'error');assert.equal(page.dictionaryMessage,'temporary failure');assert.equal(errors.length,0);assert.equal(page.dictionaryLoading,false);
});

test('editing the query stops current playback and invalidates its old picture',()=>{
  const page=screen(()=>{});let pauses=0;
  page.entry={query:'cat'};page.audioUrl='old-audio';page.$refs.audio={pause(){pauses++;}};
  page.query='dog';page.dictionaryInputChanged();
  assert.equal(page.audioUrl,'');assert.equal(page.entry,null);assert.equal(pauses,1);
});

test('changing child cannot start a previous child pending demonstration',async()=>{
  const audio=deferred(),page=screen(path=>path.includes('/pronunciation/')?audio.promise:Promise.resolve({}));
  page.entry={query:'ship'};page.query='ship';
  const playback=page.playPronunciation('spell');await page.selectChild('second-child');
  audio.resolve({mime:'audio/wav',data:'old-child-audio'});await playback;
  assert.equal(page.entry,null);assert.equal(page.audioUrl,'');assert.equal(page.audioState,null);
});

test('slow background refresh cannot pile up polling requests',async()=>{
  const pending=deferred();let requests=0;
  const page=screen(()=>{requests++;return pending.promise;});page.tab='records';
  const first=page.poll();const second=page.poll();assert.equal(requests,1);
  pending.resolve({items:[],total:0});await Promise.all([first,second]);
});

test('leaving during initialization cannot create a polling timer after destruction',async()=>{
  const pending=deferred();let scheduled=0;
  const page=screen(()=>{},{setInterval(){scheduled++;return 1;},clearInterval(){}});
  page.initialize=()=>pending.promise;const mounting=page.mount();
  page.cleanup();pending.resolve();await mounting;
  assert.equal(scheduled,0);assert.equal(page.disposed,true);
});

test('dictionary playback requests a credited recording only after clicking an uncovered English word',async()=>{
  const calls=[],source={locale:'en-US',artist:'Speaker',url:'https://commons.wikimedia.org/wiki/File:En-us-gravity.ogg'};
  const page=screen(async path=>{calls.push(path);return {available:true,mime:'audio/ogg',data:'sample',
    cue:{kind:'word'},recording:source,wordAudioLabel:'美式真人录音'};});
  page.entry={query:'gravity',language:'en',lookupWordRecording:true};page.query='gravity';
  await page.playPronunciation('word');
  assert.deepEqual(calls,['/pronunciation/word?word=gravity&preferRecording=true']);
  assert.equal(page.entry.resolvedWordRecording,source);assert.equal(page.entry.resolvedWordAudioLabel,'美式真人录音');
  assert.equal(page.audioUrl,'data:audio/ogg;base64,sample');
});

test('temporary audio service overload is retryable rather than missing teaching content',async()=>{
  const page=screen(async()=>({available:false,status:'BUSY',reason:'稍后重试'}));
  page.$message.info=()=>{};page.entry={query:'ship'};page.query='ship';
  await page.playPronunciation('phonics');
  assert.equal(page.audioState.status,'busy');assert.equal(page.audioUrl,'');
});

test('leaving the dictionary stops playback and cannot start a late demonstration',async()=>{
  const pending=deferred(),page=screen(()=>pending.promise);let pauses=0;
  page.entry={query:'ship'};page.query='ship';page.$refs.audio={pause(){pauses++;}};
  const playback=page.playPronunciation('phonics');const before=pauses;
  page.tab='courses';await page.tabChanged();
  assert.ok(pauses>before);
  pending.resolve({mime:'audio/wav',data:'hidden-page-audio'});await playback;
  assert.equal(page.audioUrl,'');assert.equal(page.audioState,null);
});

for(const [name,action] of [['erase learning',page=>page.eraseLearning()]]){
  for(const leave of ['switch child','close page'])test(`${name} cannot proceed after ${leave} during confirmation`,async()=>{
    const confirmation=deferred(),calls=[],page=screen(async(...args)=>{calls.push(args);return {};});
    page.$confirm=()=>confirmation.promise;
    const operation=action(page);
    if(leave==='close page')page.cleanup();else{page.childId='second-child';page.epoch++;}
    confirmation.resolve();await operation;
    assert.equal(calls.length,0);
  });
}

test('successful learning erase stops the old dictionary and clears current lesson state',async()=>{
  const calls=[],page=screen(async(...args)=>{calls.push(args);return {};});
  page.$confirm=async()=>{};page.refresh=async()=>{};
  page.entry={query:'cat'};page.audioUrl='old-audio';page.lessonRun={id:'old-run'};
  await page.eraseLearning();
  assert.equal(calls.length,1);assert.equal(calls[0][0],'/children/first-child/data');assert.equal(calls[0][1],'DELETE');
  assert.equal(page.entry,null);assert.equal(page.audioUrl,'');assert.equal(page.lessonRun,null);
});

test('late answer submission cannot fetch or replace a different child lesson',async()=>{
  const post=deferred(),calls=[],page=screen((...args)=>{calls.push(args);return args[1]==='POST'?post.promise:Promise.resolve({id:'old-response'});});
  page.lessonRun={id:'run-a',cursorIndex:0};page.studentAnswer='my first answer';
  const operation=page.submitAnswer();page.childId='second-child';page.epoch++;page.lessonRun={id:'run-b',cursorIndex:1};
  post.resolve({});await operation;
  assert.equal(calls.length,1);assert.equal(calls[0][0],'/children/first-child/runs/run-a/answers');
  assert.equal(calls[0][2].content,'my first answer');assert.equal(page.lessonRun.id,'run-b');
});

test('late next step cannot reset the new child lesson or answer draft',async()=>{
  const next=deferred(),page=screen(()=>next.promise);let refreshes=0;
  page.refresh=async()=>{refreshes++;};page.lessonRun={id:'run-a',cursorIndex:0};
  const operation=page.nextStep();page.childId='second-child';page.epoch++;page.lessonRun={id:'run-b',cursorIndex:3};page.studentAnswer='new draft';
  next.resolve({id:'run-a',cursorIndex:1});await operation;
  assert.equal(page.lessonRun.id,'run-b');assert.equal(page.studentAnswer,'new draft');assert.equal(refreshes,0);
});

test('older reading page cannot replace the most recently requested book',async()=>{
  const first=deferred(),second=deferred(),page=shelf(path=>path.includes('/book-a/')?first.promise:second.promise);
  const a=page.readBook('book-a',0),b=page.readBook('book-b',1);
  second.resolve({id:'book-b',index:1});await b;first.resolve({id:'book-a',index:0});await a;
  assert.equal(page.reading.id,'book-b');assert.equal(page.reading.index,1);
});

test('old reading failure is silent after switching child',async()=>{
  const pending=deferred(),errors=[],page=shelf(()=>pending.promise);page.$message.error=e=>errors.push(e);
  const operation=page.readBook('book-a',0);page.childId='second-child';page.epoch++;
  pending.reject(new Error('previous child request'));await operation;assert.equal(errors.length,0);
});

test('old mutation failure cannot show an error in the next child context',async()=>{
  const pending=deferred(),errors=[],page=screen(()=>{});page.$message.error=e=>errors.push(e);
  const operation=page.perform(()=>pending.promise);page.childId='second-child';page.epoch++;
  pending.reject(new Error('previous operation'));await operation;
  assert.equal(errors.length,0);assert.equal(page.busy,false);
});

test('saving preferences snapshots the submitted form while keeping normal saving available',async()=>{
  const pending=deferred(),calls=[],page=screen((...args)=>{calls.push(args);return pending.promise;});
  page.refresh=async()=>{};page.profileVisible=true;page.profileForm={grade:3,enabled:true};
  const operation=page.saveProfile();page.profileForm.grade=4;
  assert.equal(calls[0][2].grade,3);pending.resolve({});await operation;
  assert.equal(page.profileVisible,false);assert.equal(page.busy,false);
});

test('ordinary answer and next-step flow still updates the current lesson',async()=>{
  const calls=[],page=screen(async(path,method,data)=>{
    calls.push({path,method,data});
    if(path.endsWith('/answers'))return {};
    if(path.endsWith('/next'))return {id:'run-a',cursorIndex:1};
    return {id:'run-a',cursorIndex:0,answers:[{content:'明天'}]};
  });
  page.refresh=async()=>{};page.lessonRun={id:'run-a',cursorIndex:0};page.studentAnswer='明天';
  await page.submitAnswer();assert.equal(page.lessonRun.answers[0].content,'明天');
  await page.nextStep();assert.equal(page.lessonRun.cursorIndex,1);assert.equal(page.studentAnswer,'');
  assert.equal(calls[0].data.content,'明天');assert.equal(calls[0].data.stepIndex,0);
});

test('next-step response does not erase a draft edited while the request was pending',async()=>{
  const pending=deferred(),page=screen(()=>pending.promise);page.refresh=async()=>{};
  page.lessonRun={id:'run-a',cursorIndex:0};page.studentAnswer='old answer';
  const operation=page.nextStep();page.studentAnswer='new draft';
  pending.resolve({id:'run-a',cursorIndex:1});await operation;
  assert.equal(page.studentAnswer,'new draft');
});

test('reading updates the saved position in both the full shelf and search results',async()=>{
  const page=shelf(async(path,method)=>method==='POST'?{saved:true,revision:'8'}:{id:'book-a',index:1,ageStage:'10-13',revision:'7'});
  page.books=[{id:'book-a'}];page.workspace.books=[{id:'book-a'},{id:'book-b',readingIndex:2}];
  await page.readBook('book-a',1);
  assert.equal(page.books[0].readingIndex,1);
  assert.equal(page.workspace.books[0].readingIndex,1);
  assert.equal(page.workspace.books[1].readingIndex,2);
});

test('opening an existing book does not write a bookmark or steal recent reading',async()=>{
  const calls=[],page=shelf(async(path,method)=>{
    calls.push({path,method});return {id:'book-a',index:1,ageStage:'10-13',revision:'7'};
  });
  page.workspace.books=[{id:'book-b',lastReadAt:'2026-11-04T01:00:00Z'}];
  await page.readBook('book-a');
  assert.equal(page.reading.index,1);
  assert.equal(calls.length,1);
  assert.ok(calls[0].path.includes('/read'));
  assert.equal(page.workspace.books[0].id,'book-b');
});

test('shelf polling refreshes progress without dropping the applied search',async()=>{
  const first={id:'book-a',readingIndex:2},second={id:'book-b',readingIndex:1};
  const page=shelf(async path=>path.includes('query=rain')?[first]:[first,second]);
  page.appliedBookQuery='rain';
  page.books=[{id:'book-a',readingIndex:0}];
  await page.loadShelf(page.learningContext());
  assert.equal(page.books.length,1);
  assert.equal(page.books[0].readingIndex,2);
  assert.equal(page.workspace.books.length,2);
});

test('a stale reading position opens the latest bookmark without posting the old page',async()=>{
  const calls=[],page=shelf(async(path,method)=>{
    calls.push({path,method});
    return {id:'book-a',index:path.includes('index=2')?2:1,ageStage:'10-13',revision:4};
  });
  page.$message.info=()=>{};
  page.reading={id:'book-a',index:1,ageStage:'10-13',revision:3};
  await page.readBook('book-a',2);
  assert.equal(page.reading.index,1);
  assert.equal(page.reading.revision,4);
  assert.equal(calls.length,2);
  assert.ok(calls.every(call=>!call.path.includes('/position')));
});

test('a withdrawn book closes the live reader and refreshes the shelf',async()=>{
  const page=shelf(async()=>({allowed:false}));
  page.$message.info=()=>{};
  page.reading={id:'book-a',ageStage:'10-13'};
  let refreshed=false;
  page.saveRoute=async()=>{};page.refreshBooks=async()=>{refreshed=true;};
  await page.verifyReaderAccess();
  assert.equal(page.reading,null);
  assert.equal(refreshed,true);
});

test('older online recommendation failure cannot end the latest loading state',async()=>{
  const first=deferred(),second=deferred(),errors=[],page=shelf(path=>path.endsWith('query=first')?first.promise:second.promise);
  page.$message.error=e=>errors.push(e);page.bookQuery='first';const a=page.searchOnline();
  page.bookQuery='second';const b=page.searchOnline();first.reject(new Error('old failure'));await a;
  assert.equal(page.onlineLoading,true);assert.equal(errors.length,0);
  second.resolve({available:true,items:[{title:'latest'}]});await b;
  assert.equal(page.onlineLoading,false);assert.equal(page.onlineBooks[0].title,'latest');
});

test('older bookshelf failure cannot disturb a newer successful search',async()=>{
  const first=deferred(),second=deferred(),errors=[],page=shelf(path=>path.includes('query=first')?first.promise:second.promise);
  page.$message.error=e=>errors.push(e);page.bookQuery='first';const a=page.searchBooks();
  page.bookQuery='second';const b=page.searchBooks();second.resolve([{title:'latest'}]);await b;
  first.reject(new Error('old failure'));await a;
  assert.equal(errors.length,0);assert.equal(page.books[0].title,'latest');
});


test('record polling keeps the fetched teaching and correction history',async()=>{
  const page=screen(()=>Promise.resolve({items:[{id:'answer',aiStatus:'DONE',aiScore:100}],total:1}));
  page.recordDetailVisible=true;page.recordDetail={id:'answer',question:'原来的题目',history:[{revision:1}],teaching:[{kind:'SIMPLE'}]};
  await page.loadStudyRecords();
  assert.equal(page.recordDetail.aiScore,100);assert.equal(page.recordDetail.history.length,1);assert.equal(page.recordDetail.teaching.length,1);assert.equal(page.recordDetail.question,'原来的题目');
});
