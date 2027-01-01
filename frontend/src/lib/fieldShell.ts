// Cache only the anonymous shell. Survey data lives exclusively in encrypted IndexedDB.
export async function cacheFieldShell() {
  const path = window.location.pathname;
  if (!/^\/(?:en\/|fr\/|fa\/)?field$/.test(path) || !navigator.serviceWorker || !window.caches) throw Error("Offline shell unavailable");
  const reg = await navigator.serviceWorker.register("/field-sw.js",{scope:path});
  if (!reg.active) {
    const worker = reg.installing || reg.waiting;
    if (!worker) throw Error("Worker missing");
    await new Promise<void>((resolve,reject) => {
      function check() {
        if (worker!.state === "activated") resolve();
        if (worker!.state === "redundant") reject(Error("Worker failed"));
      }
      worker.addEventListener("statechange",check);
      check();
    });
  }
  const cache = await caches.open("survey-shell-v1:" + path);
  const clean = async (url:string, type:RegExp) => {
    const response = await fetch(url,{credentials:"omit",redirect:"error",cache:"no-store"});
    if (!response.ok || !type.test(response.headers.get("Content-Type") || "")) throw Error("Invalid offline asset");
    return response;
  };
  const html = await clean(path,/text\/html/);
  const doc = new DOMParser().parseFromString(await html.clone().text(),"text/html");
  const assets = Array.from(doc.querySelectorAll<HTMLScriptElement | HTMLLinkElement>('script[src],link[rel="stylesheet"]'))
    .map(node => new URL("src" in node ? node.src : node.href))
    .filter(url => url.origin === location.origin && url.pathname.startsWith("/_next/static/"));
  if (!assets.some(url => url.pathname.endsWith(".js"))) throw Error("Missing application bundle");
  await Promise.all(assets.map(async url => cache.put(url.href,await clean(url.href,/javascript|text\/css/))));
  await cache.put(path,html);
  const keep = new Set([location.origin + path,...assets.map(url => url.href)]);
  for (const request of await cache.keys()) if (!keep.has(request.url)) await cache.delete(request);
}
