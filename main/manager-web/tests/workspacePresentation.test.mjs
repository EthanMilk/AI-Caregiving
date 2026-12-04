import {describe,it,expect} from 'vitest';
import {needsChildSelection,operationLabel} from '../src/utils/workspacePresentation.mjs';
import {dictionaryContent} from '../src/utils/dictionaryPresentation.mjs';
describe('workspace presentation boundaries',()=>{
  it('hides only one confirmed child binding and preserves unresolved or multiple choices',()=>{
    const child={id:'child',agentId:'pet'};
    expect(needsChildSelection([child],'child','pet')).toBe(false);
    expect(needsChildSelection([child],'other','pet')).toBe(true);
    expect(needsChildSelection([child],'child','other-pet')).toBe(true);
    expect(needsChildSelection([{id:'child'}],'child','')).toBe(true);
    expect(needsChildSelection([child,{id:'second',agentId:'second-pet'}],'child','pet')).toBe(true);
    expect(needsChildSelection([],'','')).toBe(false);
  });
  it('describes unprepared words without claiming phonics or a picture exists',()=>{
    const summary=dictionaryContent({language:'en',letters:['B','E','A'],wordAudioAvailable:true,phonicsAvailable:false,meaningZh:'暂无经整理的中文释义',capabilities:{curatedMeaning:false}});
    expect(summary.available).toEqual(['字母拼写图','整词示范音']);
    expect(summary.missing).toEqual(['组合拼读','中文短释义','词义配图']);
  });
  it('keeps actual Chinese diagrams available even when a word has no picture',()=>{
    const summary=dictionaryContent({language:'zh',characters:[{pinyinDiagram:{syllable:'míng'},strokes:['1','2']}],capabilities:{curatedMeaning:true}});
    expect(summary.available).toEqual(['拼音图示','笔顺过程图','中文短释义']);expect(summary.missing).toEqual(['词义配图']);
  });
  it('does not treat an arbitrary image URL as an available local illustration',()=>{
    expect(dictionaryContent({language:'en',letters:['A'],illustrationUrl:'https://example.invalid/image.png'}).missing).toContain('词义配图');
    expect(operationLabel('CHAT_VIEWED')).toBe('查看聊天原文');expect(operationLabel('UNRECOGNIZED')).toBe('其他操作');
  });
});
