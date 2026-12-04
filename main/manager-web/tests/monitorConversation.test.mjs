import Vue from 'vue';
import { shallowMount } from '@vue/test-utils';
import { parseComponent, compileToFunctions } from 'vue-template-compiler';
import { beforeEach, afterEach, describe, it, expect, vi } from 'vitest';
import source from '../src/components/MonitorConversation.vue?raw';

const request=vi.fn(),sfc=parseComponent(source);
const component={...new Function('monitorRequest',sfc.script.content.replace(/^import .*;$/gm,'').replace('export default','return'))(request),...compileToFunctions(sfc.template.content)};
const messages=[{id:'child-message',role:'CHILD',content:'原有识别文字',correction:'监护人修订文字',excluded:1,createdAt:'2026-11-02T09:00:00+08:00'},{id:'ai-message',role:'ASSISTANT',content:'AI生成的回应'}];
let wrappers=[];
const settle=async()=>{await Promise.resolve();await Vue.nextTick();await Promise.resolve();await Vue.nextTick();};
const mount=(props={})=>{const wrapper=shallowMount(component,{propsData:{childId:'child',sessionId:'session',permitted:true,...props},mocks:{$store:{state:Vue.observable({userInfo:{id:'parent'}})}},directives:{loading(){}},stubs:['el-button','el-pagination']});wrappers.push(wrapper);return wrapper;};
beforeEach(()=>{request.mockReset();request.mockResolvedValue({list:messages,total:'245',page:1});HTMLElement.prototype.scrollIntoView=vi.fn();});
afterEach(()=>{wrappers.forEach(w=>w.destroy());wrappers=[];});

describe('authorized conversation display',()=>{
  it('keeps original text, corrections, exclusions and both speaker roles visible',async()=>{
    const wrapper=mount();await settle();
    for(const text of ['原有识别文字','监护人修订文字','已排除','孩子 · 设备记录','机器人 · AI生成回复','245 条消息'])expect(wrapper.text()).toContain(text);
    expect(wrapper.text()).toContain('不能确认设备实际完整播出');
  });
  it('can read beyond the former two-hundred-message cutoff',async()=>{
    const wrapper=mount();await settle();request.mockResolvedValue({list:[{id:'event201',role:'CHILD',content:'第201条'}],total:245,page:11});
    await wrapper.vm.load(11,false);await settle();expect(request).toHaveBeenLastCalledWith('/children/child/sessions/session/messages?page=11&limit=20');expect(wrapper.text()).toContain('第201条');
  });
  it('locates and marks the exact cited message instead of guessing from its content',async()=>{
    const wrapper=mount({highlightIds:['child-message']});await settle();
    expect(request).toHaveBeenCalledWith('/children/child/sessions/session/messages?page=1&limit=20&anchor=child-message');
    expect(wrapper.findAll('.is-cited')).toHaveLength(1);expect(HTMLElement.prototype.scrollIntoView).not.toHaveBeenCalled();
  });
  it('does not send a chat request when viewing original text is not permitted',async()=>{
    const wrapper=mount({permitted:false,permissionMessage:'未授权查看原文'});await settle();expect(request).not.toHaveBeenCalled();expect(wrapper.text()).toContain('未授权查看原文');
  });
  it('removes previously shown text when the server denies a later page',async()=>{
    const wrapper=mount();await settle();request.mockRejectedValue(new Error('本次仅指定联系人可查看'));
    await wrapper.vm.load(2,false);await settle();expect(wrapper.findAll('.conversation-message')).toHaveLength(0);expect(wrapper.text()).toContain('仅指定联系人');
  });
  it('clears chat immediately when consent is withdrawn',async()=>{
    const wrapper=mount();await settle();await wrapper.setProps({permitted:false});await settle();expect(wrapper.findAll('.conversation-message')).toHaveLength(0);
  });
  it('a delayed reply from another child cannot replace the current conversation',async()=>{
    let oldResolve;request.mockReturnValueOnce(new Promise(resolve=>oldResolve=resolve));
    const wrapper=mount();request.mockResolvedValue({list:[{id:'new',role:'CHILD',content:'另一份档案'}],total:1,page:1});
    await wrapper.setProps({childId:'new-child',sessionId:'new-session'});await settle();oldResolve({list:messages,total:2,page:1});await settle();
    expect(wrapper.text()).toContain('另一份档案');expect(wrapper.text()).not.toContain('原有识别文字');
  });
  it('does not restore a previous account response after the active account changes',async()=>{
    let oldResolve;request.mockReturnValueOnce(new Promise(resolve=>oldResolve=resolve));const wrapper=mount();
    request.mockRejectedValue(new Error('无权查看'));wrapper.vm.$store.state.userInfo={id:'another-parent'};await settle();oldResolve({list:messages,total:2,page:1});await settle();
    expect(wrapper.findAll('.conversation-message')).toHaveLength(0);expect(wrapper.text()).toContain('无权查看');
  });
  it('a same-page refresh preserves the current message scroll position',async()=>{
    const wrapper=mount();await settle();wrapper.vm.$refs.messageList.scrollTop=200;await wrapper.vm.load(1,false);await settle();expect(wrapper.vm.$refs.messageList.scrollTop).toBe(200);
  });
  it('renders message content as text instead of executing markup',async()=>{
    request.mockResolvedValue({list:[{id:'text',role:'CHILD',content:'<img src=x onerror=alert(1)>'}],total:1,page:1});const wrapper=mount();await settle();expect(wrapper.findAll('img')).toHaveLength(0);expect(wrapper.text()).toContain('<img src=x');
  });
});
