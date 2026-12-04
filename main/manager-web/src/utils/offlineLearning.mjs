const STORE='packs';
function notify(scope){if(typeof BroadcastChannel==='undefined')return;try{const channel=new BroadcastChannel('xiaozhi-offline-learning');channel.postMessage({scope});channel.close();}catch(e){/* Storage already committed; another tab rechecks when it becomes visible. */}}
export async function database(){
  return new Promise((resolve,reject)=>{
    const open=indexedDB.open('xiaozhi-offline-learning',1);
    open.onupgradeneeded=()=>open.result.createObjectStore(STORE,{keyPath:'scope'});
    open.onsuccess=()=>{open.result.onversionchange=()=>open.result.close();resolve(open.result);};open.onerror=()=>reject(new Error('浏览器无法保存离线内容'));
  });
}
export function transact(db,mode,callback){return new Promise((resolve,reject)=>{
  const tx=db.transaction(STORE,mode),store=tx.objectStore(STORE);let result;
  try{result=callback(store);}catch(e){tx.abort();reject(e);return;}
  tx.oncomplete=()=>resolve(result?.result);tx.onerror=()=>reject(new Error('离线内容保存失败'));tx.onabort=()=>reject(new Error('离线操作已取消'));
});}
export async function savePack(pack){
  if(pack.schema!==1||!pack.scope||JSON.stringify(pack).length>131072)throw new Error('离线学习包格式无效');
  const db=await database();
  try{
    await new Promise((resolve,reject)=>{
      const tx=db.transaction(STORE,'readwrite'),store=tx.objectStore(STORE),read=store.get(pack.scope);let conflict=false;
      read.onsuccess=()=>{const old=read.result;
        const same=old?.pack.revision===pack.revision&&old?.pack.grant===pack.grant;
        if(old&&old.pending?.length&&!same){conflict=true;tx.abort();return;}
        store.put({scope:pack.scope,instanceId:same?old.instanceId||crypto.randomUUID():crypto.randomUUID(),pack,pending:old?.pending||[],positions:same?old.positions||{}:{},
          lastKind:same?old.lastKind:undefined,lastItem:same?old.lastItem:undefined});
      };
      tx.oncomplete=resolve;tx.onabort=()=>reject(new Error(conflict?'还有旧版本离线记录未同步，请先同步或清除':'离线内容保存失败'));tx.onerror=()=>reject(new Error('离线内容保存失败'));
    });
    notify(pack.scope);
  }finally{db.close();}
}
export async function savedPack(scope){const db=await database();try{return await transact(db,'readonly',s=>s.get(scope));}finally{db.close();}}
export async function acknowledgePack(scope,accepted){
  const db=await database();
  try{return await new Promise((resolve,reject)=>{
    const tx=db.transaction(STORE,'readwrite'),store=tx.objectStore(STORE),read=store.get(scope);
    read.onsuccess=()=>{const row=read.result;if(row){row.pending=row.pending.filter(e=>!accepted.includes(e.id));store.put(row);}};
    tx.oncomplete=resolve;tx.onerror=()=>reject(new Error('本机同步状态保存失败'));tx.onabort=()=>reject(new Error('本机同步状态保存已取消'));
  });}finally{db.close();}
}
export async function removePack(scope){const db=await database();try{await transact(db,'readwrite',s=>s.delete(scope));notify(scope);}finally{db.close();}}
