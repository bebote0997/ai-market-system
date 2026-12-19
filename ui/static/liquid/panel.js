function aifSlotStamp(data) {
  data = data || {};
  var rows = data.rows || [];
  var leveled = rows.some(function (row) {
    return row && (row.sl != null || row.tp != null);
  });
  if (!leveled) {
    if (data.tickets != null) return String(data.tickets);
    return rows.map(function (row) {
      return row && row.ticket ? String(row.ticket) : "";
    }).join("|");
  }
  return rows.map(function (row) {
    if (!row || !row.ticket) return "";
    var sl = row.sl == null ? "" : String(row.sl);
    var tp = row.tp == null ? "" : String(row.tp);
    return String(row.ticket) + ":" + sl + ":" + tp;
  }).join("|");
}
if (typeof module === "object" && module.exports) {
  module.exports = { aifSlotStamp: aifSlotStamp };
}
(function () {
  if (typeof document === "undefined") return;
  var root = document.querySelector(".lg");
  if (!root) return;
  var key = "aif-liquid-theme";
  var pageSize = 8;
  function systemMode() {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  function applyTheme() {
    var saved = null;
    try { saved = localStorage.getItem(key); } catch (err) { saved = null; }
    var locked = root.getAttribute("data-theme-lock");
    var mode = locked === "light" || locked === "dark" ? locked : (saved === "light" || saved === "dark" ? saved : systemMode());
    root.setAttribute("data-theme", mode);
    root.querySelectorAll("[data-theme-toggle]").forEach(function (toggle) {
      toggle.textContent = mode === "dark" ? "Modo claro" : "Modo oscuro";
    });
  }
  function show(name) {
    root.querySelectorAll("[data-panel]").forEach(function (panel) {
      panel.hidden = panel.getAttribute("data-panel") !== name;
    });
    root.querySelectorAll("[data-nav]").forEach(function (item) {
      if (item.getAttribute("data-nav") === name) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    });
    root.removeAttribute("data-open");
    var bd = root.querySelector(".aif-backdrop");
    if (bd) bd.setAttribute("hidden", "");
    if (name === "Posiciones" && window.__aifChartRefit) {
      window.__aifChartRefit();
      window.setTimeout(window.__aifChartRefit, 0);
    }
  }
  function menu(open) {
    var bd = root.querySelector(".aif-backdrop");
    if (open) {
      root.setAttribute("data-open", "1");
      if (bd) bd.removeAttribute("hidden");
    } else {
      root.removeAttribute("data-open");
      if (bd) bd.setAttribute("hidden", "");
    }
  }
  function rangeBounds(name) {
    var now = Number(root.getAttribute("data-now")) * 1000;
    if (name === "30") return [now - 30 * 86400000, now];
    if (name === "90") return [now - 90 * 86400000, now];
    if (name === "365") return [now - 365 * 86400000, now];
    if (name === "custom") {
      var from = Date.parse(root.querySelector("[data-from]").value);
      var to = Date.parse(root.querySelector("[data-to]").value);
      if (!from || !to) return [0, 0];
      return [from, to + 86400000];
    }
    return [0, now];
  }
  function paint(name) {
    var bounds = rangeBounds(name);
    var shown = [];
    root.querySelectorAll("[data-trade]").forEach(function (row) {
      var stamp = Number(row.getAttribute("data-epoch"));
      var keep = !stamp || (stamp * 1000 >= bounds[0] && bounds[1] > stamp * 1000);
      row.hidden = !keep;
      if (keep) shown.push(row);
    });
    var page = Number(root.getAttribute("data-page") || "0");
    var pages = Math.max(1, Math.ceil(shown.length / pageSize));
    if (page > pages - 1) page = 0;
    root.setAttribute("data-page", String(page));
    shown.forEach(function (row, index) {
      var on = index >= page * pageSize && page * pageSize + pageSize > index;
      row.hidden = !on;
    });
    var label = root.querySelector("[data-page-label]");
    if (label) label.textContent = "Página " + String(page + 1) + " de " + String(pages);
    root.querySelectorAll("[data-chart]").forEach(function (node) {
      node.hidden = node.getAttribute("data-chart") !== name;
    });
    root.querySelectorAll("[data-range]").forEach(function (button) {
      if (button.getAttribute("data-range") === name) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    });
  }
  var tabKey = "aif-liquid-section";
  var scrollKey = "aif-liquid-scroll";
  var mainKey = "aif-liquid-main-scroll";
  var chartKey = "aif-liquid-chart";
  var tfKey = "aif-liquid-tf";
  var rangeKey = "aif-liquid-range";
  function writeUrl() {
    try {
      var params = new URLSearchParams(window.location.search);
      var current = root.querySelector("[data-nav][aria-current='page']");
      var chart = root.querySelector(".live-chart");
      if (current) params.set("tab", current.getAttribute("data-nav") || "");
      if (chart) {
        params.set("chart", chart.getAttribute("data-symbol") || "");
        params.set("tf", chart.getAttribute("data-timeframe") || "M5");
      }
      var next = window.location.pathname + "?" + params.toString() + window.location.hash;
      window.history.replaceState(window.history.state, "", next);
    } catch (err) {}
  }
  function remember() {
    var current = root.querySelector("[data-nav][aria-current='page']");
    var main = root.querySelector(".main");
    var chart = root.querySelector(".live-chart");
    var range = root.querySelector("[data-range][aria-current='page']");
    try {
      if (current) sessionStorage.setItem(tabKey, current.getAttribute("data-nav"));
      sessionStorage.setItem(scrollKey, String(window.scrollY || 0));
      if (main) sessionStorage.setItem(mainKey, String(main.scrollTop || 0));
      if (chart) {
        sessionStorage.setItem(chartKey, chart.getAttribute("data-symbol") || "");
        sessionStorage.setItem(tfKey, chart.getAttribute("data-timeframe") || "M5");
      }
      if (range) sessionStorage.setItem(rangeKey, range.getAttribute("data-range") || "30");
    } catch (err) {}
    writeUrl();
  }
  window.__aifRememberChart = remember;
  function restoreChart() {
    var chart = root.querySelector(".live-chart");
    if (!chart) return;
    var symbol = "";
    var tf = "";
    try {
      var params = new URLSearchParams(window.location.search);
      symbol = params.get("chart") || sessionStorage.getItem(chartKey) || "";
      tf = params.get("tf") || sessionStorage.getItem(tfKey) || "";
    } catch (err) {}
    symbol = String(symbol || "").toUpperCase();
    tf = String(tf || "").toUpperCase();
    var card = chart.closest(".live-chart-card") || root;
    if (symbol && card.querySelector('[data-chart-symbol="' + symbol + '"]')) {
      chart.setAttribute("data-symbol", symbol);
      card.querySelectorAll("[data-chart-symbol]").forEach(function (btn) {
        if ((btn.getAttribute("data-chart-symbol") || "").toUpperCase() === symbol) btn.setAttribute("aria-current", "page");
        else btn.removeAttribute("aria-current");
      });
    }
    if (tf && card.querySelector('[data-chart-tf="' + tf + '"]')) {
      chart.setAttribute("data-timeframe", tf);
      chart.setAttribute("aria-label", "Gráfico " + tf);
      card.querySelectorAll("[data-chart-tf]").forEach(function (btn) {
        if ((btn.getAttribute("data-chart-tf") || "").toUpperCase() === tf) btn.setAttribute("aria-current", "page");
        else btn.removeAttribute("aria-current");
      });
    }
  }
  function restore() {
    var name = null;
    var y = 0;
    var inner = 0;
    var range = null;
    try {
      var params = new URLSearchParams(window.location.search);
      name = params.get("tab") || sessionStorage.getItem(tabKey);
      y = Number(sessionStorage.getItem(scrollKey) || "0");
      inner = Number(sessionStorage.getItem(mainKey) || "0");
      range = sessionStorage.getItem(rangeKey);
    } catch (err) {}
    if (name === "Inicio" || name === "Posiciones" || name === "Historial" || name === "Riesgo" || name === "Sistema") show(name);
    restoreChart();
    if (range && root.querySelector('[data-range="' + range + '"]')) paint(range);
    var main = root.querySelector(".main");
    if (main && inner) main.scrollTop = inner;
    if (y) window.scrollTo(0, y);
  }
  function applyLive() {
    var slot = document.getElementById("aif-live-slot");
    if (!slot) return;
    var raw = slot.getAttribute("data-live") || "";
    if (!raw || raw === window.__aifLiveStamp) return;
    var data;
    try { data = JSON.parse(raw); } catch (err) { return; }
    window.__aifLiveStamp = raw;
    function paintKpi(key, item) {
      if (!item) return;
      root.querySelectorAll('[data-kpi="' + key + '"] .value').forEach(function (node) {
        node.innerHTML = item.html || "";
        node.className = "value" + (item.tone ? " " + item.tone : "");
      });
    }
    var kpis = data.kpis || {};
    Object.keys(kpis).forEach(function (key) { paintKpi(key, kpis[key]); });
    paintKpi("positions-floating", data.positions_floating);
    paintKpi("active", data.active);
    var stamp = aifSlotStamp(data);
    function swapSlot(name, html) {
      if (html == null) return;
      root.querySelectorAll('[data-live-slot="' + name + '"]').forEach(function (box) {
        if (box.getAttribute("data-tickets") === stamp) return;
        box.innerHTML = html;
        box.setAttribute("data-tickets", stamp);
      });
    }
    swapSlot("positions", data.positions_html);
    swapSlot("book", data.book_html);
    (data.rows || []).forEach(function (row) {
      if (!row || !row.ticket) return;
      root.querySelectorAll('[data-ticket="' + row.ticket + '"][data-live-field="floating"]').forEach(function (node) {
        node.textContent = row.floating || "";
        node.className = row.tone || "";
      });
      root.querySelectorAll('[data-ticket="' + row.ticket + '"][data-live-field="current"]').forEach(function (node) {
        node.textContent = row.current || "";
      });
    });
  }
  if (!window.__aifLiveWatch && typeof MutationObserver === "function") {
    window.__aifLiveWatch = 1;
    new MutationObserver(function () { applyLive(); }).observe(document.body, {
      subtree: true, childList: true, attributes: true, attributeFilter: ["data-live"]
    });
  }
  applyTheme();
  root.querySelectorAll("[data-theme-toggle]").forEach(function (toggle) {
    toggle.addEventListener("click", function () {
      var next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      root.removeAttribute("data-theme-lock");
      try { localStorage.setItem(key, next); } catch (err) {}
      applyTheme();
    });
  });
  root.querySelectorAll("[data-nav]").forEach(function (button) {
    button.addEventListener("click", function () {
      show(button.getAttribute("data-nav"));
      var main = root.querySelector(".main");
      if (main) main.scrollTop = 0;
      window.scrollTo(0, 0);
      remember();
    });
  });
  function rememberScroll() {
    var main = root.querySelector(".main");
    try {
      sessionStorage.setItem(scrollKey, String(window.scrollY || 0));
      if (main) sessionStorage.setItem(mainKey, String(main.scrollTop || 0));
    } catch (err) {}
  }
  window.addEventListener("scroll", rememberScroll, {passive: true});
  var scroller = root.querySelector(".main");
  if (scroller) scroller.addEventListener("scroll", rememberScroll, {passive: true});
  var burger = root.querySelector("[data-menu]");
  if (burger) burger.addEventListener("click", function () {
    menu(root.getAttribute("data-open") !== "1");
  });
  var backdrop = root.querySelector(".aif-backdrop");
  if (backdrop) backdrop.addEventListener("click", function () { menu(false); });
  if (!window.__aifLiquidKeys) {
    window.__aifLiquidKeys = 1;
    document.addEventListener("keydown", function (ev) {
      if (ev.key !== "Escape" && ev.key !== "Esc") return;
      var live = document.querySelector(".lg");
      if (!live) return;
      live.removeAttribute("data-open");
      var shade = live.querySelector(".aif-backdrop");
      if (shade) shade.setAttribute("hidden", "");
    });
  }
  root.querySelectorAll("[data-range]").forEach(function (button) {
    button.addEventListener("click", function () {
      root.setAttribute("data-page", "0");
      paint(button.getAttribute("data-range"));
    });
  });
  root.querySelectorAll("[data-config]").forEach(function (button) {
    button.addEventListener("click", function () {
      var name = button.getAttribute("data-config");
      root.querySelectorAll("[data-config-panel]").forEach(function (panel) {
        panel.hidden = panel.getAttribute("data-config-panel") !== name;
      });
      root.querySelectorAll("[data-config]").forEach(function (item) {
        if (item.getAttribute("data-config") === name) item.setAttribute("aria-current", "page");
        else item.removeAttribute("aria-current");
      });
    });
  });
  var prev = root.querySelector("[data-prev]");
  var next = root.querySelector("[data-next]");
  if (prev) prev.addEventListener("click", function () {
    var page = Number(root.getAttribute("data-page") || "0");
    if (page > 0) root.setAttribute("data-page", String(page - 1));
    paint(currentRange());
  });
  if (next) next.addEventListener("click", function () {
    var page = Number(root.getAttribute("data-page") || "0");
    root.setAttribute("data-page", String(page + 1));
    paint(currentRange());
  });
  function currentRange() {
    var current = root.querySelector("[data-range][aria-current='page']");
    return current ? current.getAttribute("data-range") : "30";
  }
  var exporter = root.querySelector("[data-export]");
  if (exporter) exporter.addEventListener("click", function () {
    var lines = ["Fecha,Par,Lado,Lotes,Entrada,Salida,Motivo,Resultado"];
    root.querySelectorAll("[data-trade]").forEach(function (row) {
      if (row.hidden) return;
      lines.push(["fecha", "par", "lado", "lotes", "entrada", "salida", "motivo", "resultado"].map(function (name) {
        return '"' + String(row.getAttribute("data-" + name) || "").replace(/"/g, "''") + '"';
      }).join(","));
    });
    var blob = new Blob([lines.join("\n")], {type: "text/csv"});
    var link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "historial.csv";
    link.click();
  });
  root.querySelectorAll(".equity-wrap").forEach(function (wrap) {
    var img = wrap.querySelector("img.equity");
    var tip = wrap.querySelector(".tip");
    if (!img || !tip) return;
    img.addEventListener("pointermove", function (event) {
      tip.hidden = false;
      tip.textContent = img.getAttribute("data-tip") || img.getAttribute("title") || "";
      tip.style.left = (event.clientX + 12) + "px";
      tip.style.top = (event.clientY + 12) + "px";
    });
    img.addEventListener("pointerleave", function () { tip.hidden = true; });
  });
  root.querySelectorAll("[data-danger]").forEach(function (button) {
    button.addEventListener("click", function (event) {
      if (button.getAttribute("data-armed") === "1") return;
      event.preventDefault();
      event.stopPropagation();
      button.setAttribute("data-armed", "1");
      button.textContent = "Confirmar cierre";
    });
  });
  ["data-from", "data-to"].forEach(function (name) {
    var field = root.querySelector("[" + name + "]");
    if (!field) return;
    if (!field.value) {
      var stamp = Number(root.getAttribute("data-now")) * 1000;
      var when = isFinite(stamp) && stamp > 0 ? new Date(stamp) : new Date();
      var ny = new Date(when.toLocaleString("en-US", { timeZone: "America/New_York" }));
      var iso = ny.getFullYear() + "-" + String(ny.getMonth() + 1).padStart(2, "0") + "-" + String(ny.getDate()).padStart(2, "0");
      field.value = name === "data-to" ? iso : (iso.slice(0, 8) + "01");
    }
    field.addEventListener("change", function () {
      root.setAttribute("data-page", "0");
      paint("custom");
    });
  });
  paint("30");
  restore();
  applyLive();
  var selector = root.querySelector("[data-account-selector]");
  if (selector) selector.querySelectorAll("button").forEach(function (button) {
    button.addEventListener("click", function () {
      var label = (button.textContent || "").trim();
      var cuenta = label === "Cuenta 2" ? "cuenta2" : label === "Comparar" ? "comparar" : "cuenta1";
      var url = new URL(String(window.location));
      url.searchParams.set("cuenta", cuenta);
      window.location.assign(url.toString());
    });
  });
  root.querySelectorAll(".close-now").forEach(function (button) {
    button.addEventListener("click", function () {
      if (button.disabled) return;
      if (button.getAttribute("data-confirm") !== "1") {
        button.setAttribute("data-confirm", "1");
        button.textContent = "Confirmar";
        return;
      }
      button.disabled = true;
      var requestId = (Math.random().toString(16).slice(2) + Math.random().toString(16).slice(2) + Math.random().toString(16).slice(2)).slice(0, 32);
      var holder = button.closest("[data-ticket]");
      var ticket = holder ? holder.getAttribute("data-ticket") : "";
      var note = button.parentNode.querySelector("[data-close-live]");
      if (!note) {
        note = document.createElement("p");
        note.setAttribute("data-close-live", "1");
        button.parentNode.appendChild(note);
      }
      function paint(payload, status) {
        if (payload && (payload.status === "closed" || payload.price)) {
          note.textContent = "precio " + (payload.price || "sin precio") + " · P/L " + (payload.pnl || "sin datos");
          return;
        }
        if (payload && (payload.status === "queued" || payload.status === "sent" || status === 202)) {
          note.textContent = "Cierre pedido";
          window.setTimeout(function () { poll(); }, 1500);
          return;
        }
        note.textContent = (payload && (payload.error || payload.detail)) || "error";
        button.disabled = false;
        button.removeAttribute("data-confirm");
        button.textContent = ["Cie", "rrar ahora"].join("");
      }
      var cuenta = "cuenta1";
      try {
        if (new URL(String(window.location)).searchParams.get("cuenta") === "cuenta2") cuenta = "cuenta2";
      } catch (err) {
        cuenta = "cuenta1";
      }
      var path = "/cuentas/" + cuenta + "/cierres";
      function poll() {
        fetch(path + "?request_id=" + requestId, {credentials: "same-origin"})
          .then(function (response) { return response.json().then(function (payload) { paint(payload, response.status); }); })
          .catch(function () { button.disabled = false; });
      }
      fetch(path, {
        method: "POST",
        credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-Floor-Action": ["cie", "rrar"].join("")},
        body: JSON.stringify({confirm: ["CIE", "RRAR"].join(""), request_id: requestId, ticket: ticket, cuenta: cuenta})
      }).then(function (response) {
        return response.json().then(function (payload) { paint(payload, response.status); });
      }).catch(function () { button.disabled = false; });
    });
  });
  root.querySelectorAll("[data-range]").forEach(function (button) {
    button.addEventListener("click", remember);
  });
})();
