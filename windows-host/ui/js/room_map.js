/**
 * Interactive 2D Acoustic Room Map Canvas.
 * Allows dragging speakers and the virtual sound source in real time,
 * renders acoustic ripples, orbit trail, and per-speaker VU energy rings.
 */
class RoomMapCanvas {
  constructor(canvas, callbacks) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.callbacks = callbacks;
    this.room = null;
    this.levels = {};
    this.trail = [];
    this.dragging = null; // { kind: "source" } | { kind: "speaker", id }
    this.pulseTick = 0;

    this._resize();
    window.addEventListener("resize", () => this._resize());
    this._bindPointer();
    this._startLoop();
  }

  setRoom(room) {
    this.room = room;
  }

  updateTelemetry(levels, sx, sy) {
    this.levels = levels || {};
    if (this.room && typeof sx === "number" && typeof sy === "number" && (!this.dragging || this.dragging.kind !== "source")) {
      this.room.source_x = sx;
      this.room.source_y = sy;
      this.trail.push({ x: sx, y: sy });
      if (this.trail.length > 48) this.trail.shift();
    }
  }

  _resize() {
    const rect = this.canvas.parentElement.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.width = Math.max(300, rect.width);
    this.height = Math.max(260, rect.height);
    this.canvas.width = Math.round(this.width * dpr);
    this.canvas.height = Math.round(this.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  _normToPx(nx, ny) {
    const padX = 46;
    const padY = 40;
    const rw = this.width - padX * 2;
    const rh = this.height - padY * 2;
    return {
      x: padX + ((nx + 1) * 0.5) * rw,
      y: padY + ((1 - ny) * 0.5) * rh,
    };
  }

  _pxToNorm(px, py) {
    const padX = 46;
    const padY = 40;
    const rw = this.width - padX * 2;
    const rh = this.height - padY * 2;
    const nx = Math.max(-1, Math.min(1, ((px - padX) / rw) * 2 - 1));
    const ny = Math.max(-1, Math.min(1, 1 - ((py - padY) / rh) * 2));
    return { x: nx, y: ny };
  }

  _bindPointer() {
    const getPos = (e) => {
      const r = this.canvas.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    };

    this.canvas.addEventListener("pointerdown", (e) => {
      if (!this.room) return;
      const p = getPos(e);
      this.canvas.setPointerCapture(e.pointerId);

      // Check virtual sound source hit first
      const sp = this._normToPx(this.room.source_x, this.room.source_y);
      if (Math.hypot(p.x - sp.x, p.y - sp.y) <= 22) {
        this.dragging = { kind: "source" };
        this.callbacks.onDragSourceStart?.();
        return;
      }

      // Check speaker nodes
      for (const s of this.room.speakers || []) {
        const pt = this._normToPx(s.x, s.y);
        if (Math.hypot(p.x - pt.x, p.y - pt.y) <= 24) {
          this.dragging = { kind: "speaker", id: s.id };
          return;
        }
      }

      // Clicking open space moves the sound source there directly in manual mode
      const n = this._pxToNorm(p.x, p.y);
      this.dragging = { kind: "source" };
      this.room.source_x = n.x;
      this.room.source_y = n.y;
      this.callbacks.onMoveSource?.(n.x, n.y, true);
    });

    this.canvas.addEventListener("pointermove", (e) => {
      if (!this.dragging || !this.room) return;
      const p = getPos(e);
      const n = this._pxToNorm(p.x, p.y);

      if (this.dragging.kind === "source") {
        this.room.source_x = n.x;
        this.room.source_y = n.y;
        this.trail.push({ x: n.x, y: n.y });
        if (this.trail.length > 48) this.trail.shift();
        this.callbacks.onMoveSource?.(n.x, n.y, false);
      } else if (this.dragging.kind === "speaker") {
        const sp = (this.room.speakers || []).find((s) => s.id === this.dragging.id);
        if (sp) {
          sp.x = n.x;
          sp.y = n.y;
          this.callbacks.onMoveSpeaker?.(sp.id, n.x, n.y);
        }
      }
    });

    const endDrag = () => {
      this.dragging = null;
    };
    this.canvas.addEventListener("pointerup", endDrag);
    this.canvas.addEventListener("pointercancel", endDrag);
  }

  _startLoop() {
    const draw = () => {
      this.pulseTick += 0.025;
      this._render();
      requestAnimationFrame(draw);
    };
    requestAnimationFrame(draw);
  }

  _render() {
    const ctx = this.ctx;
    const w = this.width;
    const h = this.height;
    ctx.clearRect(0, 0, w, h);

    // Room floorplan frame
    const padX = 46;
    const padY = 40;
    const rw = w - padX * 2;
    const rh = h - padY * 2;
    const cx = padX + rw * 0.5;
    const cy = padY + rh * 0.5;

    ctx.strokeStyle = "rgba(255,255,255,0.08)";
    ctx.lineWidth = 1;
    ctx.strokeRect(padX, padY, rw, rh);

    // Subtle concentric acoustic distance rings around listener sweet spot
    for (let i = 1; i <= 3; i++) {
      ctx.beginPath();
      ctx.ellipse(cx, cy, (rw * 0.16) * i, (rh * 0.16) * i, 0, 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(255,255,255,0.045)";
      ctx.stroke();
    }

    // Zone labels (Front / TV Wall, Rear, Left, Right)
    ctx.fillStyle = "rgba(156,163,175,0.55)";
    ctx.font = '600 10px "JetBrains Mono", monospace';
    ctx.textAlign = "center";
    ctx.fillText("FRONT / SCREEN WALL", cx, padY - 14);
    ctx.fillText("REAR SURROUND", cx, padY + rh + 22);

    // Listener sweet spot marker at center
    ctx.beginPath();
    ctx.arc(cx, cy, 13, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(255,255,255,0.04)";
    ctx.fill();
    ctx.strokeStyle = "rgba(255,255,255,0.18)";
    ctx.stroke();
    ctx.fillStyle = "rgba(209,213,219,0.75)";
    ctx.font = '500 9px "JetBrains Mono", monospace';
    ctx.fillText("YOU", cx, cy + 3);

    if (!this.room) return;

    const src = this._normToPx(this.room.source_x, this.room.source_y);

    // Draw motion trail
    if (this.trail.length > 2) {
      for (let i = 1; i < this.trail.length; i++) {
        const a = this._normToPx(this.trail[i - 1].x, this.trail[i - 1].y);
        const b = this._normToPx(this.trail[i].x, this.trail[i].y);
        const alpha = (i / this.trail.length) * 0.35;
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.strokeStyle = `rgba(245,158,11,${alpha.toFixed(3)})`;
        ctx.lineWidth = 2;
        ctx.stroke();
      }
    }

    // Acoustic wave rings radiating from virtual sound source when playing
    if (this.room.playing) {
      for (let k = 0; k < 2; k++) {
        const phase = (this.pulseTick * 0.65 + k * 0.5) % 1;
        const radius = 14 + phase * 68;
        ctx.beginPath();
        ctx.arc(src.x, src.y, radius, 0, Math.PI * 2);
        ctx.strokeStyle = `rgba(245,158,11,${((1 - phase) * 0.35).toFixed(3)})`;
        ctx.lineWidth = 1.5;
        ctx.stroke();
      }
    }

    // Energy beams from virtual source to active speakers
    const roles = this.room.roles || {};
    for (const sp of this.room.speakers || []) {
      const pt = this._normToPx(sp.x, sp.y);
      const db = this.levels[sp.id] ?? sp.level_db ?? -60;
      const energy = Math.max(0, Math.min(1, (db + 54) / 48));

      if (energy > 0.03 && !sp.muted) {
        ctx.beginPath();
        ctx.moveTo(src.x, src.y);
        ctx.lineTo(pt.x, pt.y);
        ctx.strokeStyle = sp.is_bluetooth
          ? `rgba(56,189,248,${(0.08 + energy * 0.34).toFixed(3)})`
          : `rgba(16,185,129,${(0.08 + energy * 0.34).toFixed(3)})`;
        ctx.lineWidth = 1 + energy * 2.2;
        ctx.stroke();
      }
    }

    // Draw speakers
    for (const sp of this.room.speakers || []) {
      const pt = this._normToPx(sp.x, sp.y);
      const db = this.levels[sp.id] ?? sp.level_db ?? -60;
      const energy = sp.muted ? 0 : Math.max(0, Math.min(1, (db + 54) / 48));
      const roleShort = roles[sp.role]?.short || "SPK";

      // Reactive acoustic aura
      if (energy > 0.04) {
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, 19 + energy * 16, 0, Math.PI * 2);
        ctx.fillStyle = sp.is_bluetooth
          ? `rgba(56,189,248,${(energy * 0.24).toFixed(3)})`
          : `rgba(16,185,129,${(energy * 0.24).toFixed(3)})`;
        ctx.fill();
      }

      // Speaker hardware puck
      ctx.beginPath();
      ctx.arc(pt.x, pt.y, 18, 0, Math.PI * 2);
      ctx.fillStyle = sp.muted ? "#181a20" : "#1f242e";
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = sp.muted
        ? "rgba(239,68,68,0.55)"
        : sp.is_bluetooth
        ? "#38bdf8"
        : "#10b981";
      ctx.stroke();

      // Role abbreviation inside puck
      ctx.fillStyle = sp.muted ? "#9ca3af" : "#f9fafb";
      ctx.font = '700 10px "JetBrains Mono", monospace';
      ctx.textAlign = "center";
      ctx.fillText(roleShort, pt.x, pt.y + 3.5);

      // Speaker name label below puck
      ctx.fillStyle = "#d1d5db";
      ctx.font = '500 11px "Inter", sans-serif';
      const label = sp.name.length > 18 ? sp.name.slice(0, 17) + "…" : sp.name;
      ctx.fillText(label, pt.x, pt.y + 31);
    }

    // Virtual Sound Source Orb
    ctx.beginPath();
    ctx.arc(src.x, src.y, 12, 0, Math.PI * 2);
    ctx.fillStyle = "#f59e0b";
    ctx.fill();
    ctx.lineWidth = 3;
    ctx.strokeStyle = "rgba(12,13,16,0.85)";
    ctx.stroke();

    ctx.fillStyle = "#fef3c7";
    ctx.font = '700 9px "JetBrains Mono", monospace';
    ctx.textAlign = "center";
    ctx.fillText("SOUND", src.x, src.y - 17);
  }
}

window.RoomMapCanvas = RoomMapCanvas;
