'use strict';
(async()=>{
  const $=id=>document.getElementById(id),scope=new URL(location.href).searchParams.get('scope');
  const db=await new Promise((resolve,reject)=>{const r=indexedDB.open('xiaozhi-offline-learning',1);r.onupgradeneeded=()=>r.result.createObjectStore('packs',{keyPath:'scope'});r.onsuccess=()=>resolve(r.result);r.onerror=reject;});
  let row=await new Promise((resolve,reject)=>{const r=db.transaction('packs').objectStore('packs').get(scope);r.onsuccess=()=>resolve(r.result);r.onerror=reject;});
  let closed=false,invalid=false,expiration=null,saving=false,pendingView=null;
  function unavailable(message){invalid=true;clearTimeout(expiration);pendingView=null;$('title').textContent=$('content').textContent=$('progress').textContent='';$('status').textContent=message;$('kind').disabled=$('item').disabled=$('prev').disabled=$('next').disabled=true;}
  if(!row||row.pack.expiresAt<=Date.now()){unavailable('学习包不存在或已过期，请联网后在学习中心重新保存。');db.close();return;}
  const instance=row.instanceId||'',revision=row.pack.revision;
  let kind=row.lastKind==='BOOK'?'BOOK':'LESSON',item,index=0;
  $('kind').value=kind;$('notice').textContent=row.pack.grade+'年级 · '+row.pack.notice;
  function same(value){return value&&(value.instanceId||'')===instance&&value.pack.revision===revision;}
  function arm(){clearTimeout(expiration);expiration=setTimeout(revalidate,Math.max(0,row.pack.expiresAt-Date.now()));}
  function revalidate(){
    if(closed||invalid)return;
    try{const read=db.transaction('packs').objectStore('packs').get(scope);read.onsuccess=()=>{
      if(closed||invalid)return;
      if(!same(read.result))return unavailable('本机学习包已清除或更新，请从学习中心重新打开。');
      if(read.result.pack.expiresAt<=Date.now())return unavailable('学习包已过期，请联网更新。');
      row=read.result;arm();
    };read.onerror=()=>unavailable('暂时无法核对本机内容，请重新打开。');}catch(e){unavailable('本机学习页面已关闭，请重新打开。');}
  }
  function select(remember=true){const list=kind==='LESSON'?row.pack.lessons:row.pack.books;$('item').replaceChildren(...list.map(value=>{const option=document.createElement('option');option.value=value.id;option.textContent=value.title;return option;}));if(row.lastKind===kind&&list.some(x=>x.id===row.lastItem))$('item').value=row.lastItem;change(remember);}
  function change(remember=true){const list=kind==='LESSON'?row.pack.lessons:row.pack.books;item=list.find(x=>x.id===$('item').value);index=row.positions?.[kind+':'+item?.id]||0;render(remember);}
  function render(remember){
    if(closed||invalid)return;
    if(row.pack.expiresAt<=Date.now())return unavailable('学习包已过期，请联网更新。');
    if(!item)return;const pages=kind==='LESSON'?item.steps:item.paragraphs;index=Math.min(Math.max(0,index),pages.length-1);
    $('title').textContent=item.title;const page=pages[index];$('content').textContent=typeof page==='string'?page:page.title+'\n\n'+page.text+'\n\n试着想一想：'+page.question;
    $('progress').textContent=(index+1)+' / '+pages.length;$('prev').disabled=index===0;$('next').disabled=index===pages.length-1;
    if(remember){pendingView={kind,item:item.id,index};flush();}
  }
  // One write transaction and the newest unsaved position during rapid navigation.
  function flush(final=false){
    if((saving&&!final)||!pendingView||closed||invalid)return;
    const viewed=pendingView;pendingView=null;saving=true;let queueFull=false,changed=false;
    let tx;
    try{tx=db.transaction('packs','readwrite');}catch(e){saving=false;return unavailable('本机学习页面已关闭，请重新打开。');}
    const store=tx.objectStore('packs'),read=store.get(scope);
    read.onsuccess=()=>{
      const latest=read.result;
      if(!same(latest)||latest.pack.expiresAt<=Date.now()){changed=true;tx.abort();return;}
      latest.positions=latest.positions||{};latest.positions[viewed.kind+':'+viewed.item]=viewed.index;latest.lastKind=viewed.kind;latest.lastItem=viewed.item;
      queueFull=latest.pending.length>=100;
      if(!queueFull){const id=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');latest.pending.push({id,...viewed});}
      store.put(latest);row=latest;
    };
    tx.oncomplete=()=>{saving=false;if(closed||invalid)return;$('status').textContent=queueFull?'本机阅读位置已保存；待同步记录已达100条，本次浏览未加入同步队列，请联网同步。':'本机阅读位置已保存，联网后可同步浏览记录。';flush();};
    tx.onabort=()=>{saving=false;pendingView=null;if(closed||invalid)return;if(changed)unavailable('学习包已清除、更新或过期，请重新打开。');else $('status').textContent='本次位置保存失败，请检查浏览器可用空间。';};
    tx.onerror=()=>{}; // The abort handler reports the failed transaction once.
  }
  let channel=null;try{if(typeof BroadcastChannel!=='undefined')channel=new BroadcastChannel('xiaozhi-offline-learning');}catch(e){/* Visibility checks still cover browsers without channels. */}
  if(channel)channel.onmessage=event=>{if(event.data?.scope===scope)revalidate();};
  const visible=()=>{if(!document.hidden)revalidate();};document.addEventListener('visibilitychange',visible);
  window.addEventListener('pageshow',event=>{if(event.persisted)location.reload();});
  window.addEventListener('pagehide',()=>{flush(true);closed=true;clearTimeout(expiration);channel?.close();document.removeEventListener('visibilitychange',visible);db.close();},{once:true});
  db.onversionchange=()=>{unavailable('离线内容结构已更新，请重新打开页面。');db.close();};
  $('kind').onchange=()=>{kind=$('kind').value;select();};$('item').onchange=change;$('prev').onclick=()=>{index--;render(true);};$('next').onclick=()=>{index++;render(true);};
  select(false);arm();
})().catch(()=>{document.getElementById('notice').textContent='无法读取本机内容，请从学习中心重新保存离线包。';});
