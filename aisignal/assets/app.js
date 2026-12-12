/* AI Signal — zero-login personalization. Everything lives in localStorage; nothing leaves the browser. */
(function () {
  "use strict";
  var LANES = ["radar", "builders", "gtm", "playbooks"];
  var K = { lanes: "aisignal.lanes", saved: "aisignal.saved", hidden: "aisignal.hidden", source: "aisignal.source" };
  function load(k, d) { try { var v = JSON.parse(localStorage.getItem(k)); return v == null ? d : v; } catch (e) { return d; } }
  function store(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  function $$(s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); }
  function $(s, r) { return (r || document).querySelector(s); }
  var saved = load(K.saved, {});      // id -> {t,u,s,l,ts}
  var hidden = load(K.hidden, []);    // [id]
  var params = new URLSearchParams(location.search);

  function rel(iso) {
    var t = Date.parse(iso); if (!t) return "";
    var m = Math.round((Date.now() - t) / 60000);
    if (m < 60) return Math.max(1, m) + "m ago";
    var h = Math.round(m / 60); if (h < 48) return h + "h ago";
    return Math.round(h / 24) + "d ago";
  }
  $$("time[data-rel]").forEach(function (el) { var r = rel(el.getAttribute("datetime")); if (r) el.textContent = r; });

  // ---- per-card Save / Hide
  function cardInfo(card) {
    var a = $("h3 a", card); var m = $(".m", card);
    return { t: a.textContent, u: a.getAttribute("href"), s: m ? m.textContent : "",
             l: card.getAttribute("data-lane"), ts: card.getAttribute("data-ts") };
  }
  function paintSave(card) {
    var b = $(".save", card); var on = !!saved[card.getAttribute("data-id")];
    b.setAttribute("aria-pressed", on ? "true" : "false"); b.textContent = on ? "★ Saved" : "Save";
  }
  $$(".card").forEach(function (card) {
    var id = card.getAttribute("data-id");
    paintSave(card);
    $(".save", card).addEventListener("click", function () {
      if (saved[id]) delete saved[id]; else saved[id] = cardInfo(card);
      store(K.saved, saved); $$('.card[data-id="' + id + '"]').forEach(paintSave); refresh();
    });
    $(".hide", card).addEventListener("click", function () {
      if (hidden.indexOf(id) < 0) hidden.push(id); store(K.hidden, hidden); refresh();
    });
  });

  var SOURCES = ["all", "official", "unofficial"];
  function pickSource() {
    var v = params.get("source"); if (v === "community") v = "unofficial";
    if (SOURCES.indexOf(v) >= 0) { store(K.source, v); return v; }
    v = load(K.source, "all"); return SOURCES.indexOf(v) >= 0 ? v : "all";
  }
  var state = { period: params.get("period") || "7d", source: pickSource(), topic: params.get("topic") || "all",
                q: (params.get("q") || "").toLowerCase(), saved: false };
  var PERIOD = { "24h": 1, "7d": 7, "30d": 30 };

  function paintGroup(group) {
    var g = group.getAttribute("data-group");
    $$("[data-v]", group).forEach(function (c) {
      var on = c.getAttribute("data-v") === state[g];
      c.classList.toggle("on", on); c.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }
  function syncSource() {
    store(K.source, state.source);
    $$('[data-group="source"]').forEach(paintGroup);
    try {
      var u = new URL(location.href);
      if (state.source === "all") u.searchParams.delete("source"); else u.searchParams.set("source", state.source);
      u.searchParams.delete("kind"); history.replaceState(null, "", u.pathname + u.search + u.hash);
    } catch (e) {}
  }

  // ---- segmented controls / topic tabs
  $$("[data-group]").forEach(function (group) {
    var g = group.getAttribute("data-group");
    $$("[data-v]", group).forEach(function (c) {
      c.addEventListener("click", function () {
        state[g] = c.getAttribute("data-v");
        if (g === "source") syncSource(); else paintGroup(group);
        refresh();
      });
    });
    paintGroup(group);
  });
  var q = $(".q"); var timer;
  if (q) { q.value = state.q; q.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(function () { state.q = q.value.trim().toLowerCase(); refresh(); }, 60); }); }
  $$(".saved-toggle").forEach(function (b) { b.addEventListener("click", function () { state.saved = !state.saved; b.setAttribute("aria-pressed", state.saved ? "true" : "false"); refresh(); }); });
  var rh = $(".reset-hidden"); if (rh) rh.addEventListener("click", function () { hidden = []; store(K.hidden, hidden); refresh(); });
  var rf = $(".reset-filters"); if (rf) rf.addEventListener("click", function () { store(K.source, "all"); location.href = location.pathname; });

  // ---- Today's Brief: Customize panel + My lanes
  var page = document.body.getAttribute("data-page");
  var cz = $(".customize"); var panel = $("#customize-panel");
  function setPanel(open) { if (!cz || !panel) return; panel.hidden = !open; cz.setAttribute("aria-expanded", open ? "true" : "false"); }
  if (cz && panel) {
    cz.addEventListener("click", function () { setPanel(panel.hidden); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !panel.hidden) { setPanel(false); cz.focus(); } });
  }
  var mine = load(K.lanes, LANES.slice());
  if (params.get("lanes")) {
    var fromUrl = params.get("lanes").split(",").filter(function (l) { return LANES.indexOf(l) >= 0; });
    if (fromUrl.length) { mine = fromUrl; store(K.lanes, mine); }
  }
  function paintLanes() {
    $$("[data-lane-pill]").forEach(function (p) { var on = mine.indexOf(p.getAttribute("data-lane-pill")) >= 0; p.classList.toggle("on", on); p.setAttribute("aria-pressed", on ? "true" : "false"); });
    $$(".lane-sec").forEach(function (s) { s.hidden = state.saved || mine.indexOf(s.getAttribute("data-sec")) < 0 || $$(".card:not([hidden])", s).length === 0; });
  }
  $$("[data-lane-pill]").forEach(function (p) {
    p.addEventListener("click", function () {
      var l = p.getAttribute("data-lane-pill"); var i = mine.indexOf(l);
      if (i >= 0) { if (mine.length > 1) mine.splice(i, 1); } else mine.push(l);
      mine = LANES.filter(function (x) { return mine.indexOf(x) >= 0; }); store(K.lanes, mine); paintLanes();
    });
  });
  var cp = $(".copy-preset");
  if (cp) cp.addEventListener("click", function () {
    var url = location.origin + "/?lanes=" + mine.join(",") + (state.source !== "all" ? "&source=" + state.source : ""); var note = $(".copied");
    function done() { note.textContent = "Copied: " + url; }
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(url).then(done, function () { window.prompt("Copy this link", url); });
    else window.prompt("Copy this link", url);
  });

  function renderSaved() {
    var box = $(".saved-sec"); if (!box) return;
    box.hidden = !state.saved;
    var list = $(".saved-list"); list.textContent = "";
    var ids = Object.keys(saved);
    $(".saved-empty").hidden = ids.length > 0;
    ids.forEach(function (id) {
      var x = saved[id]; var art = document.createElement("article"); art.className = "card";
      var meta = document.createElement("div"); meta.className = "meta";
      var s = document.createElement("span"); s.className = "m"; s.textContent = x.s || "";
      meta.appendChild(s);
      if (x.ts && rel(x.ts)) {
        var dot = document.createElement("span"); dot.className = "dot"; dot.textContent = "·";
        var t = document.createElement("span"); t.textContent = rel(x.ts); meta.appendChild(dot); meta.appendChild(t);
      }
      var h = document.createElement("h3"); var a = document.createElement("a");
      a.href = /^https?:\/\//.test(x.u) ? x.u : "#"; a.target = "_blank"; a.rel = "noopener nofollow"; a.textContent = x.t; h.appendChild(a);
      var acts = document.createElement("div"); acts.className = "acts";
      var rm = document.createElement("button"); rm.type = "button"; rm.className = "act"; rm.textContent = "Remove";
      rm.addEventListener("click", function () { delete saved[id]; store(K.saved, saved); $$('.card[data-id="' + id + '"]').forEach(paintSave); refresh(); });
      acts.appendChild(rm); art.appendChild(meta); art.appendChild(h); art.appendChild(acts); list.appendChild(art);
    });
  }

  function refresh() {
    var now = Date.now(); var shown = 0; var hiddenHere = 0;
    var onLane = page !== "brief";
    $$(".lane-sec .card, main > .list .card").forEach(function (c) {
      var id = c.getAttribute("data-id"); var ok = true;
      if (hidden.indexOf(id) >= 0) { ok = false; hiddenHere++; }
      if (ok && state.source !== "all" && c.getAttribute("data-kind") !== state.source) ok = false;
      if (onLane) {
        var ts = Date.parse(c.getAttribute("data-ts")) || now;
        if (ok && now - ts > PERIOD[state.period] * 86400000) ok = false;
        if (ok && state.topic !== "all" && c.getAttribute("data-topic") !== state.topic) ok = false;
        if (ok && state.q && c.getAttribute("data-q").indexOf(state.q) < 0) ok = false;
        if (ok && state.saved && !saved[id]) ok = false;
      }
      c.hidden = !ok; if (ok) shown++;
    });
    if (rh) { rh.hidden = hiddenHere === 0; rh.textContent = "Reset hidden (" + hiddenHere + ")"; }
    if (page === "brief") {
      paintLanes();
      shown = $$(".lane-sec:not([hidden]) .card:not([hidden])").length;
      renderSaved();
    }
    var cnt = $(".count"); if (cnt) cnt.textContent = shown + (shown === 1 ? " item" : " items");
    var empty = $(".empty"); if (empty) empty.hidden = shown > 0 || (page === "brief" && state.saved);
  }
  syncSource();
  refresh();
  var on = $(".nav a.on"); if (on && on.scrollIntoView) on.scrollIntoView({ block: "nearest", inline: "center" });

  // ---- PWA: offline reading via a small same-origin service worker
  if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1")) {
    window.addEventListener("load", function () { navigator.serviceWorker.register("/sw.js").catch(function () {}); });
  }
})();
