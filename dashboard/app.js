/* finops-framework dashboard (design document 14.4).
 * Reads data.json (written by finops-reporter) from this origin with no
 * caching and draws the plan's five charts: spend trend, waste by category,
 * cumulative savings, recovery rate and anomaly history. Every chart has a
 * table view, so no value is reachable only through a tooltip or colour. */
(function () {
  "use strict";

  var usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 2 });
  function money(v) { return v === null || v === undefined ? "n/a" : usd.format(Number(v)); }
  function pct(v) { return v === null || v === undefined ? "n/a" : Number(v).toFixed(1) + "%"; }
  function el(id) { return document.getElementById(id); }
  function text(id, value) { el(id).textContent = value; }

  function css(name) {
    return getComputedStyle(document.querySelector(".viz-root")).getPropertyValue(name).trim();
  }
  function wash(hex) {                       // the series hue at ~10% opacity
    var n = parseInt(hex.slice(1), 16);
    return "rgba(" + (n >> 16) + "," + ((n >> 8) & 255) + "," + (n & 255) + ",0.10)";
  }

  function table(id, head, rows, numeric) {
    var t = el(id);
    t.textContent = "";
    var thead = t.createTHead().insertRow();
    head.forEach(function (h, i) {
      var th = document.createElement("th");
      th.textContent = h;
      if (numeric[i]) th.className = "num";
      thead.appendChild(th);
    });
    var body = t.createTBody();
    rows.forEach(function (r) {
      var tr = body.insertRow();
      r.forEach(function (cell, i) {
        var td = tr.insertCell();
        td.textContent = cell;
        if (numeric[i]) td.className = "num";
      });
    });
  }

  function chartDefaults() {
    Chart.defaults.font.family = 'system-ui, -apple-system, "Segoe UI", sans-serif';
    Chart.defaults.font.size = 12;
    Chart.defaults.color = css("--text-secondary");
    Chart.defaults.borderColor = css("--grid");
    Chart.defaults.maintainAspectRatio = false;
    Chart.defaults.animation = false;
    Chart.defaults.plugins.tooltip.callbacks.label = function (ctx) {
      var v = ctx.parsed.x !== undefined && ctx.chart.options.indexAxis === "y" ? ctx.parsed.x : ctx.parsed.y;
      return (ctx.dataset.label ? ctx.dataset.label + ": " : "") + money(v);
    };
  }

  function axes(indexAxis) {
    var value = { beginAtZero: true, grid: { color: css("--grid") }, border: { color: css("--axis") },
                  ticks: { maxRotation: 0, maxTicksLimit: 6, callback: function (v) { return money(v); } } };
    var category = { grid: { display: false }, border: { color: css("--axis") },
                     ticks: indexAxis === "y" ? {} : { maxRotation: 0, autoSkip: true, maxTicksLimit: 7 } };
    return indexAxis === "y" ? { x: value, y: category } : { x: category, y: value };
  }

  function bar(color, label, data) {
    return { label: label, data: data, backgroundColor: color, maxBarThickness: 24,
             borderRadius: 4, borderSkipped: "start", categoryPercentage: 0.8, barPercentage: 0.9 };
  }

  function line(color, label, data, stepped) {
    return { label: label, data: data, borderColor: color, backgroundColor: wash(color), fill: "origin",
             borderWidth: 2, borderJoinStyle: "round", borderCapStyle: "round", stepped: stepped || false,
             pointRadius: data.length <= 31 ? 4 : 0, pointHoverRadius: 5, pointBackgroundColor: color,
             pointBorderColor: css("--surface-1"), pointBorderWidth: 2, pointHitRadius: 12 };
  }

  // ------------------------------------------------------------------ parts --

  function header(d) {
    text("meta", "Report generated " + d.generated_at + " (run " + d.run_id + "). Figures are estimates from the static price table dated " + d.price_table_date + ".");
    var chips = el("chips");
    [["Mode", d.mode], ["Safety profile", d.safety_profile], ["Profile", d.profile],
     ["AllowAutoDestructive", String(d.allow_auto_destructive)]].forEach(function (p) {
      var li = document.createElement("li");
      var b = document.createElement("b");
      b.textContent = p[1];
      li.appendChild(document.createTextNode(p[0] + ": "));
      li.appendChild(b);
      chips.appendChild(li);
    });
  }

  function kpis(d) {
    text("k-spend", money(d.spend.last_30_days_usd));
    text("k-spend-sub", "Last 7 days " + money(d.spend.last_7_days_usd) + ", usage before credits");
    text("k-open", money(d.open.monthly_usd));
    text("k-open-sub", d.open.count + " finding(s), per month");
    text("k-saved", money(d.removed.monthly_usd));
    text("k-saved-sub", d.removed.count + " finding(s) removed, per month");
    text("k-rate", d.recovery.available ? pct(d.recovery.rate_pct) : "n/a");
    text("k-rate-sub", d.recovery.available ? "of a " + money(d.recovery.estate_monthly_usd) + " scenario estate" : d.recovery.reason);
  }

  function spend(d) {
    var s = d.spend;
    text("spend-sub", "All services, USD per day, " + s.dates[0] + " to " + s.dates[s.dates.length - 1] + " (Cost Explorer, usage only, before credits)");
    var c = el("c-spend");
    c.setAttribute("aria-label", "Line chart of daily spend over " + s.dates.length + " days, total " + money(s.period_total_usd) + ". Table view below.");
    new Chart(c, { type: "line", data: { labels: s.dates, datasets: [line(css("--series-1"), "Spend", s.daily_total)] },
      options: { scales: axes("x"), interaction: { mode: "index", intersect: false },
                 plugins: { legend: { display: false } } } });
    table("t-spend", ["Date", "Spend"], s.dates.map(function (day, i) { return [day, money(s.daily_total[i])]; }).reverse(), [false, true]);

    var svc = s.services.filter(function (x) { return x.total_usd > 0 || x.name !== "Other"; });
    text("services-sub", "USD over the " + s.dates.length + " days, largest first; services past the top 8 are grouped as Other");
    var c2 = el("c-services");
    c2.setAttribute("aria-label", "Bar chart of spend by service. Table view below.");
    new Chart(c2, { type: "bar",
      data: { labels: svc.map(function (x) { return x.name; }), datasets: [bar(css("--series-1"), "Spend", svc.map(function (x) { return x.total_usd; }))] },
      options: { indexAxis: "y", scales: axes("y"), plugins: { legend: { display: false } } } });
    table("t-services", ["Service", "Spend"], s.services.map(function (x) { return [x.name, money(x.total_usd)]; }), [false, true]);
  }

  function waste(d) {
    var rows = d.waste_by_category;
    var c = el("c-waste");
    c.setAttribute("aria-label", "Grouped bar chart of open, removed and excluded waste by category, USD per month. Table view below.");
    new Chart(c, { type: "bar",
      data: { labels: rows.map(function (r) { return r.waste_type; }), datasets: [
        bar(css("--series-1"), "Open", rows.map(function (r) { return r.open_monthly_usd; })),
        bar(css("--series-2"), "Removed", rows.map(function (r) { return r.removed_monthly_usd; })),
        bar(css("--series-3"), "Excluded (history)", rows.map(function (r) { return r.excluded_monthly_usd; }))] },
      options: { indexAxis: "y", scales: axes("y"),
                 plugins: { legend: { position: "top", align: "start", labels: { boxWidth: 10, boxHeight: 10, useBorderRadius: true, borderRadius: 2 } } } } });
    table("t-waste", ["Waste type", "Open", "Open USD/mo", "Removed", "Removed USD/mo", "Excluded", "Excluded USD/mo"],
      rows.map(function (r) { return [r.waste_type, r.open_count, money(r.open_monthly_usd), r.removed_count, money(r.removed_monthly_usd), r.excluded_count, money(r.excluded_monthly_usd)]; }),
      [false, true, true, true, true, true, true]);
  }

  function savings(d) {
    var s = d.savings;
    if (!s.dates.length) {
      el("c-savings").parentNode.hidden = true;
      el("savings-empty").hidden = false;
    } else {
      var c = el("c-savings");
      c.setAttribute("aria-label", "Stepped line chart of cumulative estimated saving, reaching " + money(s.total_monthly_usd) + " per month. Table view below.");
      new Chart(c, { type: "line", data: { labels: s.dates, datasets: [line(css("--series-1"), "Cumulative saving", s.cumulative_monthly_usd, "after")] },
        options: { scales: axes("x"), interaction: { mode: "index", intersect: false }, plugins: { legend: { display: false } } } });
    }
    table("t-savings", ["Date", "Cumulative USD per month"], s.dates.map(function (day, i) { return [day, money(s.cumulative_monthly_usd[i])]; }), [false, true]);
  }

  function meter(label, value, cls) {
    var wrap = document.createElement("div");
    wrap.className = "meter";
    var row = document.createElement("div");
    row.className = "row";
    var name = document.createElement("span");
    name.textContent = label;
    var fig = document.createElement("b");
    fig.textContent = pct(value);
    row.appendChild(name);
    row.appendChild(fig);
    var track = document.createElement("div");
    track.className = "track";
    track.setAttribute("role", "meter");
    track.setAttribute("aria-label", label);
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    track.setAttribute("aria-valuenow", String(Math.max(0, Math.min(100, value))));
    var fill = document.createElement("div");
    fill.className = "fill" + (cls ? " " + cls : "");
    fill.style.width = Math.max(0, Math.min(100, value)) + "%";
    track.appendChild(fill);
    wrap.appendChild(row);
    wrap.appendChild(track);
    return wrap;
  }

  function recovery(d) {
    var r = d.recovery, box = el("recovery");
    box.textContent = "";
    if (!r.available) {
      var big = document.createElement("p");
      big.className = "big";
      big.textContent = "n/a";
      var why = document.createElement("p");
      why.className = "empty";
      why.textContent = "Not available: " + r.reason + ". The rate appears after a scenario session records its estate under costs/estate/.";
      box.appendChild(big);
      box.appendChild(why);
      return;
    }
    var big2 = document.createElement("p");
    big2.className = "big";
    big2.textContent = pct(r.rate_pct);
    box.appendChild(big2);
    box.appendChild(meter("Removed: " + money(r.removed_monthly_usd) + " of " + money(r.estate_monthly_usd) + " per month", r.rate_pct));
    box.appendChild(meter("Detected but not removed (alert-only, open, excluded): " + money(r.not_removed_monthly_usd), r.not_removed_pct, "second"));
    var note = document.createElement("p");
    note.className = "empty";
    note.textContent = "Scenario estate recorded " + r.estate_created_at + ". A scenario estate built mostly from waste gives a far higher rate than a real account would.";
    box.appendChild(note);
  }

  function anomalies(d) {
    var a = d.anomalies, items = a.items;
    text("anomalies-sub", "Distinct anomalies from Cost Anomaly Detection by start date, largest impact in USD" +
      (a.samples_excluded ? "; " + a.samples_excluded + " test sample record(s) left out" : "") +
      (a.unparsed ? "; " + a.unparsed + " unreadable message(s)" : "") +
      (a.truncated ? "; only the newest records were read" : ""));
    if (!items.length) {
      el("c-anomalies").parentNode.hidden = true;
      el("anomalies-empty").hidden = false;
    } else {
      var c = el("c-anomalies");
      c.setAttribute("aria-label", "Column chart of " + items.length + " cost anomalies by start date. Table view below.");
      new Chart(c, { type: "bar",
        data: { labels: items.map(function (x) { return (x.start || "?").slice(0, 10) + " " + (x.service || ""); }),
                datasets: [bar(css("--series-1"), "Impact", items.map(function (x) { return x.impact_usd === null ? 0 : x.impact_usd; }))] },
        options: { scales: axes("x"), plugins: { legend: { display: false } } } });
    }
    table("t-anomalies", ["Start", "Service", "Region", "Impact", "Alerts", "Last alert"],
      items.map(function (x) { return [(x.start || "?").slice(0, 10), x.service || "", x.region || "", money(x.impact_usd), x.alerts, x.last_alert || ""]; }),
      [false, false, false, true, true, false]);
  }

  function footer(d) {
    text("counts", "Records by status: " + Object.keys(d.counts).map(function (k) { return k + " " + d.counts[k]; }).join(", ") +
      ". Excluded findings are kept as history (finops-exclude=true).");
    text("notes", "Spend: " + d.spend.source + ". A removed untagged finding is not raised again if its CostCenter tag is removed later. Raw Cost Explorer response: " + d.costs_key + ".");
  }

  function render(d) {
    chartDefaults();
    header(d);
    kpis(d);
    spend(d);
    waste(d);
    savings(d);
    recovery(d);
    anomalies(d);
    footer(d);
    el("content").hidden = false;
  }

  function missing() {
    text("meta", "No report available yet.");
    el("missing").hidden = false;
  }

  fetch("data.json", { cache: "no-store" })
    .then(function (resp) { if (!resp.ok) { throw new Error("HTTP " + resp.status); } return resp.json(); })
    .then(render)
    .catch(function (err) { if (window.console) { console.warn("data.json:", err); } missing(); });
})();
