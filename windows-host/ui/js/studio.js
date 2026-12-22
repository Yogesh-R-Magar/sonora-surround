/**
 * Sonora Local Studio Controller — Host Web UI Logic.
 * Supports:
 *   - 1-click Browser Tab Audio Capture (YouTube Music / Spotify Web via getDisplayMedia)
 *   - Local MP3 / WAV / FLAC song player routed straight to the surround engine
 *   - Windows System Audio (WASAPI Loopback) with selectable capture device
 *   - Live Input Signal VU meter + 2D Room Map + Local Windows multi-output routing
 */
(function () {
  "use strict";

  let ws = null;
  let room = null;
  let hostInfo = null;
  let qrMode = "android";
  let moveThrottle = 0;

  // Browser audio uplink state (for YouTube Music / Spotify Web tab capture & local song files)
  let uplinkCtx = null;
  let uplinkProcessor = null;
  let uplinkSilentGain = null;
  let tabStream = null;
  let tabSourceNode = null;
  let fileSourceNode = null;
  let fileObjectUrl = null;

  const canvasEl = document.getElementById("roomCanvas");
  const roomMap = new window.RoomMapCanvas(canvasEl, {
    onDragSourceStart: () => {
      if (room && room.orbit_mode !== "manual") {
        send({ type: "update_room", orbit_mode: "manual" });
      }
    },
    onMoveSource: (x, y, forceManual) => {
      const now = performance.now();
      if (!forceManual && now - moveThrottle < 30) return;
      moveThrottle = now;
      const msg = { type: "update_room", source_x: x, source_y: y };
      if (forceManual) msg.orbit_mode = "manual";
      send(msg);
    },
    onMoveSpeaker: (id, x, y) => {
      const now = performance.now();
      if (now - moveThrottle < 35) return;
      moveThrottle = now;
      send({ type: "update_speaker", id, x, y });
    },
  });

  function send(obj) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(obj));
    }
  }

  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("visible");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.remove("visible"), 4500);
  }

  // ---------------- Browser Stereo PCM16 Uplink (YouTube Music / Spotify Web / MP3) ----------------

  function ensureUplinkGraph() {
    if (!uplinkCtx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      uplinkCtx = new AC({ sampleRate: 48000 });
      uplinkProcessor = uplinkCtx.createScriptProcessor(1024, 2, 2);
      uplinkSilentGain = uplinkCtx.createGain();
      uplinkSilentGain.gain.value = 0;

      uplinkProcessor.onaudioprocess = (ev) => {
        if (!ws || ws.readyState !== WebSocket.OPEN) return;
        if (!room || (room.source_mode !== "browser_tab" && room.source_mode !== "local_file")) return;

        const left = ev.inputBuffer.getChannelData(0);
        const right = ev.inputBuffer.numberOfChannels > 1 ? ev.inputBuffer.getChannelData(1) : left;
        const n = left.length;
        const buf = new ArrayBuffer(8 + n * 4);
        const view = new DataView(buf);
        // 8-byte uplink header: "UP" + uint32 sampleRate + uint8 channels + uint8 pad
        view.setUint8(0, 0x55); // 'U'
        view.setUint8(1, 0x50); // 'P'
        view.setUint32(2, Math.round(uplinkCtx.sampleRate), false);
        view.setUint8(6, 2);
        view.setUint8(7, 0);

        const pcm = new Int16Array(buf, 8, n * 2);
        for (let i = 0; i < n; i++) {
          const l = Math.max(-1, Math.min(1, left[i]));
          const r = Math.max(-1, Math.min(1, right[i]));
          pcm[i * 2] = l < 0 ? l * 32768 : l * 32767;
          pcm[i * 2 + 1] = r < 0 ? r * 32768 : r * 32767;
        }
        ws.send(buf);
      };

      uplinkProcessor.connect(uplinkSilentGain);
      uplinkSilentGain.connect(uplinkCtx.destination);
    }
    if (uplinkCtx.state === "suspended") {
      uplinkCtx.resume();
    }
  }

  function stopTabCapture(notifyServer = false) {
    if (tabSourceNode) {
      try { tabSourceNode.disconnect(); } catch {}
      tabSourceNode = null;
    }
    if (tabStream) {
      tabStream.getTracks().forEach((t) => t.stop());
      tabStream = null;
    }
    const btn = document.getElementById("captureTabBtn");
    btn.textContent = "Capture YouTube / Spotify Tab";
    btn.className = "btn btn-primary";
    if (notifyServer && room && room.source_mode === "browser_tab") {
      send({ type: "update_room", playing: false });
    }
  }

  async function startTabCapture() {
    if (tabStream) {
      stopTabCapture(true);
      showToast("Stopped browser tab audio capture");
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
      showToast("Tab capture requires Chrome or Edge opened at http://localhost:8765");
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getDisplayMedia({
        video: true,
        audio: {
          echoCancellation: false,
          noiseSuppression: false,
          autoGainControl: false,
          channelCount: 2,
        },
        preferCurrentTab: false,
        systemAudio: "include",
      });

      const audioTracks = stream.getAudioTracks();
      if (audioTracks.length === 0) {
        stream.getTracks().forEach((t) => t.stop());
        showToast('No audio captured — make sure "Also share tab audio" (or system audio) is checked!');
        return;
      }

      // Pause local file if it was playing
      const audioEl = document.getElementById("localAudioEl");
      if (!audioEl.paused) audioEl.pause();

      ensureUplinkGraph();
      tabStream = stream;
      tabSourceNode = uplinkCtx.createMediaStreamSource(new MediaStream(audioTracks));
      tabSourceNode.connect(uplinkProcessor);

      const label = audioTracks[0].label || "YouTube / Spotify Tab";
      send({ type: "set_source", mode: "browser_tab", label: `Tab: ${label}` });

      const btn = document.getElementById("captureTabBtn");
      btn.textContent = "Stop Tab Capture";
      btn.className = "btn btn-playing";
      showToast(`Streaming live audio from "${label}" into surround!`);

      audioTracks[0].onended = () => {
        stopTabCapture(true);
        showToast("Browser tab sharing ended");
      };
      // Stop unneeded video track frames? Keep video track alive only if Chrome stops audio without it
      stream.getVideoTracks().forEach((vt) => {
        vt.onended = () => stopTabCapture(true);
      });
    } catch (err) {
      if (err && err.name !== "NotAllowedError") {
        showToast(`Tab capture failed: ${err.message || err}`);
      }
    }
  }

  function handleLocalFilePicked(file) {
    if (!file) return;
    stopTabCapture(false);
    ensureUplinkGraph();

    const audioEl = document.getElementById("localAudioEl");
    if (fileObjectUrl) URL.revokeObjectURL(fileObjectUrl);
    fileObjectUrl = URL.createObjectURL(file);
    audioEl.src = fileObjectUrl;

    if (!fileSourceNode) {
      fileSourceNode = uplinkCtx.createMediaElementSource(audioEl);
      fileSourceNode.connect(uplinkProcessor);
    }

    document.getElementById("localPlayerRow").style.display = "flex";
    document.getElementById("localTrackName").textContent = file.name;
    send({ type: "set_source", mode: "local_file", label: `File: ${file.name}` });
    audioEl.play().catch(() => {});
    showToast(`Playing "${file.name}" through surround speakers`);
  }

  // ---------------- WebSocket & REST Sync ----------------

  function connectWs() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}/ws?type=controller`);

    ws.onopen = () => {
      document.getElementById("connStatus").textContent = "LOCAL HOST ONLINE";
      document.getElementById("connStatus").style.color = "var(--accent-emerald)";
    };

    ws.onmessage = (ev) => {
      const data = JSON.parse(ev.data);
      if (data.type === "state") {
        room = data.room;
        roomMap.setRoom(room);
        renderStudio();
      } else if (data.type === "telemetry") {
        roomMap.updateTelemetry(data.levels, data.source_x, data.source_y);
        updateVuBars(data.levels, data.input_db);
      } else if (data.type === "notice") {
        showToast(data.message);
      }
    };

    ws.onclose = () => {
      document.getElementById("connStatus").textContent = "RECONNECTING...";
      document.getElementById("connStatus").style.color = "var(--accent-amber)";
      setTimeout(connectWs, 1500);
    };
  }

  async function refreshInfo() {
    try {
      const res = await fetch("/api/info");
      hostInfo = await res.json();
      document.getElementById("lanReadout").textContent = `${hostInfo.primary_ip}:${hostInfo.port}`;
      renderLocalDevices();
      renderLoopbackPicker();
      renderQrModal();
    } catch (e) {
      console.error(e);
    }
  }

  async function refreshPresets() {
    try {
      const res = await fetch("/api/presets");
      const data = await res.json();
      renderPresets(data.presets || []);
    } catch (e) {
      console.error(e);
    }
  }

  function updateVuBars(levels, inputDb) {
    for (const [id, db] of Object.entries(levels || {})) {
      const bar = document.querySelector(`[data-vu="${CSS.escape(id)}"]`);
      if (bar) {
        const pct = Math.max(0, Math.min(100, ((db + 56) / 52) * 100));
        bar.style.width = `${pct.toFixed(1)}%`;
      }
    }
    if (typeof inputDb === "number") {
      const inBar = document.getElementById("inputVuBar");
      const inVal = document.getElementById("inputDbVal");
      const pct = Math.max(0, Math.min(100, ((inputDb + 56) / 52) * 100));
      inBar.style.width = `${pct.toFixed(1)}%`;
      if (inputDb <= -55) {
        inVal.textContent = "SILENT";
        inVal.style.color = "var(--text-muted)";
      } else {
        inVal.textContent = `${inputDb.toFixed(0)} dB`;
        inVal.style.color = "var(--accent-emerald)";
      }
    }
  }

  function renderLoopbackPicker() {
    const row = document.getElementById("loopbackPickerRow");
    const sel = document.getElementById("loopbackSelect");
    const lbs = hostInfo?.audio_devices?.loopbacks || [];
    if (lbs.length === 0) {
      row.style.display = "none";
      return;
    }
    row.style.display = "flex";
    const cur = sel.value || String(hostInfo.audio_devices.selected_loopback_index ?? lbs[0].index);
    sel.innerHTML = lbs
      .map((d) => `<option value="${d.index}">${escapeHtml(d.name)} (${d.sample_rate}Hz · ${d.channels}ch)</option>`)
      .join("");
    if ([...sel.options].some((o) => o.value === cur)) sel.value = cur;
  }

  function renderStudio() {
    if (!room) return;

    const playBtn = document.getElementById("playBtn");
    playBtn.textContent = room.playing ? "Pause" : "Start Surround";
    playBtn.className = room.playing ? "btn btn-playing" : "btn btn-primary";

    document.getElementById("sourceSelect").value = room.source_mode;
    document.getElementById("sourceName").textContent = room.source_device_name;

    const sysBtn = document.getElementById("captureSystemBtn");
    sysBtn.className = room.source_mode === "wasapi_loopback" ? "btn btn-playing" : "btn";

    document.getElementById("masterVol").value = Math.round(room.master_volume * 100);
    document.getElementById("masterVolVal").textContent = `${Math.round(room.master_volume * 100)}%`;

    document.querySelectorAll("[data-orbit]").forEach((btn) => {
      btn.classList.toggle("btn-active", btn.dataset.orbit === room.orbit_mode);
    });

    document.getElementById("orbitSpeed").value = Math.round(room.orbit_speed * 100);
    document.getElementById("orbitSpeedVal").textContent = `${room.orbit_speed.toFixed(2)} Hz`;

    document.getElementById("spatialBlend").value = Math.round(room.spatial_blend * 100);
    document.getElementById("spatialBlendVal").textContent = `${Math.round(room.spatial_blend * 100)}%`;

    document.getElementById("spatialSharp").value = Math.round(room.spatial_sharpness * 100);
    document.getElementById("spatialSharpVal").textContent = `${room.spatial_sharpness.toFixed(1)}x`;

    document.getElementById("bufferMs").value = room.buffer_ms;
    document.getElementById("bufferMsVal").textContent = `${room.buffer_ms} ms`;

    renderSpeakerCards();
    renderLocalDevices();
  }

  function renderSpeakerCards() {
    const container = document.getElementById("speakerList");
    const countEl = document.getElementById("speakerCount");
    const speakers = room?.speakers || [];
    countEl.textContent = `${speakers.length} active`;

    if (speakers.length === 0) {
      container.innerHTML = `
        <div class="empty-state">
          <strong>No speakers connected yet</strong>
          <p>Toggle a Windows Laptop / Bluetooth speaker below, or scan the local QR code on your Android phone (or open <code>/speaker</code> in another browser tab to test immediately).</p>
        </div>
      `;
      return;
    }

    const roles = room.roles || {};
    const roleOptions = Object.entries(roles)
      .map(([k, v]) => `<option value="${k}">${v.label}</option>`)
      .join("");

    container.innerHTML = speakers
      .map((s) => {
        const badge =
          s.kind === "android"
            ? `<span class="tag tag-android">Android</span>`
            : s.kind === "windows_bluetooth" || s.kind === "windows_local"
            ? `<span class="tag tag-win">Windows</span>`
            : `<span class="tag tag-web">Wi-Fi Web</span>`;
        const btBadge = s.is_bluetooth ? `<span class="tag tag-bt">Bluetooth</span>` : "";
        const rttText = s.kind === "android" || s.kind === "web" ? `RTT ${s.rtt_ms.toFixed(0)} ms · ` : "";
        const volPct = Math.round(s.volume * 100);
        const delayMs = Math.round(s.delay_ms);

        return `
          <div class="speaker-card" data-sid="${s.id}">
            <div class="speaker-card-top">
              <div>
                <div class="speaker-name">${escapeHtml(s.name)} ${badge} ${btBadge}</div>
                <div class="speaker-meta">${rttText}${escapeHtml(s.output_device || s.kind)}</div>
              </div>
              <div class="speaker-actions">
                <button class="btn btn-sm btn-icon" title="Ping chime" data-action="ping" data-id="${s.id}">Ping</button>
                <button class="btn btn-sm btn-icon ${s.solo ? "btn-active" : ""}" title="Solo" data-action="solo" data-id="${s.id}">S</button>
                <button class="btn btn-sm btn-icon ${s.muted ? "btn-danger" : ""}" title="Mute" data-action="mute" data-id="${s.id}">M</button>
              </div>
            </div>
            <div class="vu-track"><div class="vu-fill" data-vu="${s.id}"></div></div>
            <div class="speaker-controls-grid">
              <div>
                <label class="control-label"><span>Surround Role</span></label>
                <select class="select-input" style="width:100%" data-role-for="${s.id}">
                  ${roleOptions}
                </select>
              </div>
              <div>
                <div class="control-label"><span>Volume</span><span class="mono">${volPct}%</span></div>
                <input type="range" min="0" max="150" value="${volPct}" data-vol-for="${s.id}" />
              </div>
            </div>
            <div style="margin-top:10px">
              <div class="control-label">
                <span>Sync Delay Offset ${s.is_bluetooth ? "(Bluetooth calibration)" : ""}</span>
                <span class="mono">${delayMs >= 0 ? "+" : ""}${delayMs} ms</span>
              </div>
              <input type="range" min="-250" max="450" step="5" value="${delayMs}" data-delay-for="${s.id}" />
            </div>
          </div>
        `;
      })
      .join("");

    speakers.forEach((s) => {
      const sel = container.querySelector(`[data-role-for="${CSS.escape(s.id)}"]`);
      if (sel) {
        sel.value = s.role;
        sel.onchange = () => send({ type: "update_speaker", id: s.id, role: sel.value, snap_position: true });
      }
      const vol = container.querySelector(`[data-vol-for="${CSS.escape(s.id)}"]`);
      if (vol) {
        vol.oninput = () => send({ type: "update_speaker", id: s.id, volume: Number(vol.value) / 100 });
      }
      const dly = container.querySelector(`[data-delay-for="${CSS.escape(s.id)}"]`);
      if (dly) {
        dly.oninput = () => send({ type: "update_speaker", id: s.id, delay_ms: Number(dly.value) });
      }
    });

    container.querySelectorAll("[data-action]").forEach((btn) => {
      btn.onclick = () => {
        const id = btn.dataset.id;
        const sp = speakers.find((x) => x.id === id);
        if (!sp) return;
        if (btn.dataset.action === "ping") send({ type: "ping_speaker", id });
        if (btn.dataset.action === "mute") send({ type: "update_speaker", id, muted: !sp.muted });
        if (btn.dataset.action === "solo") send({ type: "update_speaker", id, solo: !sp.solo });
      };
    });
  }

  function renderLocalDevices() {
    const box = document.getElementById("localDeviceList");
    if (!hostInfo) return;
    const devs = hostInfo.audio_devices?.outputs || [];
    const activeIds = new Set((room?.speakers || []).map((s) => s.id));

    if (devs.length === 0) {
      box.innerHTML = `
        <div class="empty-state" style="padding:14px">
          <strong>Local multi-output audio ready on Windows</strong>
          <p>On Windows, your laptop speaker, paired Bluetooth speakers, and HDMI TV automatically appear here via WASAPI so you can drive all of them at once. You can also connect Android phones or browser tabs right now.</p>
        </div>
      `;
      return;
    }

    box.innerHTML = devs
      .map((d) => {
        const sid = `win_out_${d.index}`;
        const active = activeIds.has(sid);
        return `
          <div class="device-row">
            <div>
              <div style="font-weight:500;font-size:13px">
                ${escapeHtml(d.name)}
                ${d.is_bluetooth ? '<span class="tag tag-bt">Bluetooth</span>' : ""}
                ${d.is_default ? '<span class="tag tag-win">Default</span>' : ""}
              </div>
              <div class="speaker-meta">${d.sample_rate} Hz · ${d.channels}ch ${d.is_bluetooth ? "· Auto +180ms BT offset" : ""}</div>
            </div>
            <button class="btn btn-sm ${active ? "btn-playing" : ""}" data-toggle-local="${d.index}">
              ${active ? "Active" : "Add"}
            </button>
          </div>
        `;
      })
      .join("");

    box.querySelectorAll("[data-toggle-local]").forEach((btn) => {
      btn.onclick = () => {
        const idx = Number(btn.dataset.toggleLocal);
        const dev = devs.find((d) => d.index === idx);
        if (!dev) return;
        send({
          type: "toggle_local_output",
          device_index: dev.index,
          name: dev.name,
          is_bluetooth: dev.is_bluetooth,
        });
      };
    });
  }

  function renderPresets(presets) {
    const list = document.getElementById("presetList");
    if (!presets.length) {
      list.innerHTML = `<div class="speaker-meta" style="padding:6px 2px">No saved local setups yet. Dial in your speakers and click Save.</div>`;
      return;
    }
    list.innerHTML = presets
      .map(
        (p) => `
        <div class="preset-row">
          <div>
            <div style="font-weight:500;font-size:13px">${escapeHtml(p.name)}</div>
            <div class="speaker-meta">${(p.speakers || []).length} speakers · ${escapeHtml(p.orbit_mode)}</div>
          </div>
          <div style="display:flex;gap:6px">
            <button class="btn btn-sm" data-load-preset="${p.id}">Load</button>
            <button class="btn btn-sm btn-danger" data-del-preset="${p.id}">×</button>
          </div>
        </div>
      `
      )
      .join("");

    list.querySelectorAll("[data-load-preset]").forEach((b) => {
      b.onclick = () => {
        const p = presets.find((x) => x.id === b.dataset.loadPreset);
        if (p) {
          send({ type: "apply_preset", preset: p });
          showToast(`Loaded "${p.name}"`);
        }
      };
    });

    list.querySelectorAll("[data-del-preset]").forEach((b) => {
      b.onclick = async () => {
        await fetch(`/api/presets/${b.dataset.delPreset}`, { method: "DELETE" });
        refreshPresets();
      };
    });
  }

  function renderQrModal() {
    if (!hostInfo) return;
    const targetUrl = qrMode === "android" ? hostInfo.android_deep_link : hostInfo.speaker_url;
    document.getElementById("qrTargetBox").innerHTML = window.SonoraQR.renderQrSvg(targetUrl);
    document.getElementById("qrUrlText").textContent = targetUrl;
    document.getElementById("qrModeAndroid").classList.toggle("btn-active", qrMode === "android");
    document.getElementById("qrModeWeb").classList.toggle("btn-active", qrMode === "web");
    document.getElementById("qrHint").textContent =
      qrMode === "android"
        ? "Open the Sonora Android app on the same Wi-Fi or Phone Hotspot — it auto-discovers this PC, or scan this QR / enter the IP."
        : "Scan with any Smart TV, tablet, laptop, or phone camera to join instantly in the browser as a synced surround speaker.";
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // ---------------- Bind Static Controls ----------------
  document.getElementById("captureTabBtn").onclick = startTabCapture;

  document.getElementById("captureSystemBtn").onclick = () => {
    stopTabCapture(false);
    const sel = document.getElementById("loopbackSelect");
    const devIdx = sel && sel.value ? Number(sel.value) : null;
    send({ type: "set_source", mode: "wasapi_loopback", device_index: devIdx });
  };

  document.getElementById("applyLoopbackBtn").onclick = () => {
    stopTabCapture(false);
    const sel = document.getElementById("loopbackSelect");
    const devIdx = sel && sel.value ? Number(sel.value) : null;
    send({ type: "set_source", mode: "wasapi_loopback", device_index: devIdx });
  };

  document.getElementById("localFileInput").onchange = (e) => {
    const file = e.target.files && e.target.files[0];
    if (file) handleLocalFilePicked(file);
  };

  document.getElementById("playBtn").onclick = () => {
    send({ type: "update_room", playing: !(room && room.playing) });
  };

  document.getElementById("sourceSelect").onchange = (e) => {
    const val = e.target.value;
    if (val === "browser_tab") {
      startTabCapture();
    } else if (val === "local_file") {
      document.getElementById("localFileInput").click();
    } else if (val === "wasapi_loopback") {
      stopTabCapture(false);
      const sel = document.getElementById("loopbackSelect");
      const devIdx = sel && sel.value ? Number(sel.value) : null;
      send({ type: "set_source", mode: "wasapi_loopback", device_index: devIdx });
    } else {
      stopTabCapture(false);
      send({ type: "set_source", mode: val });
    }
  };

  document.getElementById("sweepBtn").onclick = () => {
    send({ type: "sweep_ping_all" });
    showToast("Playing sequential surround chime across all speakers");
  };

  document.getElementById("masterVol").oninput = (e) => {
    send({ type: "update_room", master_volume: Number(e.target.value) / 100 });
  };

  document.querySelectorAll("[data-orbit]").forEach((btn) => {
    btn.onclick = () => send({ type: "update_room", orbit_mode: btn.dataset.orbit });
  });

  document.getElementById("orbitSpeed").oninput = (e) => {
    send({ type: "update_room", orbit_speed: Number(e.target.value) / 100 });
  };

  document.getElementById("spatialBlend").oninput = (e) => {
    send({ type: "update_room", spatial_blend: Number(e.target.value) / 100 });
  };

  document.getElementById("spatialSharp").oninput = (e) => {
    send({ type: "update_room", spatial_sharpness: Number(e.target.value) / 100 });
  };

  document.getElementById("bufferMs").oninput = (e) => {
    send({ type: "update_room", buffer_ms: Number(e.target.value) });
  };

  document.getElementById("refreshDevicesBtn").onclick = () => {
    refreshInfo();
    showToast("Refreshed local audio outputs");
  };

  document.getElementById("savePresetBtn").onclick = async () => {
    const input = document.getElementById("presetNameInput");
    const name = input.value.trim();
    if (!name) return showToast("Enter a setup name first");
    const res = await fetch("/api/presets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    if (res.ok) {
      input.value = "";
      showToast(`Saved "${name}" locally`);
      refreshPresets();
    }
  };

  const modal = document.getElementById("qrModal");
  document.getElementById("openQrBtn").onclick = () => {
    refreshInfo();
    modal.classList.add("open");
  };
  document.getElementById("closeQrBtn").onclick = () => modal.classList.remove("open");
  modal.onclick = (e) => {
    if (e.target === modal) modal.classList.remove("open");
  };
  document.getElementById("qrModeAndroid").onclick = () => {
    qrMode = "android";
    renderQrModal();
  };
  document.getElementById("qrModeWeb").onclick = () => {
    qrMode = "web";
    renderQrModal();
  };
  document.getElementById("copyQrUrlBtn").onclick = async () => {
    const text = document.getElementById("qrUrlText").textContent;
    try {
      await navigator.clipboard.writeText(text);
      showToast("Copied local link");
    } catch {
      showToast(text);
    }
  };

  connectWs();
  refreshInfo();
  refreshPresets();
})();
