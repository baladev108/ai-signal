/* AI Signal service worker — offline reading. Same-origin GET only; nothing is sent anywhere. */
"use strict";
var CACHE = "aisignal-__BUILD__";
var PRECACHE = __PRECACHE__;

self.addEventListener("install", function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) {
    return Promise.all(PRECACHE.map(function (u) { return c.add(u).catch(function () {}); }));
  }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener("activate", function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k.indexOf("aisignal-") === 0 && k !== CACHE; })
      .map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

function cacheFirst(req) {
  return caches.open(CACHE).then(function (cache) {
    return cache.match(req).then(function (hit) {
      if (hit) return hit;
      return fetch(req).then(function (res) { if (res.ok) cache.put(req, res.clone()); return res; });
    });
  });
}

function networkFirst(req, fallback) {
  return caches.open(CACHE).then(function (cache) {
    return fetch(req).then(function (res) {
      if (res.ok) cache.put(req, res.clone());
      return res;
    }).catch(function () {
      return cache.match(req, { ignoreSearch: true }).then(function (hit) {
        return hit || (fallback ? cache.match(fallback) : null) || Response.error();
      });
    });
  });
}

self.addEventListener("fetch", function (e) {
  var req = e.request;
  if (req.method !== "GET") return;
  var url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  var p = url.pathname;
  if (p.indexOf("/assets/") === 0 || p.indexOf("/icons/") === 0) { e.respondWith(cacheFirst(req)); return; }
  if (req.mode === "navigate") { e.respondWith(networkFirst(req, "/")); return; }
  if (p.indexOf("/data/") === 0 && /\.json$/.test(p)) { e.respondWith(networkFirst(req, null)); }
});
