"use strict";

/* llama-monitor — resource + inference metrics: history, sparklines, cards.

   Two dashboard display modes (config dashboard.usage_style, pushed live in
   every metrics WS tick): "graph" = full-bleed sparklines with gridlines and
   overlaid values; "bar" = one big traffic-light bar per card. The DOM is
   shared — the mode lives on the #metrics-grid class (mode-graph/mode-bar). */

const Metrics = (() => {
  const HISTORY = 120;
  const hist = { cpu: [], ram: [] };
  const gpuHist = {};
  const gpuEls = {};
  let lastGpuKey = null;
  let lastSeq = 0;
  let mode = "graph";
  let lastGpus = [];

  const $ = (id) => document.getElementById(id);
  const finite = (value) => {
    // Do not let JS coercion turn booleans, arrays, or whitespace into data.
    // Numeric strings remain useful for older/local telemetry producers.
    if (typeof value === "number") return Number.isFinite(value) ? value : null;
    if (typeof value !== "string" || !value.trim()) return null;
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  };

  function normalizeSlots(input) {
    if (!Array.isArray(input)) return [];
    return input.filter((s) => s && typeof s === "object" && !Array.isArray(s))
      .map((s) => ({
        ...s,
        id: finite(s.id),
        n_ctx: finite(s.n_ctx),
        used: finite(s.used),
        busy: s.busy === true,
        speculative: s.speculative === true,
      }));
  }

  const ICONS = {
    temp: '<svg class="micon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 14.76V4a2 2 0 0 0-4 0v10.76a4 4 0 1 0 4 0z"/></svg>',
    power: '<svg class="micon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z"/></svg>',
  };

  // usage traffic light: < 80% ok, < 95% warn, >= 95% hot (both modes)
  function usageClass(pct) {
    const n = finite(pct);
    if (n == null) return "";
    if (n >= 95) return "v-hot";
    if (n >= 80) return "v-warn";
    return "v-ok";
  }

  function setUsage(el, pct) {
    if (!el) return;
    const cls = usageClass(pct);
    el.classList.remove("v-ok", "v-warn", "v-hot");
    if (cls) el.classList.add(cls);
  }

  function setBar(fill, pct) {
    if (!fill) return;
    const n = finite(pct);
    const value = n == null ? 0 : n;
    fill.style.width = `${Math.min(100, Math.max(0, value)).toFixed(1)}%`;
    fill.classList.remove("v-warn", "v-hot");
    if (value >= 95) fill.classList.add("v-hot");
    else if (value >= 80) fill.classList.add("v-warn");
  }

  function footItem(html, muted = false) {
    return `<span class="metric-foot-item${muted ? " muted" : ""}">${html}</span>`;
  }

  function push(arr, v) {
    const n = finite(v);
    v = n == null ? null : n;
    if (v === null) {
      // hold the last value flat until a new one is parsed: the graph stays
      // uniform with no data gaps (leading nulls stay null — nothing yet)
      for (let i = arr.length - 1; i >= 0; i--) {
        if (arr[i] != null) { v = arr[i]; break; }
      }
    }
    arr.push(v);
    if (arr.length > HISTORY) arr.shift();
  }

  /* ------------------------------ sparkline ------------------------------ */

  function drawSpark(canvas, values, opts = {}) {
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth || 0;
    const h = canvas.clientHeight || 0;
    if (!w || !h) return;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    if (values.length < 2) return;

    const nums = [];
    values.forEach((v) => { const n = finite(v); if (n != null) nums.push(n); });
    if (nums.length < 2) return;
    const max = finite(opts.max) ?? Math.max(...nums, 0.001);
    const span = max || 1;
    const stepX = w / (HISTORY - 1);
    const x0 = w - (values.length - 1) * stepX;
    // topPad: px reserved at the top of the canvas where data does not reach
    // (graphs mode: the name/value head row overlays that space)
    const topPad = opts.topPad || 0;
    const areaH = Math.max(h - topPad - 3, 1);
    const yOf = (v) => topPad + 1 + (1 - Math.min(Math.max(v, 0), max) / span) * areaH;

    // faint reference grid: 0% at the card bottom, one line every 10%
    if (opts.grid) {
      ctx.beginPath();
      for (let p = 0; p <= 100; p += 10) {
        const y = Math.round(yOf(p * max / 100)) + 0.5;
        ctx.moveTo(0, y);
        ctx.lineTo(w, y);
      }
      ctx.strokeStyle = "rgba(255, 255, 255, 0.07)";
      ctx.lineWidth = 1;
      ctx.stroke();
    }

    // nulls are gaps: draw each contiguous run of values as its own segment
    const runs = [];
    let run = [];
    values.forEach((v, i) => {
      const n = finite(v);
      if (n == null) {
        if (run.length) runs.push(run);
        run = [];
      } else {
        run.push([i, n]);
      }
    });
    if (run.length) runs.push(run);
    if (!runs.length) return;

    for (const r of runs) {
      ctx.beginPath();
      r.forEach(([i, v], k) => {
        const x = x0 + i * stepX;
        if (k === 0) ctx.moveTo(x, yOf(v));
        else ctx.lineTo(x, yOf(v));
      });
      ctx.lineTo(x0 + r[r.length - 1][0] * stepX, h);
      ctx.lineTo(x0 + r[0][0] * stepX, h);
      ctx.closePath();
      ctx.fillStyle = opts.fill || "rgba(246, 94, 0, 0.14)";
      ctx.fill();

      ctx.beginPath();
      r.forEach(([i, v], k) => {
        const x = x0 + i * stepX;
        if (k === 0) ctx.moveTo(x, yOf(v));
        else ctx.lineTo(x, yOf(v));
      });
      ctx.strokeStyle = opts.color || "#f65e00";
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }
  }

  /* ------------------------------ display mode --------------------------- */

  function applyMode(style) {
    if (style === mode) return;
    mode = style;
    const grid = $("metrics-grid");
    if (grid) {
      grid.classList.toggle("mode-bar", mode === "bar");
      grid.classList.toggle("mode-graph", mode === "graph");
    }
    for (const key of Object.keys(gpuEls)) {
      const g = lastGpus.find((x) => Math.round(x.index) === Number(key));
      if (g) renderGpuFoot(g);
    }
    redrawAll();
  }

  /* ------------------------------ GPU cards ------------------------------ */

  // head-row height (+ gap) of a graphs-mode card: the graph data stops
  // just below the name/value row
  function bleedTopPad(card) {
    const head = card.querySelector(":scope > .card-head");
    return (head ? head.clientHeight : 30) + 8;
  }

  function buildGpuCards(gpus) {
    const wrap = $("gpu-cards");
    if (!wrap) return;
    wrap.innerHTML = "";
    for (const key of Object.keys(gpuHist)) delete gpuHist[key];
    for (const key of Object.keys(gpuEls)) delete gpuEls[key];

    if (!gpus.length) {
      // Honest empty state (#83): GPU stats come from nvidia-smi, so machines
      // without an NVIDIA GPU (e.g. Apple Silicon) show no GPU card. On a Mac
      // the GPU shares the CPU's physical memory (unified memory), so model
      // memory shows up in the RAM card — say so, otherwise "No GPU detected"
      // reads as "model memory is unmeasured".
      let note = "No GPU detected — GPU stats use nvidia-smi (NVIDIA only), "
        + "so no GPU card is shown";
      if (/Mac/i.test(navigator.userAgent)) {
        note += " — on Apple Silicon the GPU shares the same physical memory "
          + "as the CPU, so model memory counts in the RAM card";
      }
      wrap.innerHTML = '<div class="metric-empty">' + note + ".</div>";
      return;
    }

    for (const g of gpus) {
      const i = Math.round(g.index);
      const card = document.createElement("div");
      card.className = "card metric-card metric-card--spark";
      card.innerHTML = `
        <canvas class="spark spark-bleed"></canvas>
        <div class="card-head">
          <div class="gpu-id">
            <h2>GPU ${i}</h2>
            <span class="gpu-id-sub"><span class="gpu-name"></span><span class="gpu-util-inline" hidden></span></span>
          </div>
          <span class="metric-value gpu-util" hidden>—</span>
        </div>
        <div class="metric-bar">
          <div class="metric-bar-nums">
            <span class="metric-bar-main"></span>
            <span class="metric-bar-pct"></span>
          </div>
          <div class="metric-bar-track"><div class="metric-bar-fill"></div></div>
        </div>
        <div class="metric-foot"></div>`;
      wrap.appendChild(card);
      gpuHist[i] = { util: [] };
      gpuEls[i] = {
        card: card,
        name: card.querySelector(".gpu-name"),
        utilInline: card.querySelector(".gpu-util-inline"),
        util: card.querySelector(".gpu-util"),
        nums: card.querySelector(".metric-bar-nums"),
        barMain: card.querySelector(".metric-bar-main"),
        barPct: card.querySelector(".metric-bar-pct"),
        barFill: card.querySelector(".metric-bar-fill"),
        spark: card.querySelector("canvas"),
        foot: card.querySelector(":scope > .metric-foot"),
      };
    }
  }

  function renderGpuFoot(g) {
    const index = finite(g.index);
    if (index == null) return;
    const els = gpuEls[Math.round(index)];
    if (!els) return;
    const tempC = finite(g.temperature_c);
    const powerW = finite(g.power_w);
    const powerLimit = finite(g.power_limit_w);
    const temp = tempC == null
      ? footItem(`${ICONS.temp}—`, true)
      : footItem(`${ICONS.temp}${tempC.toFixed(0)} °C`);
    const power = powerW == null
      ? footItem(`${ICONS.power}—`, true)
      : footItem(`${ICONS.power}${powerW.toFixed(0)}${powerLimit ? ` / ${powerLimit.toFixed(0)}` : ""} W`);
    let vram = "";
    if (mode === "graph") {
      const totalMb = finite(g.vram_total_mb);
      const usedMb = finite(g.vram_used_mb);
      // A3: graphs-mode foot = temp (left) + VRAM (center) + power (right)
      if (totalMb > 0 && usedMb != null) {
        vram = footItem(`${(usedMb / 1024).toFixed(1)} / ${(totalMb / 1024).toFixed(1)} GB`);
      } else if (totalMb > 0) {
        vram = footItem(`— / ${(totalMb / 1024).toFixed(1)} GB`, true); // (#137) [N/A] VRAM
      } else {
        vram = footItem("—", true);
      }
    }
    els.foot.innerHTML = `${temp}${vram}${power}`;
  }

  function updateGpus(input) {
    const gpus = (Array.isArray(input) ? input : []).filter(
      (g) => g && typeof g === "object" && !Array.isArray(g) && finite(g.index) != null);
    lastGpus = gpus;
    const gpuKey = gpus.map((g) => Math.round(finite(g.index))).sort((a, b) => a - b).join(",");
    if (gpuKey !== lastGpuKey) {
      lastGpuKey = gpuKey;
      buildGpuCards(gpus);
    }
    for (const g of gpus) {
      const i = Math.round(finite(g.index));
      const els = gpuEls[i];
      const h = gpuHist[i];
      if (!els || !h) continue;
      const utilValue = finite(g.util_percent);
      push(h.util, utilValue);
      if (mode === "graph") {
        drawSpark(els.spark, h.util, { max: 100, topPad: bleedTopPad(els.card), grid: true });
      }
      if (g.name) els.name.textContent = String(g.name);
      const util = utilValue == null ? null : utilValue.toFixed(0);

      if (mode === "bar") {
        // util % is a small secondary value next to the model name
        els.util.hidden = true;
        els.utilInline.hidden = util == null;
        els.utilInline.textContent = util == null ? "" : `${util}%`;
        // the VRAM bar is the centerpiece: values + % above it
        const totalMb = finite(g.vram_total_mb);
        const usedMb = finite(g.vram_used_mb);
        if (totalMb > 0) {
          const tot = totalMb / 1024;
          // (#137) [N/A] VRAM = unmeasured, NOT an idle GPU — show "—" like
          // the util field does, never "0.0 / X GB" with a 0 % bar.
          // (#78) used can momentarily exceed total (driver accounting) and
          // bad data must never turn into 1e308% — render "—" instead
          const ratio = usedMb == null ? null : usedMb / totalMb;
          const pct = ratio == null || !Number.isFinite(ratio)
            ? null : Math.min(100, Math.max(0, Math.round(ratio * 100)));
          els.nums.style.display = "";
          els.barMain.textContent =
            `${usedMb == null ? "—" : (usedMb / 1024).toFixed(1)} / ${tot.toFixed(1)} GB`;
          els.barPct.textContent = pct == null ? "—" : `${pct}%`;
          setUsage(els.barPct, pct);
          setBar(els.barFill, pct);
        } else {
          els.nums.style.display = "none";
          setBar(els.barFill, 0);
        }
      } else {
        els.utilInline.hidden = true;
        els.util.hidden = util == null;
        els.util.textContent = util == null ? "—" : `${util}%`;
        setUsage(els.util, utilValue);
        els.nums.style.display = "none";
      }
      renderGpuFoot(g);
    }
  }

  /* ------------------------------ inference ------------------------------ */

  // per-slot context color: green → yellow → orange → red as the % rises
  function ctxColor(pct) {
    const p = Math.min(100, Math.max(0, pct));
    return `hsl(${Math.round(120 - 1.2 * p)}, 80%, 52%)`;
  }

  function updateInference(inf) {
    const list = $("slot-list");
    const nums = $("ctx-detail");
    const fill = $("ctx-fill");
    if (!list || !nums || !fill) return;
    list.textContent = "";
    if (!inf || !inf.ok) {
      nums.textContent = "—";
      fill.style.width = "0%";
      fill.classList.remove("v-warn");
      return;
    }
    const ctxTotal = finite(inf.ctx_total) || 0;
    const ctxUsed = finite(inf.ctx_used) || 0;
    const pct = ctxTotal > 0 ? Math.min(100, Math.max(0, (ctxUsed / ctxTotal) * 100)) : 0;
    fill.style.width = `${pct.toFixed(1)}%`;
    // context is capacity, not health: neutral, warn at >= 95%
    fill.classList.toggle("v-warn", pct >= 95);
    nums.textContent = ctxTotal > 0
      ? `${ctxUsed.toLocaleString()} / ${ctxTotal.toLocaleString()} · ${pct.toFixed(0)}%`
      : "—";
    const slots = normalizeSlots(inf.slots);
    for (const s of slots) {
      const id = s.id ?? 0;
      const nCtx = Math.max(0, s.n_ctx || 0);
      const used = Math.max(0, s.used || 0);
      const busy = s.busy;
      const spct = nCtx > 0 ? Math.min(100, Math.max(0, (used / nCtx) * 100)) : 0;
      const row = document.createElement("div");
      row.className = "slot-item";
      const idEl = document.createElement("span");
      idEl.className = "slot-id";
      idEl.textContent = `slot ${id}${s.speculative === true ? " ·spec" : ""}`;
      const track = document.createElement("div");
      track.className = "slot-track";
      const slotFill = document.createElement("div");
      slotFill.className = `slot-fill${busy ? "" : " idle"}`;
      track.appendChild(slotFill);
      const numsEl = document.createElement("span");
      numsEl.className = "slot-nums";
      numsEl.textContent = busy ? `${used.toLocaleString()} / ${nCtx.toLocaleString()}` : "idle";
      row.append(idEl, track, numsEl);
      slotFill.style.width = `${spct.toFixed(1)}%`;
      if (busy) slotFill.style.background = ctxColor(spct);
      list.appendChild(row);
    }
  }

  /* ------------------------------ update ---------------------------------- */

  function update(data) {
    if (!data) return;
    // first live sample: replace the skeleton placeholders in place (#58)
    const grid = $("metrics-grid");
    if (grid) grid.classList.remove("sk");
    applyMode(data.usage_style || "graph");

    const cpu = data.cpu || {};
    const ram = data.ram || {};

    push(hist.cpu, cpu.total);
    push(hist.ram, ram.percent);
    if (mode === "graph") {
      drawSpark($("cpu-spark"), hist.cpu, { max: 100, topPad: bleedTopPad($("cpu-card")), grid: true });
      drawSpark($("ram-spark"), hist.ram, { max: 100, topPad: bleedTopPad($("ram-card")), grid: true });
    }

    const cpuTotalValue = finite(cpu.total);
    const cpuTotal = $("cpu-total");
    if (cpuTotal) cpuTotal.textContent = cpuTotalValue == null ? "—" : `${cpuTotalValue.toFixed(0)}%`;
    setUsage(cpuTotal, cpuTotalValue);
    setBar($("cpu-bar-fill"), cpuTotalValue);
    const cores = Array.isArray(cpu.per_core) ? cpu.per_core.length : null;
    $("cpu-cores").textContent = cores ? `${cores} cores` : "—";
    const ghzEl = $("cpu-ghz");
    const ghzItem = $("cpu-ghz-item");
    const freqGHz = finite(cpu.freq_ghz);
    if (freqGHz != null && freqGHz > 0) {
      ghzItem.style.display = "";
      ghzItem.classList.remove("muted");
      ghzEl.textContent = `${freqGHz.toFixed(2)} GHz`;
    } else {
      ghzItem.style.display = "none";
    }
    // CPU temp/power: only shown where the OS exposes a sensor (Linux
    // sysfs). Windows has none without admin — hidden, not faked (#61).
    const sensors = data.cpu_sensors || {};
    const tempItem = $("cpu-temp-item");
    if (tempItem) {
      const tempC = finite(sensors.temp_c);
      if (tempC != null) {
        tempItem.style.display = "";
        $("cpu-temp").textContent = `${tempC.toFixed(0)} °C`;
      } else tempItem.style.display = "none";
    }
    const powerItem = $("cpu-power-item");
    if (powerItem) {
      const powerW = finite(sensors.power_w);
      if (powerW != null) {
        powerItem.style.display = "";
        $("cpu-power").textContent = `${powerW.toFixed(0)} W`;
      } else powerItem.style.display = "none";
    }

    const ramValue = $("ram-value");
    const ramDetail = $("ram-detail");
    const ramPercent = finite(ram.percent);
    if (ramValue) ramValue.textContent = ramPercent == null ? "—" : `${ramPercent.toFixed(0)}%`;
    setUsage(ramValue, ramPercent);
    setBar($("ram-bar-fill"), ramPercent);
    if (ramDetail) {
      const usedGb = finite(ram.used_gb);
      const totalGb = finite(ram.total_gb);
      ramDetail.textContent = totalGb ? `${usedGb ?? "—"} / ${totalGb} GB` : "";
      ramDetail.classList.toggle("muted", !totalGb);
    }

    updateGpus(data.gpus || []);

    const inf = data.inference && data.inference.ok ? data.inference : null;
    const promptEl = $("prompt-tps");
    const genEl = $("gen-tps");
    const stateEl = $("infer-state");
    const draftCell = $("draft-cell");
    if (inf) {
      const promptTps = finite(inf.prompt_tps);
      const genTps = finite(inf.gen_tps);
      promptEl.textContent = promptTps == null ? "—" : promptTps.toFixed(1);
      genEl.textContent = genTps == null ? "—" : genTps.toFixed(1);
      const slots = normalizeSlots(inf.slots);
      const busy = slots.some((s) => s.busy);
      if (data.preset_slots != null && inf.n_slots && inf.n_slots !== data.preset_slots) {
        // The preset's slot setting is not what the running server has —
        // it was started with other settings and needs a restart to apply.
        stateEl.textContent = `server has ${inf.n_slots} slot${inf.n_slots > 1 ? "s" : ""} · preset wants ${data.preset_slots} — restart to apply`;
        stateEl.classList.remove("muted");
        stateEl.classList.add("slots-mismatch");
      } else {
        stateEl.textContent = `${busy ? "generating" : "idle"} · ${inf.n_slots ?? "?"} slot${(inf.n_slots ?? 0) > 1 ? "s" : ""}`;
        stateEl.classList.remove("muted", "slots-mismatch");
      }
      if (inf.last_seq != null && inf.last_seq !== lastSeq) {
        lastSeq = inf.last_seq;
        const proposed = finite(inf.draft_proposed) || 0;
        const accepted = finite(inf.draft_accepted) || 0;
        if (proposed > 0) {
          const rate = Math.min(100, Math.max(0, (accepted / proposed) * 100));
          if (draftCell) {
            draftCell.hidden = false;
            $("draft-rate").textContent = `${rate.toFixed(1)}%`;
          }
        } else if (draftCell) {
          draftCell.hidden = true;
        }
      }
    } else {
      promptEl.textContent = "—";
      genEl.textContent = "—";
      // (#99) 401 on /metrics+/slots looks identical to an idle server
      // without the distinction — say so.
      stateEl.textContent = data.inference && data.inference.auth_error
        ? "API key rejected" : "no server";
      stateEl.classList.add("muted");
      stateEl.classList.remove("slots-mismatch");
      if (draftCell) draftCell.hidden = true;
    }
    // GPU-offload sanity (#81): the preset asks for GPU layers, the model
    // finished loading, but the startup log never reported an offload — the
    // build is running on the CPU (usually missing CUDA runtime DLLs on
    // Windows). Only set for servers the panel started itself.
    const gpuBanner = $("gpu-banner");
    if (gpuBanner) {
      if (data.gpu_offload_missing) {
        if (!gpuBanner.childElementCount) {
          // Platform-aware remedy: on Windows the usual cause is the missing
          // CUDA runtime DLLs; on Apple Silicon offload runs through Metal on
          // the shared physical memory, so "doesn't fit" is the usual cause.
          const msg = "GPU offload not active — the model loaded but the server never reported “offloaded … layers to GPU”, so inference is running on the CPU. ";
          UI.banner(gpuBanner, "warn", [
            /Mac/i.test(navigator.userAgent)
              ? msg + "On Apple Silicon offload runs through Metal on the same physical memory as the CPU — if the model doesn't fit, lower the preset's GPU layer count."
              : msg + "Usually the CUDA runtime libraries (cublas, cublasLt, cudart) are missing from the build folder: see Settings → llama.cpp backend (Repair CUDA DLLs).",
          ]);
        }
      } else if (gpuBanner.childElementCount) {
        UI.clearBanner(gpuBanner);
      }
    }
    // API-key rejection (#99): the server protects every endpoint except
    // /health, so the panel's own /metrics + /slots + /props polls all 401
    // unless the running server's actual --api-key matches the snapshot.
    const authBanner = $("auth-banner");
    if (authBanner) {
      if (data.inference && data.inference.auth_error) {
        if (!authBanner.childElementCount) {
          UI.banner(authBanner, "err", [
            "The server rejects the panel's API key (401) — live metrics, slots and server defaults are unavailable. For a panel-launched server, set the correct key in the preset used to launch it and restart. For an external server, restart it with the intended --api-key; the panel cannot change its argv.",
          ]);
        }
      } else if (authBanner.childElementCount) {
        UI.clearBanner(authBanner);
      }
    }
    updateInference(inf);
  }

  function redrawAll() {
    if (mode !== "graph") return;
    drawSpark($("cpu-spark"), hist.cpu, { max: 100, topPad: bleedTopPad($("cpu-card")), grid: true });
    drawSpark($("ram-spark"), hist.ram, { max: 100, topPad: bleedTopPad($("ram-card")), grid: true });
    for (const key of Object.keys(gpuEls)) {
      drawSpark(gpuEls[key].spark, gpuHist[key].util, { max: 100, topPad: bleedTopPad(gpuEls[key].card), grid: true });
    }
  }

  let resizeTimer = null;

  function init() {
    updateGpus([]);
    applyMode("graph");
    window.addEventListener("resize", () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(redrawAll, 150);
    });
  }

  return { init, update };
})();
