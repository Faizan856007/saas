// Zero-dependency 60fps 3D Projection & Telemetry Engine (Canvas 2D + 3D Matrix Math)

function project3D(x, y, z, rotX, rotY, cx, cy, fov = 420) {
  // Rotate around Y
  const cosY = Math.cos(rotY);
  const sinY = Math.sin(rotY);
  const x1 = x * cosY - z * sinY;
  const z1 = x * sinY + z * cosY;

  // Rotate around X
  const cosX = Math.cos(rotX);
  const sinX = Math.sin(rotX);
  const y2 = y * cosX - z1 * sinX;
  const z2 = y * sinX + z1 * cosX;

  const depth = fov + z2;
  if (depth <= 20) return null;
  const scale = fov / depth;
  return {
    sx: cx + x1 * scale,
    sy: cy + y2 * scale,
    z: z2,
    scale,
  };
}

export function initAuth3DCanvas(canvas) {
  if (!canvas) return () => {};
  const ctx = canvas.getContext("2d");
  let rafId = null;
  let w = 0;
  let h = 0;
  let targetRotX = 0.25;
  let targetRotY = 0;
  let rotX = 0.25;
  let rotY = 0;

  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    w = canvas.clientWidth || window.innerWidth;
    h = canvas.clientHeight || window.innerHeight;
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resize();
  window.addEventListener("resize", resize);

  // Fibonacci sphere points
  const count = 90;
  const radius = 195;
  const points = [];
  const golden = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < count; i++) {
    const y = 1 - (i / (count - 1)) * 2;
    const r = Math.sqrt(1 - y * y);
    const theta = golden * i;
    points.push({
      x: Math.cos(theta) * r * radius,
      y: y * radius,
      z: Math.sin(theta) * r * radius,
    });
  }

  function onMove(e) {
    const nx = e.clientX / (w || 1) - 0.5;
    const ny = e.clientY / (h || 1) - 0.5;
    targetRotX = 0.25 + ny * 0.5;
    targetRotY += nx * 0.015;
  }
  window.addEventListener("mousemove", onMove, { passive: true });

  function render() {
    ctx.clearRect(0, 0, w, h);
    targetRotY += 0.0035;
    rotX += (targetRotX - rotX) * 0.05;
    rotY += (targetRotY - rotY) * 0.08;

    const cx = w * 0.5;
    const cy = h * 0.5;
    const proj = points.map((p) => project3D(p.x, p.y, p.z, rotX, rotY, cx, cy, 520));

    // Connections
    for (let i = 0; i < proj.length; i++) {
      const a = proj[i];
      if (!a) continue;
      for (let j = i + 1; j < proj.length; j++) {
        const b = proj[j];
        if (!b) continue;
        const dist = Math.hypot(a.sx - b.sx, a.sy - b.sy);
        if (dist < 76) {
          const alpha = (1 - dist / 76) * 0.22 * Math.min(a.scale, b.scale);
          ctx.strokeStyle = `rgba(99, 102, 241, ${alpha.toFixed(3)})`;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(a.sx, a.sy);
          ctx.lineTo(b.sx, b.sy);
          ctx.stroke();
        }
      }
    }

    // Nodes
    proj
      .filter(Boolean)
      .sort((a, b) => b.z - a.z)
      .forEach((p) => {
        const front = p.z < 0;
        ctx.fillStyle = front ? "rgba(6, 182, 212, 0.85)" : "rgba(99, 102, 241, 0.35)";
        ctx.beginPath();
        ctx.arc(p.sx, p.sy, Math.max(1.4, p.scale * 2.6), 0, Math.PI * 2);
        ctx.fill();
      });

    rafId = requestAnimationFrame(render);
  }
  render();

  return () => {
    cancelAnimationFrame(rafId);
    window.removeEventListener("resize", resize);
    window.removeEventListener("mousemove", onMove);
  };
}

