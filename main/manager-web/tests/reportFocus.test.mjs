import {describe,it,expect} from 'vitest';
import {buildReportFocus} from '../src/utils/reportFocus.mjs';

const report=()=>({id:'r',body:{schemaVersion:2,coverage:{childMessages:1},
  observations:[{observationId:'O1',title:'提交作业',text:'提交相关表达。',uncertainty:'具体任务与实际动作仍待核实。',interpretation:'一种可能理解'}],
  parentActions:[{title:'提供帮助',observationId:'O1',sampleWords:'我们一起看看怎么提交。'},
    {title:'先了解情境',observationId:'O1',sampleWords:'是哪项任务？已经完成了吗？'}]}});

describe('report focus without new conclusions or importance ranking',()=>{
  it('uses the existing uncertainty verbatim and leaves the source immutable',()=>{
    const value=report(),before=JSON.stringify(value),focus=buildReportFocus(value);
    expect(focus.items[0]).toMatchObject({title:'提交作业',text:value.body.observations[0].uncertainty,uncertain:true,label:'仍待核实'});
    expect(focus.coverage).toContain('1 条孩子表达');
    expect(JSON.stringify(value)).toBe(before);
  });
  it('selects a uniquely linked question instead of assuming the first returned action is most important',()=>{
    const value=report(),focus=buildReportFocus(value);
    expect(focus.defaultConversation).toBe('parent-1-title');
    expect(focus.conversations.find(item=>item.key===focus.defaultConversation).text).toBe(value.body.parentActions[1].sampleWords);
    expect(focus.conversations.map(item=>item.title)).toEqual(value.body.parentActions.map(item=>item.title));
  });
  it('asks for a choice when multiple linked questions are available',()=>{
    const value=report();value.body.parentActions[0].sampleWords='你希望怎样处理？';
    expect(buildReportFocus(value).defaultConversation).toBe('');
  });
  it('does not mix an action linked to another observation into a single-observation preview',()=>{
    const value=report();value.body.parentActions=[{observationId:'O2',title:'另一条的建议',sampleWords:'另一条的问题？'}];
    const focus=buildReportFocus(value);
    expect(focus.conversations).toEqual([]);expect(focus.defaultConversation).toBe('');
    expect(value.body.parentActions).toHaveLength(1);
  });
  it('keeps every observation in source order and does not automatically prefer one topic',()=>{
    const value=report();value.body.observations.push({observationId:'O2',title:'另一条线索',text:'另一条记录',uncertainty:'另一项待核实内容'});
    const focus=buildReportFocus(value);
    expect(focus.items.map(item=>item.text)).toEqual(value.body.observations.map(item=>item.uncertainty));
    expect(focus.defaultConversation).toBe('');
  });
  it('falls back to an explicitly labelled AI clue when no uncertainty was supplied',()=>{
    const value=report();delete value.body.observations[0].uncertainty;
    const item=buildReportFocus(value).items[0];
    expect(item).toMatchObject({text:'提交相关表达。',label:'对话线索 · AI整理',uncertain:false});
    expect(item.text).not.toContain('一种可能理解');
  });
  it('preserves old suggestions without inventing a question or detailed interpretation',()=>{
    const value={body:{observations:[{text:'旧线索'}],parentSuggestions:['旧建议一','旧建议二']}};
    const focus=buildReportFocus(value);
    expect(focus.conversations.map(item=>item.text)).toEqual(value.body.parentSuggestions);
    expect(focus.conversations.every(item=>!item.isWords&&!item.isQuestion)).toBe(true);
    expect(focus.defaultConversation).toBe('');
  });
  it('uses a sole available example when it is not ambiguously associated',()=>{
    const value=report();value.body.parentActions=[value.body.parentActions[0]];
    expect(buildReportFocus(value).defaultConversation).toBe('parent-0-title');
  });
  it('returns no preview, clue, quote or count for a restricted report',()=>{
    const value=report();value.body.restricted=true;
    expect(buildReportFocus(value)).toBe(null);
  });
  it('handles incomplete reports without synthesizing an observation',()=>{
    expect(buildReportFocus({body:{}}).items).toEqual([]);
    expect(buildReportFocus({body:{coverage:{childMessages:'unknown'}}}).coverage).not.toContain('unknown');
  });
});
