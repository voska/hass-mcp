/* Page views of this documentation site, counted on its author's own server (rum.mornati.net). Sent: the page's
   path, the previous page, the browser language, the window width and how long the page was visible. No cookie, no
   storage, no identifier; nothing at all when the browser asks not to be tracked (Do Not Track, Global Privacy Control).
   Source: https://github.com/mmornati/coolify-homeserver/blob/main/images/docs-hits/hit.js */
(function () {
  var n = navigator, d = document, w = window, U = 'https://rum.mornati.net/rum/hit';
  if (w.__docsHits) return;
  w.__docsHits = 1;
  if (!n.sendBeacon || n.webdriver || n.doNotTrack == '1' || w.doNotTrack == '1' || n.globalPrivacyControl ||
      /bot|crawl|spider|slurp|headless|lighthouse|pagespeed|preview/i.test(n.userAgent)) return;
  var path, ref = d.referrer, since = 0, seen = 0;
  function send(b) { try { n.sendBeacon(U, JSON.stringify(b)); } catch (e) {} }
  // Time the page was visible since the last report, sent when it is hidden, left or replaced by another page.
  function flush() {
    if (since) { seen += Date.now() - since; since = 0; }
    if (path && seen >= 1000) send({ e: 'leave', p: path, d: Math.round(seen / 1000) });
    seen = 0;
  }
  function view() {
    var p = location.pathname;
    if (p === path) return;
    flush();
    send({ e: 'view', p: p, r: ref, l: n.language, w: w.innerWidth });
    ref = location.origin + p;
    path = p;
    since = d.visibilityState === 'visible' ? Date.now() : 0;
  }
  // MkDocs Material (navigation.instant) and VitePress change pages with pushState.
  var push = history.pushState;
  history.pushState = function () { var r = push.apply(this, arguments); view(); return r; };
  w.addEventListener('popstate', view);
  d.addEventListener('visibilitychange', function () {
    if (d.visibilityState === 'hidden') flush(); else if (!since) since = Date.now();
  });
  w.addEventListener('pagehide', flush);
  view();
})();
