import {describe,it,expect} from 'vitest';
import {englishFrame} from '../src/utils/englishLearning.mjs';
describe('English visual learning',()=>{
 it('uses actual audio position without looping at the end or advancing during a pause',()=>{
   const entry={query:'cat',graphemes:['c','a','t']};
   const cue={word:'cat',kind:'spell',steps:[{phase:'spell',index:0,startMs:0,endMs:340},{phase:'spell',index:1,startMs:340,endMs:860},{phase:'spell',index:2,startMs:860,endMs:1300},{phase:'blend',index:0,startMs:1300,endMs:1800}]};
   expect(englishFrame(entry,'spell',400,cue).index).toBe(1);
   expect(englishFrame(entry,'spell',400,cue)).toEqual(englishFrame(entry,'spell',400,cue));
   expect(englishFrame(entry,'spell',900,cue).index).toBe(2);
   expect(englishFrame(entry,'spell',10000,cue).phase).toBe('blend');
   expect(englishFrame({query:'dog'},'spell',400,cue).joined).toBe('d');
 });
 it('shows four spelling letters and three phonics groups for ship',()=>{const entry={query:'ship',graphemes:['sh','i','p']};expect(englishFrame(entry,'overview',0).parts).toEqual(['S','H','I','P']);const f=englishFrame(entry,'overview',3800);expect(f.phase).toBe('phonics');expect(f.parts).toEqual(['sh','i','p']);});
 it('keeps split vowels together and does not invent missing phonics',()=>{expect(englishFrame({query:'cake',graphemes:['c','a_e','k']},'phonics',950).parts[1]).toBe('a_e');expect(englishFrame({query:'window'},'phonics',0).phase).toBe('unavailable');});
 it('rejects invalid words and restarts a bounded animation cycle',()=>{expect(englishFrame({query:'../bad'},'overview',0)).toBe(null);const entry={query:'cat',graphemes:[]};expect(englishFrame(entry,'spell',5050).index).toBe(0);});
 it('keeps the completed combination diagram visible after the sound ends',()=>{
   const entry={query:'cake',graphemes:['c','a_e','k']};
   const cue={word:'cake',kind:'phonics',durationMs:1500,steps:[{phase:'phonics',index:1,startMs:0,endMs:900},{phase:'blend',index:0,startMs:900,endMs:1500}]};
   const frame=englishFrame(entry,'phonics',2000,cue);
   expect(frame.phase).toBe('blend');expect(frame.parts).toEqual(['c','a_e','k']);expect(frame.partType).toBe('phonics');expect(frame.completed).toBe(true);
 });
});
