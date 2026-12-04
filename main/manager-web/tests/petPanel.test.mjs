import Vue from 'vue';
import { parseComponent } from 'vue-template-compiler';
import { afterEach, describe, expect, it, vi } from 'vitest';
import source from '../src/components/PetPanel.vue?raw';
const request=vi.fn();
const script=parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return');
const component=new Function('request','FamilyAccessPanel','PetGrowthPanel',script)(request,{},{});
let vm;
function screen(){vm=new Vue({...component,propsData:{childId:'first'}});vm.visible=true;vm.$message={error:vi.fn(),success:vi.fn(),warning:vi.fn()};return vm;}
function deferred(){let resolve;return {promise:new Promise(done=>{resolve=done;}),resolve:v=>resolve(v)};}
afterEach(()=>{vm?.$destroy();request.mockReset();});
describe('pet family and form isolation',()=>{
 it('discards a workspace arriving after switching child',async()=>{const c=screen(),d=deferred();request.mockReturnValue(d.promise);const pending=c.load();c.childId='second';c.epoch++;d.resolve({profile:{},foods:[{id:'old'}]});await pending;expect(c.workspace.foods).toBeUndefined();});
 it('keeps unsaved preferences when stock refreshes',async()=>{const c=screen();c.form.petName='尚未保存';request.mockResolvedValue({foods:[{id:'apple',quantity:2}],devices:[],role:'OWNER'});await c.refreshActivity();expect(c.form.petName).toBe('尚未保存');expect(c.workspace.foods[0].quantity).toBe(2);});
 it('cannot clear another child after a delayed confirmation',async()=>{const c=screen(),d=deferred();c.$confirm=()=>d.promise;const pending=c.forget();c.childId='second';c.epoch++;d.resolve();await pending;expect(request).not.toHaveBeenCalled();});
 it('prevents viewer edits and clears its polling timer on close',()=>{const c=screen();c.workspace={role:'VIEWER'};expect(c.writable).toBe(false);const timer=setInterval(()=>{},10000);c.timer=timer;c.closed();expect(c.timer).toBe(null);});
 it('round-trips a disabled quiet schedule without changing the daily limit', async () => {
   const panel = screen();
   let profile = { traits: [], interests: [], blockedTopics: [], quietStart: '00:00', quietEnd: '23:30' };
   request.mockImplementation(async (path, method, payload) => {
     if (method === 'PUT') {
       profile = payload;
       return profile;
     }
     return path.includes('/history') ? { items: [], total: 0 } : { role: 'OWNER', profile };
   });

   await panel.load();
   expect(panel.quietHoursEnabled).toBe(true);
   panel.quietHoursEnabled = false;
   await panel.save();
   expect(profile).toMatchObject({ quietStart: '00:00', quietEnd: '00:00' });
   expect(panel.quietHoursEnabled).toBe(false);

   panel.quietHoursEnabled = true;
   await panel.save();
   expect(panel.$message.warning).toHaveBeenCalledOnce();
   expect(profile.quietEnd).toBe('00:00');

   panel.form.quietStart = '22:00';
   panel.form.quietEnd = '07:00';
   await panel.save();
   expect(profile).toMatchObject({ quietStart: '22:00', quietEnd: '07:00' });
   expect(panel.quietHoursEnabled).toBe(true);
 });
 it('retains a game creation identifier after an uncertain response',async()=>{const c=screen();c.workspace={role:'OWNER'};request.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({challengeId:'one',title:'test'});await c.startGame();const event=c.gameEvent;expect(event).toBeTruthy();await c.startGame();expect(request.mock.calls[1][2].eventId).toBe(event);expect(c.game.challengeId).toBe('one');});
 it('cannot show another child a delayed game or feedback',async()=>{const c=screen(),d=deferred();c.workspace={role:'OWNER'};request.mockReturnValue(d.promise);const pending=c.startGame();c.childId='second';c.epoch++;d.resolve({challengeId:'old'});await pending;expect(c.game.challengeId).toBeUndefined();});
 it('does not let a viewer start or answer a game',async()=>{const c=screen();c.workspace={role:'VIEWER'};c.game={challengeId:'one'};await c.startGame();await c.gameTurn('answer');expect(request).not.toHaveBeenCalled();});
});
