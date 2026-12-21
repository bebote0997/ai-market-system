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

function aifHeaderChip(snap) {
  var label = aifAgeLabel(snap);
  var at = Date.parse(snap && snap.at);
  var clock = "";
  if (isFinite(at)) {
    var parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: "America/New_York", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"
    }).formatToParts(new Date(at));
    function piece(kind) {
      var i;
      for (i = 0; i < parts.length; i += 1) if (parts[i].type === kind) return parts[i].value;
      return "00";
    }
    clock = piece("hour") + ":" + piece("minute") + ":" + piece("second");
  }
  var age = label.age == null ? null : Math.floor(label.age);
  var state = "fresh";
  if (age == null || age > 60 || label.tone === "bad") state = "stale";
  else if (age > 15 || label.tone === "wait") state = "aging";
  var text = clock ? ("Actualizado " + clock + " ET · hace " + age + " s") : label.text;
  return { text: text, state: state, age: label.age };
}

function aifCuentaQuery() {
  var raw = "";
  try { raw = String(window.location.search || ""); } catch (err) { raw = ""; }
  var match = raw.match(/[?&]cuenta=([^&]*)/);
  if (!match) return "";
  return "?cuenta=" + match[1];
}

function aifPositionFields(snap, ticket) {
  var list = (snap && snap.positions) || [];
  var i;
  for (i = 0; i < list.length; i += 1) {
    if (list[i] && String(list[i].ticket) === String(ticket)) return list[i];
  }
  return {};
}

function aifFieldText(info, show, name) {
  if (name === "mark") return String(show.mark || info.mark || "");
  if (name === "floating") return String(show.floating || info.floating || "");
  return String(info[name] || "");
}

function aifBlankTableRow(ticket, snap) {
  var info = aifPositionFields(snap, ticket);
  var show = (snap && snap.display && snap.display.positions && snap.display.positions[ticket]) || {};
  var fields = ["symbol", "side", "lots", "entry", "mark", "sl", "tp", "floating"];
  var tr = document.createElement("tr");
  tr.setAttribute("data-ticket", ticket);
  fields.forEach(function (name) {
    var td = document.createElement("td");
    if (name !== "symbol" && name !== "side") td.className = "num";
    var text = aifFieldText(info, show, name);
    if (name === "mark" || name === "floating") {
      var span = document.createElement("span");
      span.setAttribute("data-bind", "pos." + ticket + "." + name);
      span.setAttribute("data-ticket", ticket);
      span.textContent = text;
      if (name === "floating") span.className = "pl-pill " + aifTone(text);
      td.appendChild(span);
    } else {
      td.textContent = text;
    }
    tr.appendChild(td);
  });
  return tr;
}

function aifBlankCard(ticket, snap) {
  var info = aifPositionFields(snap, ticket);
  var show = (snap && snap.display && snap.display.positions && snap.display.positions[ticket]) || {};
  var article = document.createElement("article");
  article.className = "mini";
  article.setAttribute("data-ticket", ticket);
  var header = document.createElement("header");
  header.textContent = [info.symbol, info.side].filter(Boolean).join(" ");
  article.appendChild(header);
  ["lots", "entry", "mark", "sl", "tp", "floating"].forEach(function (name) {
    var line = document.createElement("div");
    line.className = "kv-row";
    var label = document.createElement("span");
    label.textContent = { lots: "Lotes", entry: "Entrada", mark: "Precio actual", sl: "SL", tp: "TP", floating: "P/L flotante" }[name];
    var value = document.createElement("b");
    var text = aifFieldText(info, show, name);
    if (name === "mark" || name === "floating") {
      var span = document.createElement("span");
      span.setAttribute("data-bind", "pos." + ticket + "." + name);
      span.setAttribute("data-ticket", ticket);
      span.textContent = text;
      if (name === "floating") span.className = "pl-pill " + aifTone(text);
      value.appendChild(span);
    } else {
      value.textContent = text;
    }
    line.appendChild(label);
    line.appendChild(value);
    article.appendChild(line);
  });
  return article;
}

function aifBlankRow(ticket, snap, parent) {
  var table = parent && parent.tagName === "TBODY";
  return table ? aifBlankTableRow(ticket, snap) : aifBlankCard(ticket, snap);
}

