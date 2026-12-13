/* Eagle Eye reviewer console. */
(function () {
  "use strict";
  var API = window.EE_API || "";
  var $ = function (s) { return document.querySelector(s); };
  var token = null;
  try { token = sessionStorage.getItem("ee-token"); } catch (e) {}

  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function toast(m) { var t = $("#toast"); t.textContent = m; t.classList.add("on"); setTimeout(function () { t.classList.remove("on"); }, 2500); }
  function call(path, opts) {
    opts = opts || {};
    opts.credentials = API ? "omit" : "include";   // hosted separately: the Bearer token is enough
    opts.headers = Object.assign({}, opts.headers || {}, token ? { Authorization: "Bearer " + token } : {});
    return fetch(API + path, opts).then(function (r) {
      if (r.status === 401) { location.href = "/admin/login"; throw new Error("Signed out"); }
      if (!r.ok) return r.json().catch(function () { return {}; }).then(function (b) { throw new Error(b.detail || r.statusText); });
      return r;
    });
  }
  var labels = { trusted: "Verified", needs_review: "Needs a check", suspicious: "Suspicious" };

  function load() {
    var q = "?limit=60&verdict=" + $("#fVerdict").value + "&status=" + $("#fState").value;
    call("/api/admin/submissions" + q).then(function (r) { return r.json(); }).then(function (d) {
      $("#qSub").textContent = d.total + " upload" + (d.total === 1 ? "" : "s") + " in this view";
      $("#queue").innerHTML = d.rows.map(function (s) {
        var tr = s.trust || {};
        var votes = Object.keys(s.votes || {}).sort(function (a, b) { return s.votes[b] - s.votes[a]; }).slice(0, 5).map(function (p) { return p + " " + s.votes[p]; }).join(" · ");
        return '<div class="rev"><img src="' + (s.file_id ? API + "/api/public/media/" + s.file_id : "") + '" alt="" data-zoom>' +
          '<div><div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center"><b>' + esc(s.ref) + '</b><span class="badge v-' + tr.verdict + '">' + (labels[tr.verdict] || "") + " · " + tr.score + "/100</span>" +
          '<span class="badge st-' + (s.status === "published" ? "match" : "no_data") + '">' + esc(s.status) + "</span>" +
          (s.disputes ? '<span class="badge st-contested">disputes ' + esc(s.disputes) + "</span>" : "") + "</div>" +
          '<div class="muted" style="font-size:13px;margin-top:4px"><a href="/pu/' + esc(s.pu_code) + '" target="_blank">' + esc(s.unit_label || s.pu_code) + "</a> · " + esc(s.source) + "</div>" +
          '<div class="mono" style="font-size:13px;margin-top:4px">' + esc(votes) + "</div>" +
          "<ul>" + (tr.reasons || []).slice(0, 5).map(function (r) { return "<li>" + esc(r) + "</li>"; }).join("") + "</ul>" +
          (s.review ? '<div class="hint">Reviewed: ' + esc(s.review.action) + " by " + esc(s.review.by) + "</div>" : "") + "</div>" +
          '<div class="acts">' +
          '<button class="btn sm primary" data-act="accept" data-ref="' + esc(s.ref) + '">✓ Accept</button>' +
          '<button class="btn sm" data-act="reject" data-ref="' + esc(s.ref) + '">✕ Reject</button>' +
          '<button class="btn sm" data-act="hide" data-ref="' + esc(s.ref) + '">Hide</button>' +
          (s.status !== "published" ? '<button class="btn sm" data-act="restore" data-ref="' + esc(s.ref) + '">Restore</button>' : "") + "</div></div>";
      }).join("") || '<div class="empty">Nothing waiting. 🎉</div>';
    }).catch(function (e) { toast(e.message); });
  }

  $("#queue").addEventListener("click", function (e) {
    var z = e.target.closest("[data-zoom]");
    if (z) { $("#lightbox img").src = z.src; $("#lightbox").classList.add("on"); return; }
    var b = e.target.closest("[data-act]"); if (!b) return;
    var act = b.getAttribute("data-act"), ref = b.getAttribute("data-ref");
    var note = act === "reject" ? (prompt("Why is it rejected? (shared with the uploader)") || "") : "";
    call("/api/admin/submissions/" + ref + "/review", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: act, note: note }) })
      .then(function () { toast(ref + ": " + act + "ed"); load(); }).catch(function (err) { toast(err.message); });
  });
  $("#lightbox").addEventListener("click", function () { this.classList.remove("on"); });
  $("#fVerdict").addEventListener("change", load);
  $("#fState").addEventListener("change", load);

  $("#irevForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var fd = new FormData();
    fd.append("image", $("#irevFile").files[0]);
    fd.append("pu_code", $("#irevCode").value.trim());
    fd.append("image_url", $("#irevUrl").value.trim());
    $("#irevOut").textContent = "Reading…";
    call("/api/admin/irev", { method: "POST", body: fd }).then(function (r) { return r.json(); }).then(function (d) {
      $("#irevOut").innerHTML = "Saved for <a href='/pu/" + esc(d.pu_code) + "' target='_blank'>" + esc(d.pu_code) + "</a>: " +
        esc(Object.keys(d.votes || {}).map(function (p) { return p + " " + d.votes[p]; }).join(" · "));
    }).catch(function (err) { $("#irevOut").textContent = err.message; });
  });

  $("#exportBtn").addEventListener("click", function () {
    call("/api/admin/export.csv").then(function (r) { return r.blob(); }).then(function (b) {
      var a = document.createElement("a"); a.href = URL.createObjectURL(b); a.download = "eagle-eye.csv"; a.click();
    }).catch(function (err) { toast(err.message); });
  });
  $("#logout").addEventListener("click", function (e) {
    e.preventDefault();
    try { sessionStorage.removeItem("ee-token"); } catch (err) {}
    fetch(API + "/admin/logout", { method: "POST", credentials: API ? "omit" : "include" }).finally(function () { location.href = "/admin/login"; });
  });

  call("/api/me").then(function (r) { return r.json(); }).then(function (d) { $("#who").textContent = d.user; load(); }).catch(function () {});
})();