export function initTelemetryGlobe3D(canvas, telemetry = {}) {
  if (!canvas) return () => {};
  const ctx = canvas.getContext("2d");
  let rafId = null;
  let w = 0;
  let h = 0;
  let rotX = 0.34;
  let rotY = 0.4;
  let dragging = false;
  let lastX = 0;
  let lastY = 0;
  let autoSpin = true;
  let tick = 0;

  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    w = canvas.clientWidth || 420;
    h = canvas.clientHeight || 280;
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resize();
  const ro = new ResizeObserver(resize);
  ro.observe(canvas);

  const radius = Math.min(w, h) * 0.34 || 96;
  const hubs = [
    { label: "Meta Ads", lat: 0.45, lon: -1.1, color: "#3b82f6" },
    { label: "LP Edge", lat: 0.25, lon: -0.2, color: "#6366f1" },
    { label: "TG Bot", lat: 0.65, lon: 0.85, color: "#06b6d4" },
    { label: "CAPI", lat: -0.25, lon: 1.5, color: "#10b981" },
    { label: "APAC", lat: 0.15, lon: 2.35, color: "#f59e0b" },
    { label: "EU Hub", lat: 0.82, lon: 0.2, color: "#a855f7" },
  ].map((n) => {
    const r = radius;
    return {
      ...n,
      x: r * Math.cos(n.lat) * Math.cos(n.lon),
      y: -r * Math.sin(n.lat),
      z: r * Math.cos(n.lat) * Math.sin(n.lon),
    };
  });

  const links = [
    [0, 1],
    [1, 2],
    [2, 3],
    [4, 1],
    [5, 2],
    [0, 5],
  ];

  // Pointer drag rotation (mouse + touch)
  function onDown(e) {
    dragging = true;
    autoSpin = false;
    const pt = e.touches ? e.touches[0] : e;
    lastX = pt.clientX;
    lastY = pt.clientY;
  }
  function onMove(e) {
    if (!dragging) return;
    const pt = e.touches ? e.touches[0] : e;
    const dx = pt.clientX - lastX;
    const dy = pt.clientY - lastY;
    rotY += dx * 0.008;
    rotX = Math.max(-1.1, Math.min(1.1, rotX + dy * 0.008));
    lastX = pt.clientX;
    lastY = pt.clientY;
  }
  function onUp() {
    dragging = false;
    setTimeout(() => {
      if (!dragging) autoSpin = true;
    }, 1800);
  }

  canvas.addEventListener("mousedown", onDown);
  window.addEventListener("mousemove", onMove);
  window.addEventListener("mouseup", onUp);
  canvas.addEventListener("touchstart", onDown, { passive: true });
  window.addEventListener("touchmove", onMove, { passive: true });
  window.addEventListener("touchend", onUp);

  function render() {
    tick += 0.018;
    if (autoSpin) rotY += 0.0055;
    ctx.clearRect(0, 0, w, h);

    const cx = w * 0.5;
    const cy = h * 0.5;
    const r = Math.min(w, h) * 0.34;
    const fov = 400;

    // Subtle atmosphere halo
    const grad = ctx.createRadialGradient(cx, cy, r * 0.25, cx, cy, r * 1.45);
    grad.addColorStop(0, "rgba(99, 102, 241, 0.16)");
    grad.addColorStop(0.65, "rgba(6, 182, 212, 0.06)");
    grad.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(cx, cy, r * 1.45, 0, Math.PI * 2);
    ctx.fill();

    // Latitude / Longitude wireframe rings
    ctx.lineWidth = 1;
    for (let lat = -60; lat <= 60; lat += 30) {
      const phi = (lat * Math.PI) / 180;
      const rr = r * Math.cos(phi);
      const yy = -r * Math.sin(phi);
      ctx.beginPath();
      let started = false;
      for (let a = 0; a <= 360; a += 12) {
        const th = (a * Math.PI) / 180;
        const p = project3D(rr * Math.cos(th), yy, rr * Math.sin(th), rotX, rotY, cx, cy, fov);
        if (!p) continue;
        if (!started) {
          ctx.moveTo(p.sx, p.sy);
          started = true;
        } else {
          ctx.lineTo(p.sx, p.sy);
        }
      }
      ctx.strokeStyle = "rgba(148, 163, 184, 0.16)";
      ctx.stroke();
    }

    for (let lon = 0; lon < 180; lon += 30) {
      const th = (lon * Math.PI) / 180;
      ctx.beginPath();
      let started = false;
      for (let a = 0; a <= 360; a += 12) {
        const phi = (a * Math.PI) / 180;
        const x = r * Math.cos(phi) * Math.cos(th);
        const y = -r * Math.sin(phi);
        const z = r * Math.cos(phi) * Math.sin(th);
        const p = project3D(x, y, z, rotX, rotY, cx, cy, fov);
        if (!p) continue;
        if (!started) {
          ctx.moveTo(p.sx, p.sy);
          started = true;
        } else {
          ctx.lineTo(p.sx, p.sy);
        }
      }
      ctx.strokeStyle = "rgba(148, 163, 184, 0.14)";
      ctx.stroke();
    }

    // Recompute hubs at live radius
    const liveHubs = hubs.map((n) => {
      const x = r * Math.cos(n.lat) * Math.cos(n.lon);
      const y = -r * Math.sin(n.lat);
      const z = r * Math.cos(n.lat) * Math.sin(n.lon);
      const p = project3D(x, y, z, rotX, rotY, cx, cy, fov);
      return { ...n, x, y, z, p };
    });

    // Animated signal arcs & traveling data packets
    links.forEach(([i, j], idx) => {
      const a = liveHubs[i];
      const b = liveHubs[j];
      if (!a.p || !b.p) return;
      const mx = (a.x + b.x) * 0.68;
      const my = (a.y + b.y) * 0.68;
      const mz = (a.z + b.z) * 0.68;
      const mp = project3D(mx, my, mz, rotX, rotY, cx, cy, fov);
      if (!mp) return;

      ctx.beginPath();
      ctx.moveTo(a.p.sx, a.p.sy);
      ctx.quadraticCurveTo(mp.sx, mp.sy, b.p.sx, b.p.sy);
      ctx.strokeStyle = "rgba(6, 182, 212, 0.45)";
      ctx.lineWidth = 1.5;
      ctx.stroke();

      // Traveling packet along quadratic curve
      const t = (tick * 0.6 + idx * 0.23) % 1;
      const it = 1 - t;
      const px = it * it * a.p.sx + 2 * it * t * mp.sx + t * t * b.p.sx;
      const py = it * it * a.p.sy + 2 * it * t * mp.sy + t * t * b.p.sy;
      ctx.fillStyle = "#ffffff";
      ctx.beginPath();
      ctx.arc(px, py, 2.8, 0, Math.PI * 2);
      ctx.fill();
    });

    // Hub nodes & labels
    liveHubs
      .filter((h) => h.p)
      .sort((a, b) => b.p.z - a.p.z)
      .forEach((hub) => {
        const front = hub.p.z < 15;
        ctx.globalAlpha = front ? 1 : 0.42;
        ctx.fillStyle = hub.color;
        ctx.beginPath();
        ctx.arc(hub.p.sx, hub.p.sy, front ? 5 : 3.5, 0, Math.PI * 2);
        ctx.fill();

        if (front) {
          ctx.fillStyle = "rgba(241, 245, 249, 0.9)";
          ctx.font = "600 11px Inter, sans-serif";
          ctx.fillText(hub.label, hub.p.sx + 8, hub.p.sy + 4);
        }
        ctx.globalAlpha = 1;
      });

    // Bottom HUD telemetry badge
    ctx.fillStyle = "rgba(148, 163, 184, 0.85)";
    ctx.font = "600 11px Inter, sans-serif";
    const hudText = `Drag 3D Globe • ${telemetry.sessions ?? 0} Sessions • ${telemetry.joins ?? 0} Joins`;
    ctx.fillText(hudText, 12, h - 10);

    rafId = requestAnimationFrame(render);
  }
  render();

  return () => {
    cancelAnimationFrame(rafId);
    ro.disconnect();
    canvas.removeEventListener("mousedown", onDown);
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", onUp);
    canvas.removeEventListener("touchstart", onDown);
    window.removeEventListener("touchmove", onMove);
    window.removeEventListener("touchend", onUp);
  };
}

export function bindCardTilt3D(root = document) {
  if (!window.matchMedia("(pointer: fine)").matches) return;
  const cards = root.querySelectorAll(".kpi-card, .card-3d");
  cards.forEach((card) => {
    if (card.dataset.tiltBound) return;
    card.dataset.tiltBound = "1";
    card.addEventListener("mousemove", (e) => {
      const r = card.getBoundingClientRect();
      const px = (e.clientX - r.left) / r.width;
      const py = (e.clientY - r.top) / r.height;
      const rx = (py - 0.5) * -6;
      const ry = (px - 0.5) * 6;
      card.style.setProperty("--mx", `${(px * 100).toFixed(1)}%`);
      card.style.setProperty("--my", `${(py * 100).toFixed(1)}%`);
      card.style.transform = `perspective(900px) rotateX(${rx.toFixed(2)}deg) rotateY(${ry.toFixed(2)}deg) translateZ(2px)`;
    });
    card.addEventListener("mouseleave", () => {
      card.style.transform = "";
    });
  });
}
