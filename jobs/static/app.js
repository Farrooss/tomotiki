/* tomotiki jobs: filters, search, saved jobs and the light/dark switch. No tracking, no cookies.
   The page is complete without this script; with it, the home page filters every job in index.json
   and keeps the filters in the address so a search can be shared or bookmarked. */
(function () {
  "use strict";
  var root = document.querySelector('link[rel="icon"]').getAttribute("href").replace(/favicon\.svg.*$/, "");
  var SAVED_KEY = "tj-saved";

  // ---------- light / dark ----------
  var modeBtn = document.querySelector(".mode");
  if (modeBtn) modeBtn.addEventListener("click", function () {
    var r = document.documentElement, cur = r.dataset.theme ||
      (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
    var next = cur === "light" ? "dark" : "light";
    r.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch (e) {}
  });

  // ---------- saved jobs (this browser only) ----------
  function loadSaved() { try { return JSON.parse(localStorage.getItem(SAVED_KEY) || "{}"); } catch (e) { return {}; } }
  function storeSaved(s) { try { localStorage.setItem(SAVED_KEY, JSON.stringify(s)); } catch (e) {} paintSavedCount(); }
  function paintSavedCount() {
    var n = Object.keys(loadSaved()).length, el = document.querySelector(".saved-n");
    if (!el) return;
    el.textContent = n; el.hidden = !n;
  }
  function jobInfo(btn) {
    var li = btn.closest("[data-slug]");
    if (!li) return null;
    var t = li.querySelector(".job-title a, h1"), co = li.querySelector(".co, .jd-co a");
    return { slug: li.dataset.slug, title: t ? t.textContent.trim() : li.dataset.slug, company: co ? co.textContent.trim() : "" };
  }
  function paintSaveButtons(scope) {
    var s = loadSaved();
    (scope || document).querySelectorAll(".save").forEach(function (b) {
      var info = jobInfo(b); if (!info) return;
      var on = !!s[info.slug];
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.textContent = b.classList.contains("btn") ? (on ? "★ Saved" : "☆ Save") : (on ? "★" : "☆");
    });
  }
  document.addEventListener("click", function (e) {
    var b = e.target.closest(".save"); if (!b) return;
    var info = jobInfo(b); if (!info) return;
    var s = loadSaved();
    if (s[info.slug]) delete s[info.slug]; else s[info.slug] = { t: info.title, c: info.company, at: Date.now() };
    storeSaved(s); paintSaveButtons();
  });
  paintSavedCount(); paintSaveButtons();

  var savedList = document.getElementById("saved-list");
  if (savedList) {
    var s = loadSaved(), keys = Object.keys(s).sort(function (a, b) { return s[b].at - s[a].at; });
    document.getElementById("saved-empty").hidden = keys.length > 0;
    savedList.innerHTML = keys.map(function (k) {
      return '<li class="job" data-slug="' + esc(k) + '"><div class="job-main"><h3 class="job-title"><a href="' + root + "jobs/" + esc(k) + '/">' +
        esc(s[k].t) + '</a></h3><p class="job-meta"><span class="co">' + esc(s[k].c) + '</span></p></div><div class="job-side"><button class="save" type="button" aria-pressed="true" aria-label="Remove from saved">★</button></div></li>';
    }).join("");
  }

  // ---------- company finder ----------
  var cf = document.getElementById("co-filter");
  if (cf) cf.addEventListener("input", function () {
    var q = cf.value.trim().toLowerCase();
    document.querySelectorAll("#co-list li").forEach(function (li) { li.hidden = q && li.dataset.name.indexOf(q) < 0; });
  });

  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }

  // ---------- home page filters ----------
  var form = document.getElementById("filters"), list = document.getElementById("jobs");
  if (!form || !list) return;
  var q = document.getElementById("q"), count = document.getElementById("count"), more = document.getElementById("more");
  var rss = document.getElementById("rss");
  var data = null, F = null, shown = 0, matches = [], PAGE = 50;
  var catSlug = {};
  document.querySelectorAll("#f-cat option").forEach(function (o) { if (o.value) catSlug[o.value] = o.value.toLowerCase().replace(/&/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, ""); });

  function params() {
    var p = new URLSearchParams(location.search);
    return {
      q: (p.get("q") || "").trim(), cat: p.get("cat") || "", loc: p.get("loc") || "", sen: p.get("sen") || "",
      type: p.get("type") || "", days: p.get("days") || "", co: p.get("co") || "", pay: p.get("pay") === "1",
      sort: p.get("sort") || "", wp: p.getAll("wp").concat((p.get("wp") || "").split(",")).filter(Boolean)
    };
  }
  function fillForm(p) {
    q.value = p.q;
    ["cat", "loc", "sen", "type", "days", "co", "sort"].forEach(function (k) { var el = form.elements[k]; if (el) el.value = p[k]; });
    form.querySelectorAll('input[name="wp"]').forEach(function (c) { c.checked = p.wp.indexOf(c.value) > -1; });
    form.elements.pay.checked = p.pay;
  }
  function readForm() {
    var p = new URLSearchParams();
    if (q.value.trim()) p.set("q", q.value.trim());
    ["cat", "loc", "sen", "type", "days", "co", "sort"].forEach(function (k) { var v = form.elements[k].value; if (v) p.set(k, v); });
    form.querySelectorAll('input[name="wp"]:checked').forEach(function (c) { p.append("wp", c.value); });
    if (form.elements.pay.checked) p.set("pay", "1");
    return p;
  }
  function apply(push) {
    var p = readForm(), qs = p.toString();
    if (push) history.replaceState(null, "", qs ? "?" + qs : location.pathname);
    if (!data) { load(); return; }
    var P = params();
    var words = P.q.toLowerCase().split(/\s+/).filter(Boolean);
    var cutoff = P.days ? new Date(Date.now() - (+P.days) * 864e5).toISOString().slice(0, 10) : "";
    matches = data.jobs.filter(function (r) {
      if (P.cat && r[F.category] !== P.cat) return false;
      if (P.loc && r[F.countries].indexOf(P.loc) < 0 && r[F.regions].indexOf(P.loc) < 0) return false;
      if (P.wp.length && P.wp.indexOf(r[F.workplace]) < 0) return false;
      if (P.sen && r[F.seniority] !== P.sen) return false;
      if (P.type && r[F.type] !== P.type) return false;
      if (P.co && r[F.company_id] !== P.co) return false;
      if (P.pay && !r[F.salary]) return false;
      if (cutoff && r[F.posted] < cutoff) return false;
      if (words.length) {
        var hay = (r[F.title] + " " + r[F.company] + " " + r[F.location] + " " + r[F.countries].join(" ") + " " +
          r[F.category] + " " + r[F.tags].join(" ") + " " + r[F.workplace]).toLowerCase();
        for (var i = 0; i < words.length; i++) if (hay.indexOf(words[i]) < 0) return false;
      }
      return true;
    });
    if (P.sort === "pay") matches.sort(function (a, b) { return b[F.pay_usd] - a[F.pay_usd]; });
    else if (P.sort === "company") matches.sort(function (a, b) { return a[F.company].localeCompare(b[F.company]) || (a[F.posted] < b[F.posted] ? 1 : -1); });
    else matches.sort(function (a, b) { return (b[F.featured] - a[F.featured]) || (a[F.posted] < b[F.posted] ? 1 : a[F.posted] > b[F.posted] ? -1 : 0); });
    shown = 0; list.innerHTML = ""; page();
    var filtered = !!qs;
    count.innerHTML = "<b>" + matches.length.toLocaleString() + "</b> " + (matches.length === 1 ? "job" : "jobs") +
      (filtered ? " match" + (matches.length === 1 ? "es" : "") : "") + ", " + (P.sort === "pay" ? "highest pay first" : P.sort === "company" ? "by company" : "newest first");
    // The best ready-made feed for these filters.
    var feed = "feed.xml";
    if (P.co) feed = "companies/" + P.co + "/feed.xml";
    else if (P.cat && catSlug[P.cat]) feed = "categories/" + catSlug[P.cat] + "/feed.xml";
    else if (P.wp.length === 1 && P.wp[0] === "remote") feed = "remote/feed.xml";
    rss.href = feed;
  }
  function ago(d) {
    if (!d) return "";
    var days = Math.floor((Date.now() - new Date(d + "T12:00:00Z")) / 864e5);
    if (days < 1) return "today"; if (days < 30) return days + (days === 1 ? " day ago" : " days ago");
    var m = Math.floor(days / 30); return m < 12 ? m + (m === 1 ? " month ago" : " months ago") : "over a year ago";
  }
  function hue(s) { var h = 0; for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) % 360; return h; }
  function initials(s) { var w = s.match(/[A-Za-z0-9]+/g) || ["?"]; return (w[0][0] + (w[1] ? w[1][0] : (w[0][1] || ""))).toUpperCase(); }
  var WP = { remote: "Remote", hybrid: "Hybrid", onsite: "On-site" };
  function rowHtml(r) {
    var tags = '<span class="tag cat">' + esc(r[F.category]) + "</span>" +
      (r[F.seniority] !== "Mid" ? '<span class="tag">' + esc(r[F.seniority]) + "</span>" : "") +
      (r[F.type] !== "Full-time" ? '<span class="tag">' + esc(r[F.type]) + "</span>" : "") +
      r[F.tags].slice(0, 4).map(function (t) { return '<span class="tag">' + esc(t) + "</span>"; }).join("");
    return '<li class="job' + (r[F.featured] ? " featured" : "") + '" data-slug="' + esc(r[F.slug]) + '">' +
      (r[F.logo] ? '<img class="badge logo" src="' + root + "logos/" + esc(r[F.logo]) + '" alt="" width="44" height="44" loading="lazy" decoding="async">'
        : '<span class="badge" style="--h:' + hue(r[F.company]) + '" aria-hidden="true">' + esc(initials(r[F.company])) + "</span>") +
      '<div class="job-main"><h3 class="job-title"><a href="jobs/' + esc(r[F.slug]) + '/">' + esc(r[F.title]) + "</a>" +
      (r[F.featured] ? ' <span class="pill feat">Featured</span>' : r[F["new"]] ? ' <span class="pill new">New</span>' : "") + "</h3>" +
      '<p class="job-meta"><a class="co" href="companies/' + esc(r[F.company_id]) + '/">' + esc(r[F.company]) + "</a>" +
      (r[F.location] ? '<span class="loc">' + esc(r[F.location]) + "</span>" : "") +
      '<span class="wp wp-' + r[F.workplace] + '">' + WP[r[F.workplace]] + "</span>" +
      (r[F.salary] ? '<span class="pay">' + esc(r[F.salary]) + "</span>" : "") + "</p>" +
      '<p class="job-tags">' + tags + "</p></div>" +
      '<div class="job-side"><time datetime="' + esc(r[F.posted]) + '">' + ago(r[F.posted]) + '</time><button class="save" type="button" aria-pressed="false" aria-label="Save this job" title="Save">☆</button></div></li>';
  }
  function page() {
    var next = matches.slice(shown, shown + PAGE);
    list.insertAdjacentHTML("beforeend", next.map(rowHtml).join(""));
    shown += next.length;
    paintSaveButtons(list);
    if (!matches.length) list.innerHTML = '<li class="empty">No jobs match these filters. Try fewer filters or <a href="./">see all jobs</a>.</li>';
    more.hidden = shown >= matches.length;
    more.textContent = "Show more (" + (matches.length - shown).toLocaleString() + " left)";
  }
  function load() {
    if (load.busy) return; load.busy = true;
    fetch(root + "index.json").then(function (r) { return r.json(); }).then(function (d) {
      data = d; F = {}; d.fields.forEach(function (f, i) { F[f] = i; });
      apply(false);
    }).catch(function () { load.busy = false; });
  }
  more.removeAttribute("href");
  more.setAttribute("role", "button"); more.tabIndex = 0;
  more.addEventListener("click", function (e) { e.preventDefault(); if (data) page(); else load(); });
  form.addEventListener("change", function () { apply(true); });
  form.addEventListener("submit", function (e) { e.preventDefault(); apply(true); });
  form.addEventListener("reset", function () { setTimeout(function () { q.value = ""; apply(true); }, 0); });
  var t; q.addEventListener("input", function () { clearTimeout(t); t = setTimeout(function () { apply(true); }, 180); });
  q.form.addEventListener("submit", function (e) { e.preventDefault(); apply(true); list.scrollIntoView({ behavior: "smooth" }); });
  fillForm(params());
  load();
})();
