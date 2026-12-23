/* Éditeur visuel de pipelines (Drawflow). Aucune dépendance externe. */
(function () {
  "use strict";
  const data = document.getElementById("ed-data").dataset;
  const CATALOG = JSON.parse(data.catalog);
  const FIELDS = JSON.parse(data.fields);
  const OPERATORS = JSON.parse(data.operators);
  const PID = data.pid;
  const READONLY = data.readonly === "1";
  const BY_TYPE = Object.fromEntries(CATALOG.map((n) => [n.type, n]));
  const CATS = { source: "Sources", filtre: "Filtres", enrichir: "Enrichir", ia: "Intelligence artificielle", score: "Score", sortie: "Sortie" };
  const NO_VALUE_OPS = ["true", "false", "exists", "not_exists"];

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fieldLabel = (f) => FIELDS[f] || f;

  // ------------------------------------------------------------ rendu d'un nœud
  function summary(type, p) {
    p = p || {};
    switch (type) {
      case "source.sirene": return `NAF ${p.naf || "?"}\nDép. ${p.departements || "?"}`;
      case "source.lookalike": return `Dép. ${p.departements || "?"}`;
      case "filter.condition": return `${fieldLabel(p.field)} ${OPERATORS[p.op] || p.op} ${NO_VALUE_OPS.includes(p.op) ? "" : p.value || ""}`;
      case "filter.limit": return `${p.n} entreprises max.`;
      case "score.rules": return (p.rules || []).map((r) => `+${r.points} ${r.label}`).join("\n");
      case "output.leads": return `Seuil ${p.threshold}, minimum ${p.min_score}${p.auto_call ? ", direct « À appeler »" : ", relecture humaine"}${p.assign ? ", réparties entre démarcheurs" : ""}`;
      default: return BY_TYPE[type] ? BY_TYPE[type].help : "";
    }
  }
  function nodeHtml(type, params) {
    const n = BY_TYPE[type] || { label: type, outputs: [] };
    const outs = n.outputs.length > 1 ? `<div class="nd-outs">${n.outputs.map(esc).join("<br>")}</div>` : "";
    return `<div class="nd-head">${esc(n.label)}</div><div class="nd-body">${esc(summary(type, params))}</div>${outs}`;
  }

  // ------------------------------------------------------------ démarrage Drawflow
  const el = document.getElementById("drawflow");
  const editor = new Drawflow(el);
  editor.reroute = false;
  editor.start();
  if (READONLY) editor.editor_mode = "view";

  let saved = {};
  try { saved = JSON.parse(data.drawflow || "{}"); } catch (e) { saved = {}; }
  if (saved && saved.drawflow && saved.drawflow.Home) {
    for (const node of Object.values(saved.drawflow.Home.data)) {
      const params = (node.data && node.data.params) || {};
      node.html = nodeHtml(node.name, params);
      node.class = "cat-" + ((BY_TYPE[node.name] || {}).category || "");
    }
    editor.import(saved);
  }

  function defaults(type) {
    const out = {};
    for (const p of BY_TYPE[type].params) out[p.name] = JSON.parse(JSON.stringify(p.default === undefined ? null : p.default));
    return out;
  }
  function addNode(type) {
    const n = BY_TYPE[type];
    const rect = el.getBoundingClientRect();
    // point du canevas affiché au centre de l'écran (Drawflow zoome autour du centre)
    const x = rect.width / 2 - editor.canvas_x / editor.zoom - 110 + (Math.random() * 60 - 30);
    const y = rect.height / 2 - editor.canvas_y / editor.zoom - 60 + (Math.random() * 60 - 30);
    const params = defaults(type);
    const id = editor.addNode(type, n.inputs, n.outputs.length, x, y, "cat-" + n.category, { params }, nodeHtml(type, params));
    document.querySelectorAll(".drawflow-node.selected").forEach((e) => e.classList.remove("selected"));
    const added = document.getElementById("node-" + id);
    if (added) added.classList.add("selected");
    selectNode(id);
  }

  // ------------------------------------------------------------ vue : ajuster et zoomer
  function applyView(z, tx, ty) {
    editor.zoom = z;
    editor.zoom_last_value = z;
    editor.canvas_x = tx;
    editor.canvas_y = ty;
    editor.precanvas.style.transform = `translate(${tx}px, ${ty}px) scale(${z})`;
  }
  function fitView() {
    const nodes = Object.values(editor.export().drawflow[editor.module].data);
    if (!nodes.length) return;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const n of nodes) {
      const dom = document.getElementById("node-" + n.id);
      const w = dom ? dom.offsetWidth : 220, h = dom ? dom.offsetHeight : 120;
      minX = Math.min(minX, n.pos_x); minY = Math.min(minY, n.pos_y);
      maxX = Math.max(maxX, n.pos_x + w); maxY = Math.max(maxY, n.pos_y + h);
    }
    const W = el.clientWidth, H = el.clientHeight, pad = 40;
    const z = Math.max(0.3, Math.min(1, (W - 2 * pad) / (maxX - minX), (H - 2 * pad) / (maxY - minY)));
    // Drawflow applique translate puis scale autour du centre du canevas
    const tx = pad - W / 2 - (minX - W / 2) * z;
    const ty = (H - (maxY - minY) * z) / 2 - H / 2 - (minY - H / 2) * z;
    applyView(z, tx, ty);
  }
  const zoomBar = document.createElement("div");
  zoomBar.className = "ed-zoom";
  zoomBar.innerHTML = '<button type="button" class="light" data-z="in" title="Zoomer">+</button>'
    + '<button type="button" class="light" data-z="out" title="Dézoomer">−</button>'
    + '<button type="button" class="light" data-z="fit" title="Voir toute la recette">Tout voir</button>';
  el.appendChild(zoomBar);
  zoomBar.addEventListener("mousedown", (e) => e.stopPropagation());
  zoomBar.addEventListener("click", (e) => {
    const z = e.target.dataset.z;
    if (z === "in") editor.zoom_in();
    else if (z === "out") editor.zoom_out();
    else if (z === "fit") fitView();
  });
  requestAnimationFrame(fitView);

  // ------------------------------------------------------------ palette
  const palette = document.getElementById("ed-palette");
  for (const [cat, label] of Object.entries(CATS)) {
    const nodes = CATALOG.filter((n) => n.category === cat);
    if (!nodes.length) continue;
    palette.insertAdjacentHTML("beforeend", `<div class="ed-cat">${esc(label)}</div>`);
    for (const n of nodes) {
      const b = document.createElement("button");
      b.className = "ed-item cat-" + cat;
      b.textContent = n.label;
      b.title = n.help;
      b.disabled = READONLY;
      b.addEventListener("click", () => addNode(n.type));
      palette.appendChild(b);
    }
  }

  // ------------------------------------------------------------ panneau de paramètres
  const panel = document.getElementById("ed-panel");
  let currentId = null;

  function nodeData(id) { return editor.getNodeFromId(id); }
  function setParams(id, params) {
    const node = nodeData(id);
    editor.updateNodeDataFromId(id, { ...(node.data || {}), params });
    const html = nodeHtml(node.name, params);
    editor.drawflow.drawflow[editor.module].data[id].html = html;
    const content = document.querySelector(`#node-${id} .drawflow_content_node`);
    if (content) content.innerHTML = html;
  }

  function fieldSelect(value) {
    const opts = Object.entries(FIELDS).map(([k, l]) => `<option value="${esc(k)}" ${k === value ? "selected" : ""}>${esc(l)}</option>`).join("");
    const custom = value && !FIELDS[value] ? `<option value="${esc(value)}" selected>${esc(value)}</option>` : "";
    return `<select data-k="field">${custom}${opts}</select>`;
  }
  function opSelect(value) {
    return `<select data-k="op">${Object.entries(OPERATORS).map(([k, l]) => `<option value="${k}" ${k === value ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
  }

  function renderRules(container, rules, onChange) {
    container.innerHTML = "";
    rules.forEach((r, i) => {
      const div = document.createElement("div");
      div.className = "rule";
      div.innerHTML = `
        <input data-k="label" value="${esc(r.label)}" placeholder="Nom de la règle">
        <div class="row" style="margin-top:4px"><div>${fieldSelect(r.field)}</div><div>${opSelect(r.op)}</div></div>
        <div class="row" style="margin-top:4px">
          <div><input data-k="value" value="${esc(r.value)}" placeholder="Valeur"></div>
          <div class="shrink" style="width:70px"><input data-k="points" type="number" value="${esc(r.points)}" title="Points"></div>
          <div class="shrink"><button type="button" class="light" data-del>✕</button></div>
        </div>`;
      div.querySelectorAll("[data-k]").forEach((inp) => {
        inp.disabled = READONLY;
        inp.addEventListener("change", () => {
          const k = inp.dataset.k;
          rules[i][k] = k === "points" ? Number(inp.value || 0) : inp.value;
          onChange(rules);
        });
      });
      const del = div.querySelector("[data-del]");
      del.disabled = READONLY;
      del.addEventListener("click", () => { rules.splice(i, 1); onChange(rules); renderRules(container, rules, onChange); });
      container.appendChild(div);
    });
    const total = rules.reduce((s, r) => s + Number(r.points || 0), 0);
    container.insertAdjacentHTML("beforeend", `<p class="muted">Total possible : <b>${total}</b> points.</p>`);
    if (!READONLY) {
      const add = document.createElement("button");
      add.type = "button";
      add.className = "light";
      add.textContent = "+ Ajouter une règle";
      add.addEventListener("click", () => {
        rules.push({ label: "Nouvelle règle", field: "effectif_min", op: "gte", value: "", points: 5 });
        onChange(rules);
        renderRules(container, rules, onChange);
      });
      container.appendChild(add);
    }
  }

  function selectNode(id) {
    currentId = String(id);
    const node = nodeData(id);
    if (!node) return;
    const def = BY_TYPE[node.name];
    if (!def) { panel.innerHTML = `<div class="alert err">Type de bloc inconnu : ${esc(node.name)}</div>`; return; }
    const params = { ...defaults(node.name), ...((node.data && node.data.params) || {}) };
    panel.innerHTML = `<h2>${esc(def.label)}</h2><div class="help">${esc(def.help)}</div><div id="ed-form"></div>`
      + (READONLY ? "" : `<p><button type="button" class="danger" id="ed-del">Supprimer ce bloc</button></p>`);
    const form = panel.querySelector("#ed-form");
    for (const p of def.params) {
      const wrap = document.createElement("div");
      const v = params[p.name];
      if (p.kind === "bool") {
        wrap.innerHTML = `<label style="color:var(--texte)"><input type="checkbox" style="width:auto" ${v ? "checked" : ""}> ${esc(p.label)}</label>`;
      } else if (p.kind === "rules") {
        wrap.innerHTML = `<label>${esc(p.label)}</label><div class="rules-table"></div>`;
      } else if (p.kind === "field") {
        wrap.innerHTML = `<label>${esc(p.label)}</label>${fieldSelect(v)}`;
      } else if (p.kind === "op") {
        wrap.innerHTML = `<label>${esc(p.label)}</label>${opSelect(v)}`;
      } else if (p.kind === "textarea") {
        wrap.innerHTML = `<label>${esc(p.label)}</label><textarea style="min-height:180px">${esc(v)}</textarea>`;
      } else {
        wrap.innerHTML = `<label>${esc(p.label)}</label><input type="${p.kind === "number" ? "number" : "text"}" value="${esc(v)}">`;
      }
      form.appendChild(wrap);
      if (p.kind === "rules") {
        const rules = JSON.parse(JSON.stringify(v || []));
        renderRules(wrap.querySelector(".rules-table"), rules, (r) => { params[p.name] = r; setParams(currentId, params); });
        continue;
      }
      const input = wrap.querySelector("input, select, textarea");
      input.disabled = READONLY;
      input.addEventListener("change", () => {
        params[p.name] = p.kind === "bool" ? input.checked : p.kind === "number" ? Number(input.value) : input.value;
        setParams(currentId, params);
      });
    }
    const del = panel.querySelector("#ed-del");
    if (del) del.addEventListener("click", () => { editor.removeNodeId("node-" + currentId); });
  }

  editor.on("nodeSelected", (id) => selectNode(id));
  editor.on("nodeRemoved", () => { currentId = null; panel.innerHTML = '<div class="muted">Clique sur un bloc du schéma pour voir et régler ce qu’il fait.</div>'; });

  // ------------------------------------------------------------ enregistrer et tester
  const msg = document.getElementById("ed-msg");
  function show(kind, html) { msg.innerHTML = `<div class="alert ${kind}">${html}</div>`; }
  function body() {
    return JSON.stringify({
      drawflow: editor.export(),
      name: document.getElementById("ed-name").value,
      description: document.getElementById("ed-desc").value,
      active: document.getElementById("ed-active").checked,
    });
  }
  async function post(url) {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: body() });
    if (!r.ok) throw new Error("Erreur " + r.status);
    return r.json();
  }

  const saveBtn = document.getElementById("ed-save");
  if (saveBtn) saveBtn.addEventListener("click", async () => {
    try {
      const res = await post(`/pipelines/${PID}/save`);
      if (res.ok) show("ok", "C'est enregistré." + (document.getElementById("ed-active").checked ? " Le PC l'exécutera cette nuit." : " Brouillon (non actif)."));
      else show("err", "Enregistré comme brouillon, à corriger avant de l'activer :<br>" + res.errors.map(esc).join("<br>"));
    } catch (e) { show("err", esc(e.message)); }
  });

  const results = document.getElementById("ed-results");
  const previewBtn = document.getElementById("ed-preview");
  if (previewBtn) previewBtn.addEventListener("click", async () => {
    show("info", "Test en cours (10 entreprises maximum par source, rien n'est enregistré)…");
    try {
      const res = await post(`/pipelines/${PID}/preview`);
      if (!res.ok) { show("err", res.errors.map(esc).join("<br>")); return; }
      msg.innerHTML = "";
      const rows = res.items.map((it) => `<tr><td><b>${esc(it.name)}</b><br><span class="muted">${esc(it.city || "")} · ${esc(it.naf || "")}</span></td>
        <td>${it.score == null ? "-" : `<span class="score ${it.score >= 60 ? "hi" : ""}">${it.score}</span>`}</td>
        <td class="muted">${(it.score_details || []).map((d) => `+${d.points} ${esc(d.label)}`).join("<br>")}</td></tr>`).join("");
      const nodeName = (id) => { const nd = editor.getNodeFromId(id); return nd && BY_TYPE[nd.name] ? BY_TYPE[nd.name].label : id; };
      const log = res.log.map((l) => `<tr><td class="muted">${esc(nodeName(l.node))}</td><td>${esc(l.level)}</td><td>${esc(l.msg)}</td></tr>`).join("");
      results.innerHTML = `<div class="toolbar"><h2 style="margin:0;flex:1">Résultat du test : ${res.items.length} entreprises</h2><button class="light" id="ed-close">Fermer</button></div>
        <table><tr><th>Entreprise</th><th>Note</th><th>Pourquoi</th></tr>${rows || '<tr><td colspan="3" class="empty">Aucune entreprise ne passe les filtres.</td></tr>'}</table>
        <h3>Journal</h3><table>${log}</table>`;
      results.hidden = false;
      document.getElementById("ed-close").addEventListener("click", () => { results.hidden = true; });
    } catch (e) { show("err", esc(e.message)); }
  });
})();