function aifApplyLevels(root, snap) {
  if (!root || !snap || !root.querySelectorAll) return;
  var rows = snap.positions || [];
  rows.forEach(function (info) {
    if (!info || info.ticket == null) return;
    var ticket = String(info.ticket);
    if (!/^[A-Za-z0-9_-]+$/.test(ticket)) return;
    // A missing key leaves the painted level alone. An explicit null was cleared
    // on the snapshot, so the old number must not stay until a reload.
    var sl = Object.prototype.hasOwnProperty.call(info, "sl")
      ? (info.sl == null ? "—" : String(info.sl)) : null;
    var tp = Object.prototype.hasOwnProperty.call(info, "tp")
      ? (info.tp == null ? "—" : String(info.tp)) : null;
    root.querySelectorAll('[data-ticket="' + ticket + '"]').forEach(function (node) {
      if (sl != null) {
        node.querySelectorAll('[data-bind="pos.' + ticket + '.sl"]').forEach(function (el) {
          if (el.textContent !== sl) el.textContent = sl;
        });
      }
      if (tp != null) {
        node.querySelectorAll('[data-bind="pos.' + ticket + '.tp"]').forEach(function (el) {
          if (el.textContent !== tp) el.textContent = tp;
        });
      }
      if (node.tagName === "TR") {
        var cells = node.querySelectorAll("td");
        if (cells.length >= 8) {
          if (sl != null && cells[5].textContent !== sl) cells[5].textContent = sl;
          if (tp != null && cells[6].textContent !== tp) cells[6].textContent = tp;
        }
      }
      node.querySelectorAll("span").forEach(function (label) {
        var next = label.nextElementSibling;
        if (!next || next.tagName !== "B" || next.querySelector("[data-bind]")) return;
        if (label.textContent === "SL" && sl != null && next.textContent !== sl) next.textContent = sl;
        if (label.textContent === "TP" && tp != null && next.textContent !== tp) next.textContent = tp;
      });
    });
  });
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
  if (typeof document === "undefined" || window.__aifNoPoll) return;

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

  function writeFloating(selector, value) {
    if (value == null) return;
    var text = String(value);
    var cut = text.indexOf(" · ");
    var main = cut < 0 ? text : text.slice(0, cut);
    var minor = cut < 0 ? "" : text.slice(cut + 3);
    var tone = aifTone(main);
    root().querySelectorAll(selector).forEach(function (node) {
      if (node.textContent !== main) node.textContent = main;
      node.classList.remove("pos", "neg", "flat");
      node.classList.add(tone);
      var host = node.parentNode;
      var usd = host ? host.querySelector(".usd") : null;
      if (usd && usd.textContent !== minor) usd.textContent = minor;
    });
  }

  function writeTone(selector, value) {
    if (value == null) return;
    var text = String(value);
    var cut = text.indexOf(" · ");
    var main = cut < 0 ? text : text.slice(0, cut);
    var minor = cut < 0 ? "" : text.slice(cut + 3);
    var tone = aifTone(main);
    root().querySelectorAll(selector).forEach(function (node) {
      var unit = "";
      var figure = main;
      if (main.slice(-4) === " USC") { unit = "USC"; figure = main.slice(0, -4); }
      else if (main.slice(-4) === " USD") { unit = "USD"; figure = main.slice(0, -4); }
      if (unit) {
        node.textContent = "";
        node.appendChild(document.createTextNode(figure));
        var span = document.createElement("span");
        span.className = "unit";
        span.textContent = unit;
        node.appendChild(span);
      } else if (node.textContent !== main) {
        node.textContent = main;
      }
      node.classList.remove("pos", "neg", "flat");
      node.classList.add(tone);
      var card = node.closest ? node.closest(".kpi") : null;
      var line = card ? card.querySelector(".minor") : null;
      if (minor) {
        if (!line && card) {
          line = document.createElement("div");
          line.className = "minor";
          if (node.nextSibling) card.insertBefore(line, node.nextSibling);
          else card.appendChild(line);
        }
        if (line && line.textContent !== minor) line.textContent = minor;
      } else if (line) {
        line.textContent = "";
      }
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
      if (cells[5] && row.sl != null) cells[5].textContent = String(row.sl);
      if (cells[6] && row.tp != null) cells[6].textContent = String(row.tp);
      if (cells[7].querySelector("[data-bind]")) cells[7].querySelector("[data-bind]").textContent = row.floating || "";
    }
  }

  function aifPlaceRow(parent, ticket, snap, displayRow) {
    var sample = parent.querySelector("[data-ticket]");
    if (sample) {
      var node = sample.cloneNode(true);
      fillClone(node, ticket, displayRow);
      return node;
    }
    return aifBlankRow(ticket, snap, parent);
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
      var tbody = slot.querySelector("tbody");
      var cards = slot.querySelector(".row-cards");
      if (tbody) tbody.appendChild(aifPlaceRow(tbody, ticket, snap, rows[ticket]));
      if (cards) cards.appendChild(aifPlaceRow(cards, ticket, snap, rows[ticket]));
      if (!tbody && !cards) slot.appendChild(aifBlankCard(ticket, snap));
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

  function paintChip(snap) {
    var chip = aifHeaderChip(snap);
    write('[data-bind="head.age-text"]', chip.text);
    root().querySelectorAll('[data-bind="head.age"]').forEach(function (node) {
      node.setAttribute("data-state", chip.state);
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
      writeTone(selector, show[key]);
    });
    root().querySelectorAll('[data-live-slot="book"], [data-live-slot="positions"]').forEach(function (slot) {
      syncSlot(slot, snap);
    });
    var rows = show.positions || {};
    Object.keys(rows).forEach(function (ticket) {
      if (!safeTicket(ticket)) return;
      var row = rows[ticket] || {};
      write('[data-bind="pos.' + ticket + '.mark"]', row.mark);
      writeFloating('[data-bind="pos.' + ticket + '.floating"]', row.floating);
    });
    aifApplyLevels(root(), snap);
    paintBadge(aifAgeLabel(snap));
    paintChip(snap);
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
    fetch("/panel/snapshot.json" + aifCuentaQuery(), {
      method: "GET",
      credentials: "same-origin",
      cache: "no-store",
      headers: headers
    }).then(function (res) {
      if (res.status === 304) {
        if (last) {
          var aged = aifAgedSnapshot(last, Date.now(), receivedAt);
          paintBadge(aifAgeLabel(aged));
          paintChip(aged);
        }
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
        paintChip(body);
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
    paintChip(first);
  }
  window.__aifLiveTimer = setInterval(tick, POLL_MS);
  window.__aifRepaint = paint;
})();

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    aifAgeLabel: aifAgeLabel,
    aifTone: aifTone,
    aifSyncPlan: aifSyncPlan,
    aifAgedSnapshot: aifAgedSnapshot,
    aifHeaderChip: aifHeaderChip,
    aifCuentaQuery: aifCuentaQuery,
    aifBlankRow: aifBlankRow,
    aifApplyLevels: aifApplyLevels
  };
}
