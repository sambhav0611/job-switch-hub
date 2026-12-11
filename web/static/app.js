(() => {
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];

  // theme
  const root = document.documentElement;
  root.dataset.theme = localStorage.theme || "light";
  $("#theme")?.addEventListener("click", () => { root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark"; localStorage.theme = root.dataset.theme; });

  // toast
  window.toast = (msg, kind = "", action) => {
    const t = document.createElement("div"); t.className = "toast " + kind; t.innerHTML = `<span>${msg}</span>`;
    if (action) { const b = document.createElement("button"); b.className = "ghost sm"; b.textContent = action.label; b.onclick = () => { action.fn(); close(); }; t.append(b); }
    $("#toasts").append(t);
    const close = () => { t.classList.add("out"); setTimeout(() => t.remove(), 300); };
    setTimeout(close, action ? 7000 : 3800);
  };
  const flash = new URLSearchParams(location.search).get("msg");
  if (flash) { toast(flash, /wrong|required|unknown/i.test(flash) ? "err" : "ok"); history.replaceState(null, "", location.pathname); }

  // ripple + loading state
  document.addEventListener("click", e => {
    const b = e.target.closest("button,.btn"); if (!b) return;
    const r = b.getBoundingClientRect(), d = Math.max(r.width, r.height), s = document.createElement("span");
    s.className = "ripple"; s.style.cssText = `width:${d}px;height:${d}px;left:${e.clientX - r.left - d / 2}px;top:${e.clientY - r.top - d / 2}px`;
    b.append(s); setTimeout(() => s.remove(), 600);
  });
  document.addEventListener("submit", e => {
    const f = e.target; if (f.dataset.ajax !== undefined) return;
    const b = e.submitter || $("button:not(.ghost)", f); b?.classList.add("loading");
  });

  // avatars
  $$("[data-avatar]").forEach(el => {
    const n = el.dataset.avatar || "?"; let h = 0; for (const c of n) h = (h * 31 + c.charCodeAt(0)) % 360;
    el.style.background = `linear-gradient(135deg,hsl(${h} 75% 55%),hsl(${(h + 40) % 360} 75% 45%))`; el.textContent = n.trim()[0]?.toUpperCase() || "?";
  });

  // count-up + bars + rings
  $$("[data-count]").forEach(el => {
    const to = +el.dataset.count, t0 = performance.now();
    const step = t => { const p = Math.min(1, (t - t0) / 800); el.textContent = Math.round(to * (1 - Math.pow(1 - p, 3))); if (p < 1) requestAnimationFrame(step); };
    requestAnimationFrame(step);
  });
  requestAnimationFrame(() => $$(".bar i[data-w]").forEach(i => i.style.width = i.dataset.w + "%"));

  // relative heartbeat times (sheet times are IST)
  $$("[data-ts]").forEach(el => {
    const raw = el.dataset.ts; const dot = el.previousElementSibling;
    if (!raw || raw === "never") { el.textContent = "never"; dot?.classList.add("r"); return; }
    const mins = (Date.now() - new Date(raw.replace(" ", "T") + "+05:30")) / 60000, lim = +el.dataset.warn || 30;
    el.textContent = mins < 1 ? "just now" : mins < 60 ? `${Math.round(mins)} min ago` : mins < 1440 ? `${Math.round(mins / 60)} h ago` : `${Math.round(mins / 1440)} d ago`;
    dot?.classList.add(mins < lim ? "g" : mins < lim * 6 ? "a" : "r");
  });

  // selection counter + select all (dock)
  const count = () => {
    const n = $$("input[data-pick]:checked").length;
    $$("[data-picked]").forEach(el => el.textContent = n);
    $$("[data-needs-pick]").forEach(el => el.disabled = n === 0);
  };
  document.addEventListener("change", e => { if (e.target.matches("input[data-pick]")) count(); if (e.target.matches("[data-all]")) { $$("input[data-pick]").forEach(c => c.checked = e.target.checked); count(); } });
  count();

  // expandable drafts
  $$("[data-toggle]").forEach(b => b.addEventListener("click", () => b.closest(".card").classList.toggle("open")));

  // keyboard: / focuses search
  addEventListener("keydown", e => { if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) { const s = $("#q"); if (s) { e.preventDefault(); s.focus(); } } });

  // ajax job actions with undo
  const post = (url, data) => fetch(url, { method: "POST", body: new URLSearchParams(data), headers: { "x-fetch": "1" } }).then(r => { if (!r.ok) throw 0; return r.json(); });
  document.addEventListener("submit", async e => {
    const f = e.target; if (f.dataset.ajax === undefined) return;
    e.preventDefault();
    const card = f.closest(".card"), view = document.body.dataset.view;
    const data = Object.fromEntries(new FormData(f)); if (e.submitter?.name) data[e.submitter.name] = e.submitter.value;
    e.submitter?.classList.add("loading");
    try {
      if (f.action.endsWith("/jobs/note")) { await post(f.action, data); toast("Note saved", "ok"); e.submitter?.classList.remove("loading"); return; }
      const prev = card.dataset.status, r = await post(f.action, data);
      const label = { APPLIED: "marked as Applied 🎉", SKIPPED: "skipped", HIGH: "moved to New", LOW: "moved to Low" }[r.status];
      toast(`${card.dataset.title} ${label}`, "ok", { label: "Undo", fn: async () => { await post(f.action, { jobId: data.jobId, to: prev }); location.reload(); } });
      if (view !== "all") {
        card.classList.add("leaving");
        $$(".seg a").forEach(a => { const v = a.dataset.v, em = $("em", a), m = { HIGH: "new", APPLIED: "applied", SKIPPED: "skipped", LOW: "low" };
          if (v === m[prev]) em.textContent = Math.max(0, +em.textContent - 1); if (v === m[r.status]) em.textContent = +em.textContent + 1; });
        setTimeout(() => card.remove(), 500);
      } else setTimeout(() => location.reload(), 700);
    } catch { toast("Something went wrong, try again", "err"); e.submitter?.classList.remove("loading"); }
  });

  // Today: "No mail needed" removes the card at once (no need to create drafts)
  document.addEventListener("click", async e => {
    const btn = e.target.closest("button[data-nomail]"); if (!btn) return;
    e.preventDefault();
    const card = btn.closest(".card"), jobId = btn.dataset.nomail;
    btn.classList.add("loading");
    try {
      await post("/jobs/nomail", { jobId });
      card.querySelectorAll("input[data-pick]").forEach(c => c.checked = false); count();
      card.classList.add("leaving");
      toast(`${card.dataset.title || "Job"}: no mail needed`, "ok", { label: "Undo", fn: async () => { await post("/jobs/nomail", { jobId, undo: "1" }); location.reload(); } });
      setTimeout(() => card.remove(), 500);
    } catch { btn.classList.remove("loading"); toast("Something went wrong, try again", "err"); }
  });

  // login shake
  if (/wrong/i.test(flash || "")) $(".box")?.classList.add("shake");
})();
