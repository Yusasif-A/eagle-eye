/* Eagle Eye public dashboard.
 * Everything is driven by one filter state, mirrored in the URL so any view can be shared:
 *   /?lga=30&ward=05&party=APC&status=problems      /pu/29-30-05-004
 */
(function () {
  "use strict";
  var API = window.EE_API || "";
  var $ = function (s, el) { return (el || document).querySelector(s); };
  var $$ = function (s, el) { return Array.prototype.slice.call((el || document).querySelectorAll(s)); };

  var META = null;
  var PARTY = {};                       // key -> {name, color}
  var S = { lga: "", ward: "", party: "", status: "problems", sort: "gap", q: "", skip: 0 };
  var PAGE = 24;
  var map, layer;

  var STATUS_COLORS = {
    match: "var(--ok)", mismatch: "var(--bad)", contested: "var(--warn)",
    citizen_only: "var(--info)", irev_only: "var(--mute)", no_data: "var(--line-strong)"
  };
  var STATUS_HEX = { match: "#12804f", mismatch: "#d0302a", contested: "#c27c00", citizen_only: "#2f5fb5", irev_only: "#8a938e", no_data: "#c5cac4" };
  var CHIPS = [
    { key: "problems", label: "Mismatches", dot: "#d0302a" }, { key: "", label: "All units" },
    { key: "match", label: "Matches", dot: "#12804f" }, { key: "mismatch", label: "Wrong numbers", dot: "#d0302a" },
    { key: "contested", label: "Disputed", dot: "#c27c00" }, { key: "citizen_only", label: "Not on IReV", dot: "#2f5fb5" },
    { key: "irev_only", label: "No photo yet", dot: "#8a938e" }
  ];

  // ── Utilities ────────────────────────────────────────────────────────────
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function fmt(n) { return n == null ? "—" : Number(n).toLocaleString("en-NG"); }
  function pct(a, b) { return b ? Math.round(100 * a / b) : 0; }
  function color(p) { return (PARTY[p] && PARTY[p].color) || "#6d7a85"; }
  function sw(p) { return '<span class="swatch" style="background:' + color(p) + '"></span>'; }
  function ago(iso) {
    if (!iso) return "";
    var s = (Date.now() - new Date(iso).getTime()) / 1000;
    if (s < 60) return "just now";
    if (s < 3600) return Math.floor(s / 60) + " min ago";
    if (s < 86400) return Math.floor(s / 3600) + " h ago";
    return new Date(iso).toLocaleDateString("en-NG", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  }
  function media(id) { return id ? API + "/api/public/media/" + id : ""; }
  function badge(status, label) { return '<span class="badge st-' + status + '">' + esc(label) + "</span>"; }
  function verdictBadge(v) {
    var labels = { trusted: "Verified", needs_review: "Needs a check", suspicious: "Suspicious" };
    return v ? '<span class="badge v-' + v + '">' + labels[v] + "</span>" : "";
  }
  function toast(msg) { var t = $("#toast"); t.textContent = msg; t.classList.add("on"); setTimeout(function () { t.classList.remove("on"); }, 2600); }
  function get(path) {
    return fetch(API + path).then(function (r) {
      if (!r.ok) return r.json().catch(function () { return {}; }).then(function (b) { throw new Error(b.detail || r.statusText); });
      return r.json();
    });
  }
  function qs(extra) {
    var p = new URLSearchParams();
    ["lga", "ward", "party"].forEach(function (k) { if (S[k]) p.set(k, S[k]); });
    Object.keys(extra || {}).forEach(function (k) { if (extra[k] !== "" && extra[k] != null) p.set(k, extra[k]); });
    var s = p.toString();
    return s ? "?" + s : "";
  }
  function lgaName(code) { var l = (META.lgas || []).find(function (x) { return x.code === code; }); return l ? l.name : code; }

  // ── Theme ────────────────────────────────────────────────────────────────
  (function () {
    var saved = null;
    try { saved = localStorage.getItem("ee-theme"); } catch (e) {}
    if (saved) document.documentElement.setAttribute("data-theme", saved);
    $("#themeBtn").addEventListener("click", function () {
      var dark = document.documentElement.getAttribute("data-theme") === "dark" ||
        (!document.documentElement.getAttribute("data-theme") && matchMedia("(prefers-color-scheme: dark)").matches);
      var next = dark ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try { localStorage.setItem("ee-theme", next); } catch (e) {}
    });
  })();

  // ── URL state ────────────────────────────────────────────────────────────
  function readUrl() {
    var p = new URLSearchParams(location.search);
    S.lga = p.get("lga") || ""; S.ward = p.get("ward") || ""; S.party = (p.get("party") || "").toUpperCase();
    if (p.has("status")) S.status = p.get("status");
  }
  function writeUrl() {
    var path = location.pathname.indexOf("/pu/") === 0 ? "/" : location.pathname;
    var q = qs(); if (S.status !== "problems") q += (q ? "&" : "?") + "status=" + S.status;
    history.replaceState(null, "", path + q + location.hash);
  }

  // ── Filters ──────────────────────────────────────────────────────────────
  function fillSelect(sel, rows, placeholder, value) {
    sel.innerHTML = '<option value="">' + placeholder + "</option>" + rows.map(function (r) {
      return '<option value="' + esc(r.value) + '"' + (r.value === value ? " selected" : "") + ">" + esc(r.label) + "</option>";
    }).join("");
  }
  function setupFilters() {
    fillSelect($("#fLga"), META.lgas.filter(function (l) { return l.units; }).map(function (l) {
      return { value: l.code, label: l.name + " (" + l.units + ")" };
    }), "All LGAs", S.lga);
    fillSelect($("#uLga"), META.lgas.filter(function (l) { return l.units; }).map(function (l) {
      return { value: l.code, label: l.name };
    }), "All LGAs", S.lga);
    $("#uLga").addEventListener("change", function () { S.lga = this.value; S.ward = ""; changed(true); });
    fillSelect($("#fParty"), META.parties.map(function (p) { return { value: p.key, label: p.key + " · " + p.name }; }), "All parties", S.party);
    $("#fStatus").innerHTML = CHIPS.map(function (c) {
      return '<button class="chip' + (S.status === c.key ? " on" : "") + '" data-status="' + c.key + '">' +
        (c.dot ? '<span class="dot" style="background:' + c.dot + '"></span>' : "") + esc(c.label) + "</button>";
    }).join("");
    $("#fLga").addEventListener("change", function () { S.lga = this.value; S.ward = ""; changed(true); });
    $("#fWard").addEventListener("change", function () { S.ward = this.value; changed(true); });
    $("#fUnit").addEventListener("change", function () { if (this.value) openUnit(this.value); this.value = ""; });
    $("#fParty").addEventListener("change", function () { S.party = this.value; if (S.party && S.sort === "gap") { } changed(); });
    $("#fStatus").addEventListener("click", function (e) {
      var b = e.target.closest("[data-status]"); if (!b) return;
      S.status = b.getAttribute("data-status"); S.skip = 0; writeUrl(); syncFilterUi(); loadUnits();
    });
    $("#resetBtn").addEventListener("click", function () { S.lga = ""; S.ward = ""; S.party = ""; changed(true); });
  }
  var wardName = "";
  function syncCrumbs() {
    var c = ['<a href="#" data-go="state">' + esc(META.election.state || "All") + "</a>"];
    if (S.lga) c.push('<span class="sep">›</span><a href="#" data-go="lga">' + esc(lgaName(S.lga)) + "</a>");
    if (S.ward) c.push('<span class="sep">›</span><span>' + esc(wardName || ("Ward " + S.ward)) + "</span>");
    $("#crumbs").innerHTML = c.join("");
  }
  function syncFilterUi() {
    if (!S.ward) wardName = "";
    $("#fLga").value = S.lga;
    if ($("#uLga")) $("#uLga").value = S.lga;
    $("#fParty").value = S.party;
    $$("#fStatus .chip").forEach(function (c) { c.classList.toggle("on", c.getAttribute("data-status") === S.status); });
    var wardSel = $("#fWard"), unitSel = $("#fUnit");
    if (!S.lga) {
      fillSelect(wardSel, [], "All wards"); wardSel.disabled = true;
      fillSelect(unitSel, [], "Polling unit…"); unitSel.disabled = true;
    } else {
      get("/api/public/wards?lga=" + S.lga).then(function (d) {
        fillSelect(wardSel, d.rows.map(function (w) { return { value: w.code, label: w.name + " (" + w.units + ")" }; }), "All wards", S.ward);
        wardSel.disabled = false;
        var w = d.rows.find(function (x) { return x.code === S.ward; });
        if (w && w.name !== wardName) { wardName = w.name; syncCrumbs(); }
      });
      get("/api/public/units-in?lga=" + S.lga + (S.ward ? "&ward=" + S.ward : "")).then(function (d) {
        fillSelect(unitSel, d.rows.map(function (u) { return { value: u.pu_code, label: u.pu_num + " · " + (u.name || "") }; }), "Polling unit…", "");
        unitSel.disabled = !d.rows.length;
      });
    }
    $("#resetBtn").hidden = !(S.lga || S.party);
    syncCrumbs();
  }
  $("#crumbs").addEventListener("click", function (e) {
    var a = e.target.closest("[data-go]"); if (!a) return; e.preventDefault();
    if (a.getAttribute("data-go") === "state") { S.lga = ""; S.ward = ""; } else { S.ward = ""; }
    changed(true);
  });

  function changed(areaChanged) {
    S.skip = 0;
    writeUrl();
    syncFilterUi();
    refresh(areaChanged);
  }

  // ── Hero tiles: two sources, two groups ──────────────────────────────────
  function tile(x) {
    return '<div class="tile ' + (x.cls || "") + '"><div class="k">' + x.k + '</div><div class="v num' + (x.sm ? " sm" : "") + '">' + x.v + '</div><div class="s">' + x.s + "</div>" +
      (x.bar != null ? '<div class="bar-mini"><i style="width:' + x.bar + '%"></i></div>' : "") + "</div>";
  }
  function renderTiles(t) {
    var where = S.ward ? (wardName || "this ward") : S.lga ? lgaName(S.lga) : (META.election.state || "all areas");
    var lead = t.leader_irev;
    $("#tilesIrev").innerHTML = [
      { k: "Polling units", v: fmt(t.with_irev), s: esc(where) },
      { k: "Valid votes", v: fmt(t.irev_valid), s: lead ? esc(lead) + " leads" : "", sm: t.irev_valid > 999999 },
      { k: "Parties", v: fmt(Object.keys(t.irev_totals || {}).filter(function (p) { return t.irev_totals[p] > 0; }).length), s: "on the ballot" }
    ].map(tile).join("");
    $("#tilesCit").innerHTML = [
      { k: "Photos in", v: fmt(t.uploads), s: fmt(t.with_citizen) + " units", cls: "ok", bar: pct(t.with_citizen, t.units) },
      { k: "Match", v: fmt(t.by_status.match), s: t.compared ? t.match_rate + "%" : "—", cls: "ok" },
      { k: "Mismatch", v: fmt(t.mismatch + t.contested), s: fmt(t.votes_in_question) + " votes", cls: "bad" },
      { k: "Fakes stopped", v: fmt(t.flagged_uploads), s: "edited / AI", cls: "warn" }
    ].map(tile).join("");
    renderRace(t);
    renderDonut(t, where);
  }

  // Overall vote share, every polling unit in view, as one ring.
  function renderDonut(t, where) {
    var v = t.irev_totals || {}, total = t.irev_valid || 0;
    var ps = Object.keys(v).filter(function (p) { return v[p] > 0; }).sort(function (a, b) { return v[b] - v[a]; });
    if (!total) { $("#donut").innerHTML = ""; return; }
    var top = ps.slice(0, 4), other = ps.slice(4).reduce(function (n, p) { return n + v[p]; }, 0), at = 0, stops = [];
    top.forEach(function (p) { var d = 360 * v[p] / total; stops.push(color(p) + " " + at + "deg " + (at + d) + "deg"); at += d; });
    stops.push("rgba(255,255,255,.18) " + at + "deg 360deg");
    $("#donut").innerHTML = '<div class="dn-title">Overall · ' + esc(where) + "</div>" +
      '<div class="dn-ring" style="background:conic-gradient(' + stops.join(",") + ')"><div class="dn-hole"><b class="num">' + fmt(total) +
      "</b><span>votes · " + fmt(t.with_irev) + " units</span></div></div>" +
      '<div class="dn-legend">' + top.map(function (p) {
        return '<div><span><i style="background:' + color(p) + '"></i>' + esc(p) + '</span><b class="num">' + (100 * v[p] / total).toFixed(1) + "%</b></div>";
      }).join("") + (other ? '<div><span><i style="background:rgba(255,255,255,.3)"></i>Others</span><b class="num">' + (100 * other / total).toFixed(1) + "%</b></div>" : "") + "</div>";
  }

  // Head-to-head: the top two parties, as one split bar.
  function renderRace(t) {
    var v = t.irev_totals || {}, total = t.irev_valid || 0;
    var top = Object.keys(v).filter(function (p) { return v[p] > 0; }).sort(function (a, b) { return v[b] - v[a]; });
    if (top.length < 2 || !total) { $("#race").innerHTML = ""; return; }
    var a = top[0], b = top[1], pa = 100 * v[a] / total, pb = 100 * v[b] / total, rest = Math.max(0, 100 - pa - pb);
    $("#race").innerHTML =
      '<div class="race-head"><div class="side"><span class="pc num" style="color:' + color(a) + '">' + pa.toFixed(1) + '%</span><span class="who">' + esc(a) + " · " + fmt(v[a]) + "</span></div>" +
      '<div class="vs">' + (v[a] - v[b] ? fmt(v[a] - v[b]) + " votes ahead" : "dead heat") + "</div>" +
      '<div class="side r"><span class="who">' + fmt(v[b]) + " · " + esc(b) + '</span><span class="pc num" style="color:' + color(b) + '">' + pb.toFixed(1) + "%</span></div></div>" +
      '<div class="race-bar"><i style="width:' + pa + "%;background:" + color(a) + '"></i><i class="rest" style="width:' + rest + '%"></i><i style="width:' + pb + "%;background:" + color(b) + '"></i></div>';
  }

  // ── ① IReV: votes by party ──────────────────────────────────────────────
  function renderPartyBars(t) {
    var v = t.irev_totals || {};
    var parties = Object.keys(v).filter(function (p) { return v[p] > 0; }).sort(function (a, b) { return v[b] - v[a]; });
    var total = parties.reduce(function (n, p) { return n + v[p]; }, 0);
    $("#partySub").textContent = total ? fmt(total) + " votes · " + fmt(t.with_irev) + " units" : "";
    if (!parties.length) { $("#partyBars").innerHTML = '<div class="empty">No IReV results here yet.</div>'; return; }
    var max = v[parties[0]];
    var shown = parties.slice(0, 8), rest = parties.slice(8);
    $("#partyBars").innerHTML = shown.map(function (p) {
      var share = total ? (100 * v[p] / total) : 0;
      return '<div class="pbar' + (S.party && S.party !== p ? " dim" : "") + '" data-party="' + esc(p) + '" title="' + esc((PARTY[p] || {}).name || p) + ': filter by this party">' +
        '<div class="pname">' + sw(p) + esc(p) + '</div><div class="track"><i style="width:' + (100 * v[p] / max) + "%;background:" + color(p) + '"></i>' +
        (share >= 6 ? "<span>" + share.toFixed(1) + "%</span>" : "") + '</div><div class="n"><b>' + fmt(v[p]) + '</b> <span class="muted">' + share.toFixed(1) + "%</span></div></div>";
    }).join("") + (rest.length ? '<div class="rest-note">+ ' + rest.length + " more parties with " + fmt(rest.reduce(function (n, p) { return n + v[p]; }, 0)) + " votes between them</div>" : "");
  }
  $("#partyBars").addEventListener("click", function (e) {
    var r = e.target.closest("[data-party]"); if (!r) return;
    S.party = S.party === r.getAttribute("data-party") ? "" : r.getAttribute("data-party"); changed();
  });


  // ── Scoreboard ───────────────────────────────────────────────────────────
  function renderScoreboard(t) {
    var irev = t.compared_irev || {}, cit = t.compared_citizen || {};
    var useAll = !t.compared;
    if (useAll) { irev = t.irev_totals || {}; cit = t.citizen_totals || {}; }
    $("#scoreSub").textContent = useAll ? ""
      : fmt(t.compared) + " units, like for like";
    var parties = META.parties.map(function (p) { return p.key; }).filter(function (p) { return irev[p] || cit[p]; });
    parties.sort(function (a, b) { return (Math.max(irev[b] || 0, cit[b] || 0)) - (Math.max(irev[a] || 0, cit[a] || 0)); });
    var max = Math.max.apply(null, parties.map(function (p) { return Math.max(irev[p] || 0, cit[p] || 0); }).concat([1]));
    if (useAll) { $("#scoreboard").innerHTML = '<div class="empty">📸 No photos here yet.<br><br><button class="btn primary sm" data-open-upload-inline>Be the first</button></div>'; return; }
    if (!parties.length) { $("#scoreboard").innerHTML = '<div class="empty">No results in this area yet.</div>'; return; }
    $("#scoreboard").innerHTML = parties.slice(0, 10).map(function (p) {
      var a = irev[p] || 0, b = cit[p] || 0, d = b - a;
      return '<div class="score-row' + (S.party && S.party !== p ? " dim" : "") + '" data-party="' + p + '" title="Filter by ' + p + '">' +
        '<div class="pname">' + sw(p) + esc(p) + "</div>" +
        '<div class="bars"><div class="bar irev"><i style="width:' + (100 * a / max) + '%"></i></div><div class="bar cit"><i style="width:' + (100 * b / max) + '%"></i></div></div>' +
        '<div class="score-nums"><b>' + fmt(b) + '</b><span class="muted">IReV ' + fmt(a) + "</span>" +
        (useAll ? "" : '<br><span class="delta ' + (d > 0 ? "up" : d < 0 ? "down" : "zero") + '">' + (d > 0 ? "+" : "") + fmt(d) + "</span>") + "</div></div>";
    }).join("");
  }
  $("#scoreboard").addEventListener("click", function (e) {
    if (e.target.closest("[data-open-upload-inline]")) { openUpload(null, ""); return; }
    var r = e.target.closest("[data-party]"); if (!r) return;
    S.party = S.party === r.getAttribute("data-party") ? "" : r.getAttribute("data-party"); changed();
  });

  // ── Integrity ────────────────────────────────────────────────────────────
  function renderIntegrity(t) {
    var bs = t.by_status, total = t.units || 1;
    var order = ["match", "mismatch", "contested", "citizen_only", "irev_only", "no_data"];
    var labels = {}; META.statuses.forEach(function (s) { labels[s.key] = s.label; });
    var li = t.leader_irev, lc = t.leader_citizen;
    $("#integritySub").textContent = t.compared ? (t.match_rate + "% match") : "";
    $("#integrity").innerHTML =
      '<div class="big-gap"><span class="v num">' + fmt(t.votes_in_question) + '</span><span class="muted">votes don\'t match</span></div>' +
      '<div class="stack">' + order.map(function (k) { return '<i title="' + labels[k] + '" style="width:' + (100 * (bs[k] || 0) / total) + "%;background:" + STATUS_COLORS[k] + '"></i>'; }).join("") + "</div>" +
      '<div class="stack-legend">' + order.map(function (k) {
        return '<div data-status="' + k + '"><span><i style="background:' + STATUS_COLORS[k] + '"></i>' + labels[k] + '</span><b class="num">' + fmt(bs[k] || 0) + "</b></div>";
      }).join("") + "</div>" +
      '<div class="leaders"><div class="leader"><div class="k">IReV leader</div><div class="v">' + (li ? sw(li) + esc(li) : "—") + '</div></div>' +
      '<div class="leader"><div class="k">Ground leader</div><div class="v">' + (lc ? sw(lc) + esc(lc) : "—") +
      (li && lc && li !== lc ? ' <span class="flip" title="The leader is different">⚠</span>' : "") + "</div></div></div>";
  }
  $("#integrity").addEventListener("click", function (e) {
    var r = e.target.closest("[data-status]"); if (!r) return;
    S.status = r.getAttribute("data-status"); S.skip = 0; writeUrl(); syncFilterUi(); loadUnits(); document.getElementById("units").scrollIntoView({ behavior: "smooth" });
  });

  // ── Area table ───────────────────────────────────────────────────────────
  function renderAreas(sum) {
    var level = sum.level, rows = sum.children;
    var title = { lga: "Who won where", ward: lgaName(S.lga), unit: wardName || "Ward " + S.ward };
    $("#areaTitle").textContent = title[level];
    $("#areaSub").textContent = rows.length + (level === "lga" ? " LGAs" : level === "ward" ? " wards" : " polling units") + " · tap to open";
    $("#upBtn").hidden = !S.lga;
    if (!rows.length) { $("#areaTable").innerHTML = '<div class="empty">Nothing here.</div>'; return; }
    // Each area: its leader, the top two parties as one split bar, and the margin.
    $("#areaTable").innerHTML = rows.map(function (r) {
      var it = r.irev_totals || {}, total = r.irev_valid || 0;
      var ps = Object.keys(it).filter(function (p) { return it[p] > 0; }).sort(function (a, b) { return it[b] - it[a]; });
      if (S.party && ps.indexOf(S.party) > 1) ps = [ps[0], S.party];
      var a = ps[0], b = ps[1], lead = r.leader_irev || a;
      var bar = total ? ps.slice(0, 2).map(function (p) { return '<i style="width:' + (100 * it[p] / total) + "%;background:" + color(p) + '"></i>'; }).join("") : "";
      var margin = a && b ? it[a] - it[b] : a ? it[a] : 0;
      var bad = level === "unit" ? (r.status === "mismatch" || r.status === "contested") : (r.mismatch || 0) + (r.contested || 0);
      return '<button class="area-card" data-code="' + esc(r.code) + '" style="--lead:' + (lead ? color(lead) : "var(--line-strong)") + '">' +
        '<div class="ac-top"><span class="ac-name">' + esc(r.name) + "</span>" + (bad ? '<span class="ac-flag" title="Ground photos don\'t match">⚑' + (bad === true ? "" : " " + bad) + "</span>" : "") + "</div>" +
        '<div class="ac-lead">' + (lead ? '<b style="color:' + color(lead) + '">' + esc(lead) + "</b>" + (b ? '<span class="muted"> +' + fmt(margin) + "</span>" : "") : '<span class="muted">No result yet</span>') + "</div>" +
        '<div class="ac-bar">' + bar + "</div>" +
        '<div class="ac-foot"><span class="num">' + fmt(total) + ' votes</span><span class="muted">' + (level === "unit" ? esc(r.code) : fmt(r.with_irev) + " units") + "</span></div></button>";
    }).join("");
  }
  $("#areaTable").addEventListener("click", function (e) {
    var tr = e.target.closest("[data-code]"); if (!tr) return;
    var code = tr.getAttribute("data-code");
    if (!S.lga) { S.lga = code; changed(true); }
    else if (!S.ward) { S.ward = code; changed(true); }
    else openUnit(code);
  });
  $("#upBtn").addEventListener("click", function () { if (S.ward) S.ward = ""; else S.lga = ""; changed(true); });

  // ── Unit cards ───────────────────────────────────────────────────────────
  function cardHtml(u) {
    var parties = Object.keys(Object.assign({}, u.irev_votes, u.citizen_votes));
    parties.sort(function (a, b) { return Math.max(u.irev_votes[b] || 0, u.citizen_votes[b] || 0) - Math.max(u.irev_votes[a] || 0, u.citizen_votes[a] || 0); });
    if (S.party && parties.indexOf(S.party) > 0) { parties.splice(parties.indexOf(S.party), 1); parties.unshift(S.party); }
    var rows = parties.slice(0, 4).map(function (p) {
      var a = u.irev_votes[p], b = u.citizen_votes[p];
      var d = (a != null && b != null) ? b - a : null;
      return '<div class="mini-row"><span class="p">' + sw(p) + esc(p) + "</span><span>" + fmt(a) + "</span><span>" + fmt(b) + '</span><span class="delta ' +
        (d > 0 ? "up" : d < 0 ? "down" : "zero") + '">' + (d == null ? "" : (d > 0 ? "+" : "") + d) + "</span></div>";
    }).join("");
    return '<article class="card" data-code="' + esc(u.pu_code) + '">' +
      '<div class="gap-tag">' + badge(u.status, u.status_label) + "</div>" +
      '<div class="code">' + esc(u.pu_code) + "</div><h3>" + esc(u.name) + '</h3><div class="place">' + esc(u.ward) + " · " + esc(u.lga) + "</div>" +
      '<div class="card-duo">' +
        '<div class="th irev">' + (u.irev_thumb ? '<img loading="lazy" src="' + esc(API + u.irev_thumb) + '" alt="IReV sheet">' : '<div class="none">Not on IReV</div>') + "<span>IReV</span></div>" +
        '<div class="th cit">' + (u.photo_thumb ? '<img loading="lazy" src="' + esc(API + u.photo_thumb) + '" alt="Voter photo">' : '<div class="none">📸 No photo</div>') + "<span>Voter</span></div>" +
      "</div>" +
      (rows ? '<div class="mini"><div class="mini-row head"><span>Party</span><span>IReV</span><span>Photo</span><span>Diff</span></div>' + rows + "</div>" : "") +
      '<div class="foot"><span>📸 ' + u.uploads + "</span><span>💬 " + u.comment_count + "</span>" +
      (u.flagged ? '<span style="color:var(--bad)">🚩 ' + u.flagged + " flagged</span>" : "") +
      (u.gap ? '<span style="margin-left:auto;color:var(--bad);font-weight:700">' + fmt(u.gap) + " votes apart</span>" : "") + "</div></article>";
  }
  function loadUnits(append) {
    var extra = { sort: S.sort, q: S.q, limit: PAGE, skip: S.skip };
    var status = S.status;
    var params = qs(Object.assign(extra, { status: status }));
    var titles = { problems: "Mismatches", "": "All units", match: "Matches", mismatch: "Mismatches", contested: "Disputed",
      citizen_only: "Not on IReV yet", irev_only: "No photo yet", no_data: "No results yet" };
    $("#unitsTitle").textContent = titles[status] || "Polling units";
    return get("/api/public/units" + params).then(function (d) {
      $("#unitsSub").textContent = fmt(d.total) + " polling unit" + (d.total === 1 ? "" : "s");
      var html = d.rows.map(cardHtml).join("");
      if (append) $("#cards").insertAdjacentHTML("beforeend", html);
      else $("#cards").innerHTML = html || (status === "problems"
        ? '<div class="empty">No mismatches here. ✅</div>'
        : '<div class="empty">Nothing here yet.</div>');
      $("#moreBtn").hidden = S.skip + PAGE >= d.total;
    });
  }
  $("#cards").addEventListener("click", function (e) { var c = e.target.closest("[data-code]"); if (c) openUnit(c.getAttribute("data-code")); });
  $("#moreBtn").addEventListener("click", function () { S.skip += PAGE; loadUnits(true); });
  $("#sort").addEventListener("change", function () { S.sort = this.value; S.skip = 0; loadUnits(); });
  var qTimer;
  $("#q").addEventListener("input", function () { var v = this.value; clearTimeout(qTimer); qTimer = setTimeout(function () { S.q = v; S.skip = 0; loadUnits(); }, 250); });

  // ── Map ──────────────────────────────────────────────────────────────────
  function setupMap() {
    if (!window.L) { $("#map").innerHTML = '<div class="empty">Map unavailable offline.</div>'; return; }
    map = L.map("map", { scrollWheelZoom: false }).setView([META.map_center.lat, META.map_center.lon], 9);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "© OpenStreetMap contributors", maxZoom: 18 }).addTo(map);
    layer = L.layerGroup().addTo(map);
    map.on("popupopen", function () { POPUP_OPEN = true; }).on("popupclose", function () { POPUP_OPEN = false; });
    $("#mapLegend").innerHTML = ["match", "mismatch", "contested", "citizen_only", "irev_only"].map(function (k) {
      var l = META.statuses.find(function (s) { return s.key === k; });
      return '<span><i style="background:' + STATUS_HEX[k] + '"></i>' + esc(l.label) + "</span>";
    }).join("");
  }
  var MAPPOINTS = [], POPUP_OPEN = false;
  function renderMap(points) {
    MAPPOINTS = points;
    if (!map) return;
    layer.clearLayers();
    var bounds = [];
    points.forEach(function (p) {
      var bad = p.status === "mismatch" || p.status === "contested";
      var m = L.circleMarker([p.lat, p.lon], { radius: bad ? 8 : 5.5, weight: bad ? 2 : 1, color: "#fff",
        fillColor: STATUS_HEX[p.status], fillOpacity: .92 });
      m.bindTooltip("<b>" + esc(p.name) + "</b><br>" + esc(p.pu_code) + " · " + esc(p.ward) + (p.gap ? "<br><b style='color:#d0302a'>" + p.gap + " votes apart</b>" : ""));
      m.bindPopup(function () { return popupHtml(p); }, { maxWidth: 280, minWidth: 240, className: "unit-pop" });
      m.addTo(layer);
      bounds.push([p.lat, p.lon]);
    });
    if (bounds.length) map.fitBounds(bounds, { padding: [24, 24], maxZoom: 13 });
  }

  // ── Map popup: react and comment without leaving the map ─────────────────
  var MINE = {};
  try { MINE = JSON.parse(localStorage.getItem("ee-reactions") || "{}"); } catch (e) {}
  function popupHtml(p) {
    var mine = MINE[p.pu_code] || "";
    return '<div class="pop" data-pu="' + esc(p.pu_code) + '">' +
      '<div class="pop-code">' + esc(p.pu_code) + "</div><b class=\"pop-name\">" + esc(p.name) + '</b><div class="pop-where">' + esc(p.ward) + " · " + esc(p.lga) + "</div>" +
      '<div class="pop-st">' + badge(p.status, p.status_label) + (p.gap ? ' <span class="pop-gap">' + fmt(p.gap) + " votes apart</span>" : "") + "</div>" +
      '<div class="pop-acts">' +
        '<button class="pa up' + (mine === "up" ? " on" : "") + '" data-react="up" title="I agree with this result">👍 <span>' + (p.likes || 0) + "</span></button>" +
        '<button class="pa down' + (mine === "down" ? " on" : "") + '" data-react="down" title="I disagree with this result">👎 <span>' + (p.dislikes || 0) + "</span></button>" +
        '<button class="pa" data-say title="Comment">💬 <span>' + (p.comment_count || 0) + "</span></button>" +
        '<button class="pa open" data-open>Open →</button></div>' +
      '<form class="pop-form" hidden><textarea rows="3" maxlength="800" required></textarea><button class="btn primary sm">Post</button><div class="pop-msg"></div></form></div>';
  }
  function popPoint(code) { return (MAPPOINTS || []).find(function (x) { return x.pu_code === code; }); }
  $("#map").addEventListener("click", function (e) {
    var box = e.target.closest(".pop"); if (!box) return;
    var code = box.getAttribute("data-pu"), p = popPoint(code), form = box.querySelector(".pop-form"), ta = form.querySelector("textarea");
    if (e.target.closest("[data-open]")) { map.closePopup(); openUnit(code); return; }
    var say = e.target.closest("[data-say]"), r = e.target.closest("[data-react]");
    if (say) { form.hidden = false; form.dataset.mode = "comment"; ta.placeholder = "What did you see at this polling unit?"; ta.focus(); return; }
    if (!r) return;
    var kind = r.getAttribute("data-react");
    if (MINE[code] === kind) kind = "";                       // tap again to take it back
    if (kind === "down") { form.hidden = false; form.dataset.mode = "down"; ta.placeholder = "Why do you disagree? Others will see this."; ta.focus(); return; }
    sendReaction(code, kind, "", box);
  });
  $("#map").addEventListener("submit", function (e) {
    var form = e.target.closest(".pop-form"); if (!form) return;
    e.preventDefault();
    var box = form.closest(".pop"), code = box.getAttribute("data-pu"), text = form.querySelector("textarea").value.trim();
    if (text.length < 3) return;
    if (form.dataset.mode === "down") { sendReaction(code, "down", text, box); return; }
    donePop(box, "Posting…");
    fetch(API + "/api/public/unit/" + code + "/comments", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ body: text }) })
      .then(function (r) { if (!r.ok) throw new Error(r.status === 429 ? "Too many comments, try later" : "Could not post"); return r.json(); })
      .then(function () { var p = popPoint(code); if (p) p.comment_count = (p.comment_count || 0) + 1; box.querySelector("[data-say] span").textContent = p ? p.comment_count : ""; donePop(box, "Posted. Thanks!"); refreshFeed(); })
      .catch(function (err) { box.querySelector(".pop-msg").textContent = err.message; });
  });
  function paintReaction(box, kind, likes, dislikes) {
    box.querySelector(".pa.up").classList.toggle("on", kind === "up"); box.querySelector(".pa.up span").textContent = likes;
    box.querySelector(".pa.down").classList.toggle("on", kind === "down"); box.querySelector(".pa.down span").textContent = dislikes;
  }
  function sendReaction(code, kind, reason, box) {
    // Show it at once; the server's numbers replace these when they arrive.
    var p0 = popPoint(code) || {}, was = MINE[code] || "";
    var likes = (p0.likes || 0) + (kind === "up") - (was === "up"), dislikes = (p0.dislikes || 0) + (kind === "down") - (was === "down");
    paintReaction(box, kind, Math.max(0, likes), Math.max(0, dislikes));
    if (reason) donePop(box, "Saving…");
    fetch(API + "/api/public/unit/" + code + "/react", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind: kind, reason: reason }) })
      .then(function (r) { if (!r.ok) throw new Error(r.status === 429 ? "Too many taps, try later" : "Could not save"); return r.json(); })
      .then(function (d) {
        if (kind) MINE[code] = kind; else delete MINE[code];
        try { localStorage.setItem("ee-reactions", JSON.stringify(MINE)); } catch (e) {}
        var p = popPoint(code);
        if (p) { p.likes = d.likes; p.dislikes = d.dislikes; if (d.comment) p.comment_count = (p.comment_count || 0) + 1; }
        paintReaction(box, kind, d.likes, d.dislikes);
        if (d.comment) { box.querySelector("[data-say] span").textContent = p ? p.comment_count : ""; donePop(box, "Saved. Your reason is public."); refreshFeed(); }
      })
      .catch(function (err) { paintReaction(box, was, p0.likes || 0, p0.dislikes || 0); box.querySelector(".pop-msg").textContent = err.message; });
  }
  function donePop(box, msg) {
    var form = box.querySelector(".pop-form"); form.querySelector("textarea").value = ""; form.hidden = true;
    var n = document.createElement("div"); n.className = "pop-done"; n.textContent = msg; box.appendChild(n);
    setTimeout(function () { n.remove(); }, 2500);
  }

  // ── Feed ─────────────────────────────────────────────────────────────────
  function renderFeed(rows) {
    var ic = { upload: ["📸", "var(--ok-bg)"], dispute: ["⚖️", "var(--warn-bg)"], comment: ["💬", "var(--info-bg)"] };
    $("#feed").innerHTML = rows.map(function (a) {
      var t1 = a.kind === "comment" ? esc(a.author) + ": “" + esc(a.body) + "”" :
        a.kind === "dispute" ? "Disputed copy uploaded " + verdictBadge(a.verdict) : "Result sheet uploaded " + verdictBadge(a.verdict);
      return '<div class="feed-item" data-code="' + esc(a.pu_code) + '"><div class="feed-ic" style="background:' + ic[a.kind][1] + '">' + ic[a.kind][0] + "</div>" +
        '<div><div class="t1">' + t1 + '</div><div class="t2">' + esc(a.place) + " · " + ago(a.at) + "</div></div></div>";
    }).join("") || '<div class="empty">Waiting for the first upload…</div>';
  }
  $("#feed").addEventListener("click", function (e) { var c = e.target.closest("[data-code]"); if (c) openUnit(c.getAttribute("data-code")); });

  // ── Refresh ──────────────────────────────────────────────────────────────
  function refresh() {
    get("/api/public/summary" + qs()).then(function (sum) {
      renderTiles(sum.totals); renderPartyBars(sum.totals); renderScoreboard(sum.totals); renderIntegrity(sum.totals); renderAreas(sum);
      countUp(document);
    }).catch(function (e) { toast("Couldn't load results: " + e.message); });
    loadUnits();
    get("/api/public/map" + qs()).then(function (d) { renderMap(d.points); });
  }
  function refreshFeed() { get("/api/public/activity").then(function (d) { renderFeed(d.rows); }).catch(function () {}); }

  // ── Drawer: one polling unit ─────────────────────────────────────────────
  var current = null, shownRef = null;

  function openUnit(code, noPush, wantRef) {
    $("#drawer").classList.add("on"); $("#scrim").classList.add("on"); $("#drawer").setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";
    $("#dBody").innerHTML = '<div class="skeleton" style="height:120px"></div><div class="skeleton" style="height:420px"></div>';
    if (!noPush) history.pushState({ pu: code }, "", "/pu/" + code + qs());
    get("/api/public/unit/" + encodeURIComponent(code)).then(function (d) {
      current = d;
      shownRef = d.consensus ? d.consensus.ref : (d.submissions.length ? d.submissions[d.submissions.length - 1].ref : null);
      // A link from WhatsApp opens straight on the voter's own photo.
      if (wantRef && d.submissions.some(function (x) { return x.ref === wantRef; })) shownRef = wantRef;
      renderUnit();
    }).catch(function (e) { $("#dBody").innerHTML = '<div class="empty">' + esc(e.message) + "</div>"; });
  }
  function closeUnit(noPush) {
    $("#drawer").classList.remove("on"); $("#scrim").classList.remove("on"); $("#drawer").setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
    if (!noPush) history.pushState(null, "", "/" + qs());
  }
  $("#dClose").addEventListener("click", function () { closeUnit(); });
  $("#scrim").addEventListener("click", function () { closeUnit(); });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    if ($("#lightbox").classList.contains("on")) $("#lightbox").classList.remove("on");
    else if ($("#uploadModal").classList.contains("on")) closeUpload();
    else if ($("#drawer").classList.contains("on")) closeUnit();
  });
  window.addEventListener("popstate", function () {
    var m = location.pathname.match(/^\/pu\/([\d-]+)/);
    if (m) openUnit(m[1], true); else closeUnit(true);
  });
  $("#dShare").addEventListener("click", function () {
    var url = location.origin + "/pu/" + current.unit.pu_code;
    if (navigator.share) navigator.share({ title: "Eagle Eye: " + current.unit.name, url: url }).catch(function () {});
    else navigator.clipboard.writeText(url).then(function () { toast("Link copied"); });
  });
  $("#dUpload").addEventListener("click", function () { openUpload(current.unit, shownRef); });

  function gauge(score, verdict, size) {
    size = size || 160;
    var c = verdict === "trusted" ? "var(--ok)" : verdict === "suspicious" ? "var(--bad)" : "var(--warn)";
    var w = Math.round(size * 0.09), half = size / 2, r = half - w / 2 - 1, len = 2 * Math.PI * r;
    return '<div class="gauge" style="width:' + size + "px;height:" + size + 'px"><svg width="' + size + '" height="' + size + '">' +
      '<circle cx="' + half + '" cy="' + half + '" r="' + r + '" fill="none" stroke="var(--line)" stroke-width="' + w + '"/>' +
      '<circle cx="' + half + '" cy="' + half + '" r="' + r + '" fill="none" stroke="' + c + '" stroke-width="' + w + '" stroke-linecap="round" class="arc" style="--len:' + len + '" stroke-dasharray="' + (len * score / 100) + " " + len + '"/></svg>' +
      '<div class="lbl"><div><b class="num" style="color:' + c + ";font-size:" + Math.round(size * 0.24) + 'px">' + score + "</b><span>trust</span></div></div></div>";
  }
  function votesLine(v) {
    return Object.keys(v || {}).sort(function (a, b) { return v[b] - v[a]; }).slice(0, 5).map(function (p) { return p + " " + v[p]; }).join(" · ");
  }

  function partyTable(rows, cols) {
    return '<div class="table-wrap"><table class="cmp"><thead><tr><th>Party</th>' + cols.map(function (c) { return "<th>" + c + "</th>"; }).join("") +
      "</tr></thead><tbody>" + rows + "</tbody></table></div>";
  }

  function renderUnit() {
    var d = current, u = d.unit, st = d.state;
    $("#dCode").textContent = u.pu_code;
    $("#dName").textContent = u.name || ("Polling unit " + u.pu_num);
    $("#dWhere").textContent = [u.ward, (u.lga || "") + " LGA", META.election.state ? META.election.state + " State" : ""].filter(Boolean).join(" · ");
    var html = "";

    var ir = d.irev, iv = (ir || {}).votes || {}, rd = (ir || {}).reading || {};
    var shown = d.submissions.find(function (x) { return x.ref === shownRef; });
    var cv = (shown || {}).votes || {}, tr = (shown && shown.trust) || { score: 0, reasons: [] };

    // ── Verdict ──
    if (shown) {
      var vb = { match: ["🟢", "Match", "The voter's photo and IReV have the same numbers."],
        mismatch: ["🔴", "Mismatch", fmt(st.gap) + " votes differ between IReV and the voter's photo."],
        contested: ["⚖️", "Disputed", "Voters sent different photos for this unit. All stay public."],
        citizen_only: ["⏳", "Not on IReV yet", "Voters sent this sheet; it is not on IReV yet."],
        irev_only: ["📭", "Waiting for review", "Photos sent so far are waiting for a reviewer."],
        no_data: ["📭", "No results yet", ""] }[st.status];
      var cls = st.status === "match" ? "match" : st.status === "mismatch" ? "mismatch" : st.status === "contested" ? "contested" : "other";
      html += '<div class="verdict-bar ' + cls + '"><span class="ic">' + vb[0] + "</span><div>" + vb[1] + "<p>" + vb[2] + "</p></div></div>";
    }

    // ── The two copies, side by side ──
    var irevFull = ir ? (ir.image_path ? API + ir.image_path : ir.file_id ? media(ir.file_id) : ir.image_url) : "";
    var irevPrev = ir && ir.image_path ? irevFull + "?w=960" : ir && ir.file_id ? irevFull + "?w=960" : irevFull;
    html += '<div class="duo">' +
      '<figure class="copy irev"><figcaption><span class="tag irev">IReV</span>INEC\'s copy' +
        (ir && ir.image_url ? '<a href="' + esc(ir.image_url) + '" target="_blank" rel="noopener">IReV ↗</a>' : "") + "</figcaption>" +
        (irevFull ? '<img src="' + esc(irevPrev) + '" data-full="' + esc(irevFull) + '" alt="INEC result sheet on IReV" data-zoom>' : '<div class="none">Not on IReV yet</div>') +
        '<div class="cap">Exactly as published · tap to zoom</div></figure>' +
      '<figure class="copy cit"><figcaption><span class="tag cit">VOTER</span>Photo from the unit' +
        (shown ? " " + verdictBadge(tr.verdict) + (shown.source === "demo" ? ' <span class="src-tag demo">Demo</span>' : "") : "") + "</figcaption>" +
        (shown && shown.file_id ? '<img src="' + esc(media(shown.file_id)) + '?w=960" data-full="' + esc(media(shown.file_id)) + '" alt="Voter photo of the result sheet" data-zoom>'
          : '<div class="none add"><div>📸</div><b>No photo yet</b><span>Were you there?</span><button class="btn primary sm" data-upload>Add a photo</button></div>') +
        (shown ? '<div class="cap">' + (shown.source === "whatsapp" ? "via WhatsApp" : shown.source === "web" ? "via website" : "demo") + " · " + ago(shown.created_at) +
          (d.consensus && d.consensus.supporters > 1 && shown.ref === d.consensus.ref ? " · backed by " + d.consensus.supporters + " photos" : "") + "</div>" : "") +
      "</figure></div>";

    // ── Scorecard: party by party ──
    var parties = Object.keys(Object.assign({}, iv, cv)).sort(function (a, b) { return Math.max(iv[b] || 0, cv[b] || 0) - Math.max(iv[a] || 0, cv[a] || 0); });
    var hasPhoto = !!shown, ti = 0, tc = 0;
    var rows = parties.filter(function (p) { return (iv[p] || 0) || (cv[p] || 0); }).map(function (p) {
      var a = iv[p], b = cv[p], diff = hasPhoto && ir ? (b || 0) - (a || 0) : null;
      ti += a || 0; tc += b || 0;
      return '<tr class="' + (diff ? "bad" : "") + (S.party === p ? " sel" : "") + '"><td><span class="pname">' + sw(p) + esc(p) + "</span></td><td>" + (ir ? fmt(a || 0) : "—") + "</td>" +
        (hasPhoto ? "<td>" + fmt(b || 0) + '</td><td><span class="delta ' + (diff > 0 ? "up" : diff < 0 ? "down" : "zero") + '">' + (diff == null ? "—" : diff ? (diff > 0 ? "+" : "") + fmt(diff) : "✓") + "</span></td>" : "") + "</tr>";
    }).join("");
    var zeros = parties.length - parties.filter(function (p) { return (iv[p] || 0) || (cv[p] || 0); }).length;
    rows += (zeros ? '<tr class="zeros"><td colspan="' + (hasPhoto ? 4 : 2) + '">+ ' + zeros + " parties with 0</td></tr>" : "") +
      '<tr class="tot"><td>Total</td><td>' + (ir ? fmt(ti) : "—") + "</td>" + (hasPhoto ? "<td>" + fmt(tc) + "</td><td>" + (ir ? (tc - ti ? (tc - ti > 0 ? "+" : "") + fmt(tc - ti) : "✓") : "—") + "</td>" : "") + "</tr>";
    html += '<div class="score-duo"><div class="sc-table">' + partyTable(rows, hasPhoto ? ["IReV", "Photo", "Diff"] : ["IReV"]) +
      "</div>" +
      '<div class="sc-side">' + (hasPhoto ? gauge(tr.score, tr.verdict, 120) +
        '<ul class="reasons">' + ((tr.reasons || []).length ? tr.reasons.slice(0, 3).map(function (r) { return '<li class="bad">' + esc(r) + "</li>"; }).join("")
          : '<li class="ok">No signs of editing or AI generation.</li>') + (shown.counts ? "" : '<li class="bad">Not counted until a reviewer confirms it.</li>') + "</ul>" : "") +
        (ir ? '<div class="kv"><span>Registered</span><b>' + fmt(rd.registered_voters) + "</b><span>Accredited</span><b>" + fmt(rd.accredited_voters) + "</b></div>" : "") +
      "</div></div>";

    // ── Every photo sent for this unit ──
    if (d.submissions.length) {
      html += '<div class="uploads-head"><b>All photos (' + d.submissions.length + ')</b><span class="muted">tap one to compare it</span></div><div class="uploads">' +
        d.submissions.slice().reverse().map(function (x) {
          var tag = x.disputes ? '<span class="badge st-contested">Disputes ' + esc(x.disputes) + "</span>" : "";
          var top = d.consensus && d.consensus.ref === x.ref ? '<span class="badge st-match">Counted</span>' : "";
          var site = x.location && x.location.on_site ? '<span class="badge st-match">📍 On site</span>' : "";
          return '<div class="upload' + (x.ref === shownRef ? " active" : "") + '" data-ref="' + esc(x.ref) + '">' +
            (x.file_id ? '<img src="' + esc(media(x.file_id)) + '?w=240" alt="">' : '<div class="skeleton" style="width:74px;height:94px"></div>') +
            '<div><div class="t1">' + esc(x.ref) + " " + verdictBadge((x.trust || {}).verdict) + top + site + tag + (x.source === "demo" ? ' <span class="src-tag demo">Demo</span>' : "") +
            '</div><div class="t2">' + (x.source === "whatsapp" ? "WhatsApp" : x.source === "web" ? "website" : "demo") + " · " + ago(x.created_at) +
            " · trust " + ((x.trust || {}).score || 0) + '</div><div class="votes-line">' + esc(votesLine(x.votes)) + "</div></div>" +
            '<button class="btn sm" data-dispute="' + esc(x.ref) + '">Dispute</button></div>';
        }).join("") + "</div>" +
        '<div class="dispute-cta"><span class="ic">⚖️</span><div><b>Have a clearer photo?</b><p>Upload it. Same checks, and every copy stays public.</p></div>' +
        '<button class="btn primary" data-upload style="margin-left:auto">Upload a better copy</button></div>';
    }

    html += '<section class="panel"><div class="panel-head"><div><h2>Discussion (' + d.comments.length + ')</h2><p class="sub">Were you there? Say what you saw.</p></div></div><div class="comments">' +
      (d.comments.map(function (c) {
        return '<div class="comment"><div class="who"><b>' + esc(c.author_label) + "</b><span>" + ago(c.created_at) + "</span></div><p>" + esc(c.body) + "</p></div>";
      }).join("") || '<div class="muted">No comments yet. Be the first.</div>') +
      '<form class="comment-form" id="cForm"><textarea id="cBody" rows="3" maxlength="800" placeholder="What did you see at this polling unit?" required></textarea>' +
      '<div class="row"><input id="cName" class="search" maxlength="30" placeholder="Your first name (optional)" style="min-width:0;flex:1"><button class="btn primary">Post comment</button></div></form></div></section>';

    $("#dBody").innerHTML = html;
  }

  $("#dBody").addEventListener("click", function (e) {
    var z = e.target.closest("[data-zoom]");
    if (z) { e.stopPropagation(); $("#lightbox img").src = z.getAttribute("data-full") || z.src; $("#lightbox").classList.add("on"); return; }
    var dsp = e.target.closest("[data-dispute]");
    if (dsp) { openUpload(current.unit, dsp.getAttribute("data-dispute")); return; }
    if (e.target.closest("[data-upload]")) { openUpload(current.unit, shownRef); return; }
    var up = e.target.closest(".upload[data-ref]");
    if (up) { shownRef = up.getAttribute("data-ref"); renderUnit(); $("#drawer").scrollTo({ top: 0, behavior: "smooth" }); }
  });
  $("#dBody").addEventListener("submit", function (e) {
    if (e.target.id !== "cForm") return;
    e.preventDefault();
    var btn = e.target.querySelector("button"); btn.disabled = true;
    fetch(API + "/api/public/unit/" + current.unit.pu_code + "/comments", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ body: $("#cBody").value, name: $("#cName").value })
    }).then(function (r) { return r.json().then(function (b) { if (!r.ok) throw new Error(b.detail || "Couldn't post"); return b; }); })
      .then(function (c) { current.comments.push(c); renderUnit(); toast("Comment posted"); refreshFeed(); })
      .catch(function (err) { btn.disabled = false; toast(err.message); });
  });
  $("#lightbox").addEventListener("click", function () { this.classList.remove("on"); });

  // ── Upload modal ─────────────────────────────────────────────────────────
  var upFile = null;
  function openUpload(unit, disputes) {
    upFile = null;
    $("#upFile").value = ""; $("#upNote").value = ""; $("#upResult").innerHTML = "";
    $("#dropInner").innerHTML = '<div class="big">📄</div><b>Tap to take or choose a photo</b><div class="hint">The whole EC8A sheet, straight on, in good light.</div>';
    $("#upSend").disabled = true;
    $("#upDisputes").value = disputes || "";
    $("#upTitle").textContent = unit ? "Upload a copy for " + (unit.name || unit.pu_code) : "Upload a result sheet";
    $("#upDisputeNote").textContent = disputes ? "Your upload will be recorded against " + disputes + ". If its numbers differ, it's filed as a dispute." : "";
    fillSelect($("#upLga"), META.lgas.map(function (l) { return { value: l.code, label: l.name }; }), "LGA", unit ? unit.lga_code : "");
    if (unit) {
      upWards(unit.lga_code, unit.ward_code).then(function () { return upUnits(unit.lga_code, unit.ward_code, unit.pu_code); });
    } else {
      fillSelect($("#upWard"), [], "Ward"); $("#upWard").disabled = true;
      fillSelect($("#upUnit"), [], "Polling unit"); $("#upUnit").disabled = true;
    }
    $("#uploadModal").classList.add("on");
  }
  function closeUpload() { $("#uploadModal").classList.remove("on"); }
  function upWards(lga, sel) {
    return get("/api/public/wards?lga=" + lga).then(function (d) {
      fillSelect($("#upWard"), d.rows.map(function (w) { return { value: w.code, label: w.name }; }), "Ward", sel || ""); $("#upWard").disabled = false;
    });
  }
  function upUnits(lga, ward, sel) {
    return get("/api/public/units-in?lga=" + lga + "&ward=" + ward).then(function (d) {
      fillSelect($("#upUnit"), d.rows.map(function (u) { return { value: u.pu_code, label: u.pu_num + " · " + (u.name || "") }; }), "Polling unit", sel || ""); $("#upUnit").disabled = false;
    });
  }
  $$("[data-open-upload]").forEach(function (b) { b.addEventListener("click", function () { openUpload(null, ""); }); });
  $("#uploadModal").addEventListener("click", function (e) { if (e.target === this || e.target.closest("[data-close]")) closeUpload(); });
  $("#upLga").addEventListener("change", function () {
    fillSelect($("#upUnit"), [], "Polling unit"); $("#upUnit").disabled = true;
    if (this.value) upWards(this.value); else { fillSelect($("#upWard"), [], "Ward"); $("#upWard").disabled = true; }
  });
  $("#upWard").addEventListener("change", function () { if (this.value) upUnits($("#upLga").value, this.value); });
  function takeFile(f) {
    if (!f || !/^image\//.test(f.type)) { toast("Choose an image"); return; }
    upFile = f;
    var url = URL.createObjectURL(f);
    $("#dropInner").innerHTML = '<img src="' + url + '" alt="Your photo"><div class="hint">' + esc(f.name) + " · tap to change</div>";
    $("#upSend").disabled = false;
  }
  $("#upFile").addEventListener("change", function () { takeFile(this.files[0]); });
  ["dragover", "dragenter"].forEach(function (ev) { $("#drop").addEventListener(ev, function (e) { e.preventDefault(); this.classList.add("over"); }); });
  ["dragleave", "drop"].forEach(function (ev) { $("#drop").addEventListener(ev, function (e) { e.preventDefault(); this.classList.remove("over"); }); });
  $("#drop").addEventListener("drop", function (e) { takeFile(e.dataTransfer.files[0]); });

  $("#upSend").addEventListener("click", function () {
    if (!upFile) return;
    var fd = new FormData();
    fd.append("image", upFile);
    fd.append("pu_code", $("#upUnit").value || "");
    fd.append("note", $("#upNote").value || "");
    fd.append("disputes", $("#upDisputes").value || "");
    $("#upSend").disabled = true;
    $("#upResult").innerHTML = '<div class="scan"></div><div class="hint">Reading the sheet, checking the photo, comparing with IReV…</div>';
    fetch(API + "/api/public/upload", { method: "POST", body: fd })
      .then(function (r) { return r.json().then(function (b) { if (!r.ok) throw new Error(b.detail || "Upload failed"); return b; }); })
      .then(function (res) {
        var s = res.submission, tr = s.trust || {}, cmp = res.comparison;
        var cls = tr.verdict === "suspicious" ? "bad" : (cmp && cmp.mismatch) ? "warn" : "ok";
        var lines = cmp ? (cmp.mismatch ? "🔴 <b>Doesn't match IReV</b>: " + cmp.rows.filter(function (r) { return r.mismatch; }).map(function (r) {
          return esc(r.party) + " " + fmt(r.irev) + " → " + fmt(r.citizen); }).join(", ") : "🟢 <b>Matches IReV exactly.</b>") : "⏳ INEC hasn't published this unit on IReV yet.";
        $("#upResult").innerHTML = '<div class="result-card ' + cls + '"><div><b>Recorded as ' + esc(s.ref) + "</b> · " + verdictBadge(tr.verdict) + " trust " + tr.score + "/100</div>" +
          '<div class="num">' + esc(votesLine(s.votes)) + "</div><div>" + lines + "</div>" +
          (res.warning ? '<div class="err">' + esc(res.warning) + "</div>" : "") +
          (tr.reasons && tr.reasons.length ? '<ul class="reasons">' + tr.reasons.slice(0, 4).map(function (r) { return '<li class="bad">' + esc(r) + "</li>"; }).join("") + "</ul>" : "") +
          '<div class="row"><button class="btn primary sm" data-view="' + esc(s.pu_code) + '">View this polling unit</button></div></div>';
        refresh(); refreshFeed();
      })
      .catch(function (err) { $("#upResult").innerHTML = '<div class="err">' + esc(err.message) + "</div>"; $("#upSend").disabled = false; });
  });
  $("#upResult").addEventListener("click", function (e) {
    var v = e.target.closest("[data-view]"); if (!v) return;
    closeUpload(); openUnit(v.getAttribute("data-view"));
  });

  // ── Motion: numbers count up, sections rise in as they scroll into view ──
  var CALM = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function countUp(root) {
    if (CALM) return;
    var els = root.querySelectorAll(".tile .v, .dn-hole b, .race-head .pc, .big-gap .v, .ac-lead .muted");
    Array.prototype.forEach.call(els, function (el) {
      var txt = el.textContent, m = txt.match(/^([^\d]*)([\d,]+(?:\.\d+)?)(.*)$/);
      if (!m || el.getAttribute("data-shown") === txt) return;
      el.setAttribute("data-shown", txt);
      var target = parseFloat(m[2].replace(/,/g, "")), dec = (m[2].split(".")[1] || "").length, t0 = null;
      function frame(ts) {
        if (!t0) t0 = ts;
        var k = Math.min(1, (ts - t0) / 900), e = 1 - Math.pow(1 - k, 3), v = target * e;
        el.textContent = m[1] + (dec ? v.toFixed(dec) : fmt(Math.round(v))) + m[3];
        if (k < 1) requestAnimationFrame(frame); else el.textContent = txt;
      }
      requestAnimationFrame(frame);
    });
  }
  if (!CALM && "IntersectionObserver" in window) {
    var seen = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add("in"); seen.unobserve(e.target); } });
    }, { threshold: 0.12 });
    document.querySelectorAll("main .panel, main .band, .how-strip > span, .donut").forEach(function (el) { el.classList.add("reveal"); seen.observe(el); });
  }

  // ── Headline: phrases typed in turn ──────────────────────────────────────
  (function headline() {
    var lines = [["Every vote.", "Watched."], ["Seen a result online?", "Check it here."], ["See your vote", "count."],
      ["Snap the sheet.", "We check it."], ["No fake sheets.", "No hiding."]];
    var a = $("#h1a"), b = $("#h1b"), i = 0;
    if (!a || !b || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    function type(el, text, done) {
      var n = 0; (function step() { el.textContent = text.slice(0, ++n); if (n < text.length) setTimeout(step, 55); else done(); })();
    }
    function erase(done) {
      (function step() {
        if (b.textContent) b.textContent = b.textContent.slice(0, -1);
        else if (a.textContent) a.textContent = a.textContent.slice(0, -1);
        else return done();
        setTimeout(step, 22);
      })();
    }
    function next() {
      i = (i + 1) % lines.length;
      erase(function () { type(a, lines[i][0], function () { type(b, lines[i][1], function () { setTimeout(next, 2600); }); }); });
    }
    setTimeout(next, 3000);
  })();

  // ── Boot ─────────────────────────────────────────────────────────────────
  readUrl();
  var startPhoto = (new URLSearchParams(location.search).get("photo") || "").toUpperCase();
  var startPu = location.pathname.match(/^\/pu\/([\d-]+)/);   // read before the filters rewrite the URL
  get("/api/public/meta").then(function (m) {
    META = m;
    META.parties.forEach(function (p) { PARTY[p.key] = p; });
    $("#elecChip").textContent = m.election.short;
    document.title = "Eagle Eye: " + m.election.name;
    $("#heroKicker").textContent = m.election.name;
    var wa = window.EE_WHATSAPP || m.whatsapp_number;
    if (wa) { $("#waBtn").href = "https://wa.me/" + wa + "?text=" + encodeURIComponent("Hi Eagle Eye"); $("#waBtn").hidden = false; }
    $("#irevBtn").href = m.election.irev_url;
    setupFilters(); syncFilterUi(); setupMap(); refresh(); refreshFeed();
    setInterval(refreshFeed, 30000);
    setInterval(function () { if (!document.hidden && !POPUP_OPEN && !$("#drawer").classList.contains("on")) refresh(); }, 90000);
    if (startPu) { history.replaceState({ pu: startPu[1] }, "", "/pu/" + startPu[1] + qs()); openUnit(startPu[1], true, startPhoto); }
    $("#demoNote").textContent = m.lgas.length ? m.lgas.reduce(function (n, l) { return n + l.units; }, 0) + " polling units · " + m.lgas.length + " LGAs" : "";
  }).catch(function (e) {
    $("#tilesIrev").innerHTML = '<div class="tile" style="grid-column:1/-1">Results are offline right now.</div>';
    $("#tilesCit").innerHTML = "";
  });
})();
