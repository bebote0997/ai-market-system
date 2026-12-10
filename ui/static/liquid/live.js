/* One refresh for every number on the panel. Loaded only when the snapshot flag is on. */
var POLL_MS = 5000;

function aifAgeLabel(snap) {
  var state = (snap && snap.state) || {};
  var server = Date.parse(snap && (snap.server_now || snap.at));
  var at = Date.parse(snap && snap.at);
  if (!snap || !isFinite(server) || !isFinite(at)) {
    return { text: "sin servicio", badge: "SIN DATOS VIVOS", tone: "bad", age: null };
  }
  var age = Math.max(0, (server - at) / 1000);
  if (state.market_closed || state.stale_reason === "closed") {
    return { text: "Mercado cerrado", badge: "Mercado cerrado", tone: "wait", age: age };
  }
  if (state.stale_reason === "no_service") {
    return { text: "sin servicio", badge: "SIN DATOS VIVOS", tone: "bad", age: age };
  }
  if (state.stale_reason === "quotes") {
    return { text: "sin cotización · hace " + Math.floor(age) + " s", badge: "sin cotización", tone: "wait", age: age };
  }
  if (age > 60) {
    var minutes = Math.floor(age / 60) || 1;
    return { text: "DATOS VIEJOS · hace " + minutes + " min", badge: "DATOS VIEJOS · hace " + minutes + " min", tone: "bad", age: age };
  }
  if (age > 15 || state.stale_reason === "book") {
    return { text: "retrasado hace " + Math.floor(age) + " s", badge: "retrasado hace " + Math.floor(age) + " s", tone: "wait", age: age };
  }
  return { text: "Actualizado · hace " + Math.floor(age) + " s", badge: "", tone: "", age: age };
}

(function () {
  "use strict";
  if (typeof document === "undefined") return;

  var seq = null;
  var hidden = false;
  var skip = 0;
  var penalty = 0;
  var last = null;
  var painting = false;

  function root() {
    return document.querySelector(".lg") || document;
  }

  function write(selector, value) {
    if (value == null) return;
    root().querySelectorAll(selector).forEach(function (node) {
      if (node.textContent !== String(value)) node.textContent = String(value);
    });
  }

  function paintBadge(label) {
    write('[data-bind="head.fresh"]', label.text);
    root().querySelectorAll('[data-bind="head.badge"]').forEach(function (node) {
      node.textContent = label.badge || "";
      node.className = "badge" + (label.tone ? " " + label.tone : "");
    });
  }

  function paint(snap) {
    if (!snap || !snap.display) return;
    painting = true;
    window.__aifSnap = snap;
    last = snap;
    seq = snap.seq;
    var show = snap.display;
    ["balance", "equity", "today", "total", "floating_total"].forEach(function (key) {
      if (show[key] == null) return;
      var selector = key === "floating_total" ? '[data-bind="kpi.positions-floating"]' : '[data-bind="kpi.' + key + '"]';
      write(selector, show[key]);
    });
    var rows = show.positions || {};
    Object.keys(rows).forEach(function (ticket) {
      var row = rows[ticket] || {};
      write('[data-bind="pos.' + ticket + '.mark"]', row.mark);
      write('[data-bind="pos.' + ticket + '.floating"]', row.floating);
    });
    paintBadge(aifAgeLabel(snap));
    painting = false;
    if (window.__aifChartHook) window.__aifChartHook();
  }

  function embedded() {
    var node = document.getElementById("aif-snap");
    if (!node) return null;
    try { return JSON.parse(node.textContent || ""); } catch (err) { return null; }
  }

  function tick() {
    if (hidden) return;
    var pace = last && last.state && last.state.market_closed ? 12 : 1;
    if (skip > 0) { skip -= 1; return; }
    if (pace > 1) skip = pace - 1;
    var headers = { "Accept": "application/json" };
    if (seq != null) headers["If-None-Match"] = '"' + seq + '"';
    fetch("/panel/snapshot.json", {
      method: "GET",
      credentials: "same-origin",
      cache: "no-store",
      headers: headers
    }).then(function (res) {
      if (res.status === 304) {
        if (last) paintBadge(aifAgeLabel(last));
        penalty = 0;
        return null;
      }
      if (!res.ok) throw new Error("panel");
      return res.json();
    }).then(function (body) {
      if (!body) return;
      penalty = 0;
      if (body.seq === seq) {
        last = body;
        window.__aifSnap = body;
        paintBadge(aifAgeLabel(body));
        return;
      }
      paint(body);
    }).catch(function () {
      penalty = penalty ? Math.min(penalty * 2, 4) : 1;
      skip = penalty;
      paintBadge({ text: "sin conexión con el panel", badge: "sin conexión con el panel", tone: "bad" });
    });
  }

  document.addEventListener("visibilitychange", function () {
    hidden = document.visibilityState === "hidden";
    if (!hidden) {
      skip = 0;
      tick();
    }
  });

  var first = embedded();
  if (first) {
    seq = first.seq;
    last = first;
    window.__aifSnap = first;
    paintBadge(aifAgeLabel(first));
  }
  window.__aifLiveTimer = setInterval(tick, POLL_MS);
  window.__aifRepaint = paint;
})();

if (typeof module !== "undefined" && module.exports) {
  module.exports = { aifAgeLabel: aifAgeLabel };
}
