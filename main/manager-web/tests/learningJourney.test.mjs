import Vue from 'vue';
import {parseComponent} from 'vue-template-compiler';
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest';
import journeySource from '../src/components/LearningJourney.vue?raw';
import editorSource from '../src/components/EducationCourseEditor.vue?raw';

const request=vi.fn(),mounted=[];
function component(source,extra={}){const script=parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return');return new Function('request',...Object.keys(extra),script)(request,...Object.values(extra));}
const Journey=component(journeySource,{EducationCourseEditor:{}}),Editor=component(editorSource);
function mount(type,props){const value=new Vue({...type,propsData:props});mounted.push(value);return value;}
function deferred(){let resolve;return {promise:new Promise(done=>resolve=done),resolve};}
beforeEach(()=>request.mockReset());afterEach(()=>mounted.splice(0).forEach(v=>v.$destroy()));

describe('daily learning and report ownership',()=>{
 it('starts the requested durable task and emits its actual run',async()=>{
  request.mockResolvedValue({id:'saved-run',cursorIndex:1});const page=mount(Journey,{childId:'first',section:'courses',writable:true});const run=vi.fn();page.$on('run',run);await page.start('daily-task');
  expect(request).toHaveBeenCalledWith('/children/first/today/start','POST',{taskId:'daily-task'});expect(run).toHaveBeenCalledWith({id:'saved-run',cursorIndex:1});
 });
 it('switching child prevents a late task from opening in the new profile',async()=>{
  const wait=deferred();request.mockReturnValue(wait.promise);const page=mount(Journey,{childId:'first',section:'courses',writable:true});const run=vi.fn();page.$on('run',run);const work=page.start('old');page.childId='second';await Vue.nextTick();wait.resolve({id:'old-run'});await work;expect(run).not.toHaveBeenCalled();expect(page.busy).toBe(false);
 });
 it('historical records cannot start or rebuild daily tasks',async()=>{
  const page=mount(Journey,{childId:'first',section:'courses',writable:true,historical:true});await page.start();await page.rebuild();expect(request).not.toHaveBeenCalled();
 });
 it('only the latest report filter may replace the report',async()=>{
  const first=deferred(),second=deferred();request.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);const page=mount(Journey,{childId:'first',ageStage:'6-9',section:'records'});
  const old=page.load();page.subject='数学';const current=page.load();second.resolve({summary:{},knowledge:[],records:[],label:'latest'});await current;first.resolve({label:'old'});await old;expect(page.report.label).toBe('latest');expect(request.mock.calls[1][0]).toContain('subject=%E6%95%B0%E5%AD%A6');
 });
 it('exports with the Shanghai study date across the UTC midnight boundary',()=>{
  vi.useFakeTimers();vi.setSystemTime(new Date('2026-11-15T17:00:00Z'));
  const originalCreate=URL.createObjectURL,originalRevoke=URL.revokeObjectURL,anchor=document.createElement('a');
  URL.createObjectURL=vi.fn().mockReturnValue('blob:education-test');URL.revokeObjectURL=vi.fn();
  vi.spyOn(anchor,'click').mockImplementation(()=>{});vi.spyOn(document,'createElement').mockReturnValue(anchor);
  try{const page=mount(Journey,{childId:'first',section:'records'});page.report={records:[]};page.exportReport();expect(anchor.download).toBe('学习记录-2026-11-16.csv');}
  finally{vi.restoreAllMocks();URL.createObjectURL=originalCreate;URL.revokeObjectURL=originalRevoke;vi.useRealTimers();}
 });
});
describe('course draft and publication ownership',()=>{
 it('does not publish without an explicit content review',async()=>{
  const page=mount(Editor,{childId:'first'});page.create();await page.save(true);expect(request).not.toHaveBeenCalled();
 });
 it('publishes exactly the revision returned by saving the reviewed content',async()=>{
  request.mockResolvedValueOnce({id:'course-one',revision:3}).mockResolvedValueOnce(null).mockResolvedValueOnce([]);
  const page=mount(Editor,{childId:'first'});page.create();page.reviewed=true;await page.save(true);expect(request.mock.calls[1]).toEqual(['/children/first/courses/course-one/publish','POST',{revision:3,reviewed:true}]);
 });
 it('switching child during save prevents a subsequent publish',async()=>{
  const wait=deferred();request.mockReturnValueOnce(wait.promise).mockResolvedValue([]);const page=mount(Editor,{childId:'first'});page.create();page.reviewed=true;const work=page.save(true);page.childId='second';await Vue.nextTick();wait.resolve({id:'old-course',revision:1});await work;expect(request.mock.calls.some(call=>call[0].endsWith('/publish'))).toBe(false);
 });
 it('restores a draft without silently retaining content-review approval',()=>{
  const page=mount(Editor,{childId:'first'});page.reviewed=true;page.edit({id:'course-one',revision:2,draftJson:JSON.stringify({title:'基础课',steps:[{accepted:['5','五']}]})});expect(page.reviewed).toBe(false);expect(page.form.steps[0].answerLines).toBe('5\n五');expect(page.form.revision).toBe(2);
 });
});
