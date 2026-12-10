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

function aifTone(text) {
  var value = String(text == null ? "" : text);
  if (value.charAt(0) === "+") return "pos";
  if (value.charAt(0) === "\u2212" || value.charAt(0) === "-") return "neg";
  return "flat";
}

function aifSyncPlan(have, want) {
  var add = [];
  var remove = [];
  var seen = {};
  var got = {};
  var i;
  for (i = 0; i < want.length; i += 1) seen[String(want[i])] = true;
  for (i = 0; i < have.length; i += 1) {
    if (!seen[String(have[i])]) remove.push(String(have[i]));
  }
  for (i = 0; i < have.length; i += 1) got[String(have[i])] = true;
  for (i = 0; i < want.length; i += 1) {
    if (!got[String(want[i])]) add.push(String(want[i]));
  }
  return { add: add, remove: remove };
}

function aifAgedSnapshot(snap, nowMs, receivedAt) {
  var server = Date.parse(snap && (snap.server_now || snap.at));
  if (!snap || !isFinite(server) || !isFinite(nowMs) || !isFinite(receivedAt)) return snap;
  var copy = {};
  var key;
  for (key in snap) {
    if (Object.prototype.hasOwnProperty.call(snap, key)) copy[key] = snap[key];
  }
  copy.server_now = new Date(server + Math.max(0, nowMs - receivedAt)).toISOString();
  return copy;
}

(function () {
  "use strict";
  if (typeof document === "undefined") return;

  var seq = null;
  var hidden = false;
  var skip = 0;
  var penalty = 0;
  var last = null;
  var receivedAt = null;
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

  function writeTone(selector, value) {
    if (value == null) return;
    var text = String(value);
    var tone = aifTone(text);
    root().querySelectorAll(selector).forEach(function (node) {
      if (node.textContent !== text) node.textContent = text;
      node.classList.remove("pos", "neg", "flat");
      node.classList.add(tone);
    });
  }

  function safeTicket(ticket) {
    return /^[A-Za-z0-9_-]+$/.test(String(ticket || "")) ? String(ticket) : "";
  }

  function holders(slot) {
    return slot.querySelectorAll("tr[data-ticket], article.mini[data-ticket], article.card[data-ticket]");
  }

  function fillClone(node, ticket, row) {
    node.setAttribute("data-ticket", ticket);
    node.querySelectorAll("[data-ticket]").forEach(function (child) {
      child.setAttribute("data-ticket", ticket);
    });
    node.querySelectorAll("[data-bind]").forEach(function (child) {
      var bind = child.getAttribute("data-bind") || "";
      child.setAttribute("data-bind", bind.replace(/pos\.[^.]+\./, "pos." + ticket + "."));
    });
    var cells = node.querySelectorAll("td");
    if (cells.length >= 8 && row) {
      cells[0].textContent = row.symbol || "";
      cells[1].textContent = row.side || "";
      if (cells[4].querySelector("[data-bind]")) cells[4].querySelector("[data-bind]").textContent = row.mark || "";
      if (cells[7].querySelector("[data-bind]")) cells[7].querySelector("[data-bind]").textContent = row.floating || "";
    }
  }

  function syncSlot(slot, snap) {
    var rows = (snap.display && snap.display.positions) || {};
    var want = Object.keys(rows).map(safeTicket).filter(Boolean);
    var have = [];
    holders(slot).forEach(function (node) { have.push(node.getAttribute("data-ticket") || ""); });
    var plan = aifSyncPlan(have, want);
    plan.remove.forEach(function (ticket) {
      slot.querySelectorAll('[data-ticket="' + ticket + '"]').forEach(function (node) {
        var tag = node.tagName;
        if (tag === "TR" || tag === "ARTICLE") node.remove();
      });
    });
    plan.add.forEach(function (ticket) {
      var sample = holders(slot)[0];
      var parent = slot.querySelector("tbody") || slot.querySelector(".row-cards") || slot;
      var node;
      if (sample) {
        node = sample.cloneNode(true);
        fillClone(node, ticket, rows[ticket]);
      } else {
        node = document.createElement("tr");
        node.setAttribute("data-ticket", ticket);
        var mark = document.createElement("span");
        mark.setAttribute("data-bind", "pos." + ticket + ".mark");
        mark.setAttribute("data-ticket", ticket);
        var floating = document.createElement("span");
        floating.setAttribute("data-bind", "pos." + ticket + ".floating");
        floating.setAttribute("data-ticket", ticket);
        var markCell = document.createElement("td");
        var floatCell = document.createElement("td");
        markCell.appendChild(mark);
        floatCell.appendChild(floating);
        node.appendChild(markCell);
        node.appendChild(floatCell);
      }
      parent.appendChild(node);
    });
    slot.setAttribute("data-tickets", want.join("|"));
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
    root().querySelectorAll('[data-live-slot="book"], [data-live-slot="positions"]').forEach(function (slot) {
      syncSlot(slot, snap);
    });
    var rows = show.positions || {};
    Object.keys(rows).forEach(function (ticket) {
      if (!safeTicket(ticket)) return;
      var row = rows[ticket] || {};
      write('[data-bind="pos.' + ticket + '.mark"]', row.mark);
      writeTone('[data-bind="pos.' + ticket + '.floating"]', row.floating);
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
        if (last) paintBadge(aifAgeLabel(aifAgedSnapshot(last, Date.now(), receivedAt)));
        penalty = 0;
        return null;
      }
      if (!res.ok) throw new Error("panel");
      return res.json();
    }).then(function (body) {
      if (!body) return;
      penalty = 0;
      receivedAt = Date.now();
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
    receivedAt = Date.now();
    window.__aifSnap = first;
    paintBadge(aifAgeLabel(first));
  }
  window.__aifLiveTimer = setInterval(tick, POLL_MS);
  window.__aifRepaint = paint;
})();

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    aifAgeLabel: aifAgeLabel,
    aifTone: aifTone,
    aifSyncPlan: aifSyncPlan,
    aifAgedSnapshot: aifAgedSnapshot
  };
}
