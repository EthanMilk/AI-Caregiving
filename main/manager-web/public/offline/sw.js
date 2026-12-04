const CACHE='xiaozhi-offline-shell-v4';
self.addEventListener('install',event=>event.waitUntil(caches.open(CACHE).then(cache=>cache.addAll(['/offline/','/offline/offline.js'].map(url=>new Request(url,{cache:'reload'})))).then(()=>self.skipWaiting())));
self.addEventListener('activate',event=>event.waitUntil(caches.keys().then(names=>Promise.all(names.filter(name=>name.startsWith('xiaozhi-offline-shell-')&&name!==CACHE).map(name=>caches.delete(name)))).then(()=>self.clients.claim())));
self.addEventListener('fetch',event=>{
  const url=new URL(event.request.url);
  if(event.request.method!=='GET'||url.origin!==self.location.origin)return;
  if(url.pathname==='/offline/'||url.pathname==='/offline/index.html'||url.pathname==='/offline/offline.js')
    event.respondWith(caches.match(url.pathname==='/offline/index.html'?'/offline/':url.pathname).then(cached=>cached||fetch(event.request)));
});
