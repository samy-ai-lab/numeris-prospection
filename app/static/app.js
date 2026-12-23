/* Numeris Prospection : petits comportements communs (sans dépendance). */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));

  /* ---------- message de confirmation (et confettis quand c'est une victoire) */
  const toast = $(".toast");
  if (toast) {
    setTimeout(() => toast.classList.add("out"), 4200);
    toast.addEventListener("click", () => toast.classList.add("out"));
    if (toast.dataset.celebrate === "1") confetti();
  }

  function confetti() {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const cv = document.createElement("canvas");
    cv.className = "confetti";
    document.body.appendChild(cv);
    const ctx = cv.getContext("2d");
    const W = (cv.width = innerWidth * devicePixelRatio), H = (cv.height = innerHeight * devicePixelRatio);
    const colors = ["#0025AA", "#AA3C00", "#86AA00", "#00AA9D", "#6D00AA", "#ffb020"];
    const bits = Array.from({ length: 140 }, () => ({
      x: W / 2 + (Math.random() - 0.5) * W * 0.3, y: H * 0.35, r: (4 + Math.random() * 5) * devicePixelRatio,
      vx: (Math.random() - 0.5) * 22 * devicePixelRatio, vy: (-10 - Math.random() * 16) * devicePixelRatio,
      a: Math.random() * 6, va: (Math.random() - 0.5) * 0.4, c: colors[(Math.random() * colors.length) | 0],
    }));
    let frames = 0;
    (function draw() {
      ctx.clearRect(0, 0, W, H);
      bits.forEach((b) => {
        b.vy += 0.55 * devicePixelRatio; b.vx *= 0.985; b.x += b.vx; b.y += b.vy; b.a += b.va;
        ctx.save(); ctx.translate(b.x, b.y); ctx.rotate(b.a); ctx.fillStyle = b.c;
        ctx.fillRect(-b.r, -b.r / 2, b.r * 2, b.r); ctx.restore();
      });
      if (++frames < 160) requestAnimationFrame(draw); else cv.remove();
    })();
  }
  window.confetti = confetti;

  /* ---------- raccourcis de date : <button data-set="#champ" data-value="2026-12-24T10:00"> */
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-set]");
    if (!b) return;
    e.preventDefault();
    const field = $(b.dataset.set);
    if (!field) return;
    field.value = b.dataset.value;
    $$(`[data-set="${b.dataset.set}"]`).forEach((x) => x.classList.toggle("on", x === b));
    field.dispatchEvent(new Event("change"));
  });

  /* ---------- champs qui dépendent du résultat d'appel : data-show-for="rappeler injoignable" */
  $$("form[data-result-form]").forEach((form) => {
    const sync = () => {
      const r = (form.querySelector("input[name=result]:checked") || {}).value || "";
      $$("[data-show-for]", form).forEach((el) => {
        const on = el.dataset.showFor.split(" ").includes(r);
        el.hidden = !on;
        $$("select[data-required], input[data-required]", el).forEach((i) => (i.required = on));
      });
      const btn = form.querySelector("[data-submit-label]");
      if (btn) {
        const labels = JSON.parse(btn.dataset.submitLabel);
        btn.querySelector("span").textContent = labels[r] || labels[""];
      }
      form.classList.toggle("has-result", !!r);
    };
    form.addEventListener("change", sync);
    sync();
  });

  /* ---------- chrono d'appel */
  const box = $("#timer-box");
  if (box) {
    let t0 = null, tick = null, elapsed = 0;
    const out = $("#timer"), dur = $("#duration_s"), btn = $("#timer-btn");
    const fmt = (s) => String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
    const start = () => {
      if (tick) return;
      t0 = Date.now() - elapsed * 1000;
      box.classList.add("running");
      tick = setInterval(() => {
        elapsed = Math.round((Date.now() - t0) / 1000);
        out.textContent = fmt(elapsed);
        if (dur) dur.value = elapsed;
      }, 1000);
    };
    const stop = () => { clearInterval(tick); tick = null; box.classList.remove("running"); };
    btn && btn.addEventListener("click", () => (tick ? stop() : start()));
    $$("[data-start-timer]").forEach((a) => a.addEventListener("click", start));
    window.stopTimer = stop;
  }

  /* ---------- copier un texte */
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-copy]");
    if (!b || !navigator.clipboard) return;
    const src = $(b.dataset.copy);
    navigator.clipboard.writeText(src.value || src.innerText).then(() => {
      const old = b.innerHTML; b.textContent = "Copié"; setTimeout(() => (b.innerHTML = old), 1500);
    });
  });

  /* ---------- raccourcis clavier : data-key="g" sur un bouton */
  const keyed = $$("[data-key]");
  if (keyed.length) {
    document.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey || /input|textarea|select/i.test(e.target.tagName)) return;
      const b = keyed.find((x) => x.dataset.key === e.key.toLowerCase());
      if (b) { e.preventDefault(); b.click(); }
    });
  }

  /* ---------- confirmation légère : data-confirm="texte" */
  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (f.dataset.confirm && !confirm(f.dataset.confirm)) e.preventDefault();
  });

  /* ---------- menu « plus » sur mobile : se ferme quand on clique ailleurs */
  document.addEventListener("click", (e) => {
    $$("details.mob-menu[open]").forEach((d) => { if (!d.contains(e.target)) d.open = false; });
  });
})();
