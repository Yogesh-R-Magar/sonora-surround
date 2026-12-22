/**
 * Zero-Install Local Wi-Fi Speaker Receiver (Browser / Smart TV / Tablet / Phone fallback).
 * Receives 20-byte-header binary PCM16 frames over local WebSocket, runs NTP-style clock sync,
 * and schedules synchronized Web Audio playback with per-speaker Bluetooth delay compensation.
 */
(function () {
  "use strict";

  let ws = null;
  let audioCtx = null;
  let speakerId = null;
  let mySpeaker = null;
  let roles = {};
  let bufferMs = 120;
  let delayOffsetMs = 0;

  // NTP sliding-window clock sync state (keeps lowest-RTT samples)
  const syncSamples = [];
  let clockOffsetMs = 0; // localMs + clockOffsetMs ~= serverMs
  let lastRttMs = 0;
  let nextPlayAudioTime = 0;
  let pingTimer = null;

  const joinBtn = document.getElementById("joinBtn");
  const nameInput = document.getElementById("deviceNameInput");
  const btToggle = document.getElementById("btToggle");
  const roleSelect = document.getElementById("myRoleSelect");
  const delaySlider = document.getElementById("myDelaySlider");
  const delayVal = document.getElementById("myDelayVal");
  const vuOrb = document.getElementById("vuOrb");

  // Suggest friendly device name
  const ua = navigator.userAgent;
  if (/Android/i.test(ua)) nameInput.value = "Android Browser Speaker";
  else if (/TV|SmartTV|Web0S|Tizen/i.test(ua)) nameInput.value = "Living Room TV";
  else if (/iPhone|iPad/i.test(ua)) nameInput.value = "Mobile Speaker";
  else nameInput.value = "Laptop Speaker";

  function send(obj) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(obj));
    }
  }

  function startAudio() {
    if (!audioCtx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      audioCtx = new AC({ sampleRate: 48000, latencyHint: "interactive" });
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume();
    }
    nextPlayAudioTime = 0;
  }

  function connect() {
    startAudio();
    const name = encodeURIComponent(nameInput.value.trim() || "Wi-Fi Speaker");
    const isBt = btToggle.checked;
    const output = encodeURIComponent(isBt ? "Paired Bluetooth Speaker" : "Device Speaker");
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${location.host}/ws?type=web&name=${name}&output=${output}&bt=${isBt ? "1" : "0"}`;

    ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";

    ws.onopen = () => {
      document.getElementById("statusText").textContent = "SYNCED ON LOCAL WI-FI";
      document.getElementById("statusText").style.color = "var(--accent-emerald)";
      document.getElementById("setupPanel").style.display = "none";
      document.getElementById("consolePanel").style.display = "block";
      sendClockPing();
      pingTimer = setInterval(sendClockPing, 1800);
    };

    ws.onmessage = (ev) => {
      if (typeof ev.data === "string") {
        handleControlMessage(JSON.parse(ev.data));
      } else {
        handleBinaryAudioFrame(ev.data);
      }
    };

    ws.onclose = () => {
      clearInterval(pingTimer);
      document.getElementById("statusText").textContent = "DISCONNECTED";
      document.getElementById("statusText").style.color = "var(--accent-amber)";
      document.getElementById("setupPanel").style.display = "block";
      document.getElementById("consolePanel").style.display = "none";
    };
  }

  function sendClockPing() {
    send({ type: "clock_ping", t0: Date.now(), rtt_ms: lastRttMs });
  }

  function handleControlMessage(msg) {
    if (msg.type === "clock_pong") {
      const t3 = Date.now();
      const rtt = Math.max(0, t3 - msg.t0);
      const offset = ((msg.t1 - msg.t0) + (msg.t2 - t3)) * 0.5;
      lastRttMs = rtt;
      syncSamples.push({ rtt, offset });
      if (syncSamples.length > 10) syncSamples.shift();
      // Pick the sample with minimum RTT for lowest Wi-Fi jitter
      const best = syncSamples.reduce((a, b) => (b.rtt < a.rtt ? b : a));
      clockOffsetMs = best.offset;
      document.getElementById("rttVal").textContent = `${rtt.toFixed(0)} ms`;
      return;
    }

    if (msg.type === "welcome") {
      speakerId = msg.speaker_id;
      bufferMs = msg.buffer_ms || 120;
      applyRoomState(msg.room);
      return;
    }

    if (msg.type === "state") {
      applyRoomState(msg.room);
    }
  }

  function applyRoomState(room) {
    if (!room) return;
    bufferMs = room.buffer_ms || 120;
    roles = room.roles || {};
    mySpeaker = (room.speakers || []).find((s) => s.id === speakerId) || null;

    if (roleSelect.options.length === 0) {
      roleSelect.innerHTML = Object.entries(roles)
        .map(([k, v]) => `<option value="${k}">${v.label}</option>`)
        .join("");
    }

    if (mySpeaker) {
      roleSelect.value = mySpeaker.role;
      delayOffsetMs = Math.round(mySpeaker.delay_ms || 0);
      delaySlider.value = delayOffsetMs;
      delayVal.textContent = `${delayOffsetMs >= 0 ? "+" : ""}${delayOffsetMs} ms`;
      document.getElementById("roleShort").textContent = roles[mySpeaker.role]?.short || "SPK";
      document.getElementById("roleLabel").textContent = roles[mySpeaker.role]?.label || mySpeaker.role;
    }
  }

  function handleBinaryAudioFrame(arrayBuffer) {
    if (!audioCtx || audioCtx.state !== "running" || arrayBuffer.byteLength <= 20) return;

    const view = new DataView(arrayBuffer);
    if (view.getUint8(0) !== 0x53 || view.getUint8(1) !== 0x4e) return; // "SN"

    const ptsHigh = view.getUint32(6, false);
    const ptsLow = view.getUint32(10, false);
    const serverPtsMs = ptsHigh * 4294967296 + ptsLow;
    const sampleRate = view.getUint32(14, false) || 48000;
    const sampleCount = (arrayBuffer.byteLength - 20) / 2;

    const pcm = new Int16Array(arrayBuffer, 20, sampleCount);
    const audioBuf = audioCtx.createBuffer(1, sampleCount, sampleRate);
    const channel = audioBuf.getChannelData(0);

    let sumSq = 0;
    for (let i = 0; i < sampleCount; i++) {
      const f = pcm[i] / 32768.0;
      channel[i] = f;
      sumSq += f * f;
    }

    // Compute exact local target AudioContext time using NTP clock offset + jitter buffer + user offset
    const targetLocalWallMs = serverPtsMs - clockOffsetMs + bufferMs - delayOffsetMs;
    const deltaSec = (targetLocalWallMs - Date.now()) / 1000.0;
    const idealAudioTime = audioCtx.currentTime + deltaSec;
    const frameDur = sampleCount / sampleRate;

    let playAt = nextPlayAudioTime;
    const driftMs = (playAt - idealAudioTime) * 1000.0;

    if (playAt < audioCtx.currentTime - 0.02 || Math.abs(driftMs) > 35) {
      // Snap cleanly when starting or after a Wi-Fi hiccup
      playAt = Math.max(audioCtx.currentTime + 0.015, idealAudioTime);
    } else if (Math.abs(driftMs) > 4) {
      // Gentle micro-nudge to hold tight sync without audible clicks
      playAt -= Math.sign(driftMs) * 0.0008;
    }

    const src = audioCtx.createBufferSource();
    src.buffer = audioBuf;
    src.connect(audioCtx.destination);
    src.start(playAt);
    nextPlayAudioTime = playAt + frameDur;

    // Update live VU orb & drift readout
    const rms = Math.sqrt(sumSq / sampleCount);
    const energy = Math.min(1, rms * 3.2);
    vuOrb.style.boxShadow = `0 0 ${Math.round(14 + energy * 48)}px rgba(245, 158, 11, ${(0.1 + energy * 0.45).toFixed(2)})`;
    document.getElementById("driftVal").textContent = `${Math.round(driftMs)} ms`;
    document.getElementById("rateVal").textContent = `${(sampleRate / 1000).toFixed(0)} kHz`;
  }

  joinBtn.onclick = connect;

  btToggle.onchange = () => {
    delayOffsetMs = btToggle.checked ? 180 : 0;
    delaySlider.value = delayOffsetMs;
    delayVal.textContent = `${delayOffsetMs >= 0 ? "+" : ""}${delayOffsetMs} ms`;
  };

  roleSelect.onchange = () => {
    send({ type: "update_speaker", id: speakerId, role: roleSelect.value, snap_position: true });
  };

  delaySlider.oninput = () => {
    delayOffsetMs = Number(delaySlider.value);
    delayVal.textContent = `${delayOffsetMs >= 0 ? "+" : ""}${delayOffsetMs} ms`;
    send({ type: "update_speaker", id: speakerId, delay_ms: delayOffsetMs });
  };

  document.getElementById("nudgeMinusBtn").onclick = () => {
    delaySlider.value = Math.max(-250, Number(delaySlider.value) - 5);
    delaySlider.oninput();
  };
  document.getElementById("nudgePlusBtn").onclick = () => {
    delaySlider.value = Math.min(450, Number(delaySlider.value) + 5);
    delaySlider.oninput();
  };

  document.getElementById("disconnectBtn").onclick = () => {
    if (ws) ws.close();
  };
})();
