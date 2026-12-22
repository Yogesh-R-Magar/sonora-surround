# Sonora Local — Multi-Speaker Surround Sound (Android & Windows)

Turn your **Windows laptop speakers, paired Bluetooth speakers, HDMI TV, and Android phones** into a synchronized **5.1 / 7.1 + 8D Spatial Surround Sound** system — **100% offline over local Wi-Fi or a Mobile Hotspot (zero cloud, zero internet required)**.

## How It Works

```
  Any Windows Music (Spotify, YouTube, VLC, Netflix, Games)
                         │
            WASAPI Loopback Capture (48 kHz)
                         │
       ┌─────────────────┴──────────────────┐
       ▼                                    ▼
  5.1 / 7.1 & 2D Room Map DSP        UDP Beacon (8766)
  (Front L/R, Center, Rear,          + Local Wi-Fi WebSocket (8765)
   Subwoofer 110Hz, 8D Orbit)        + NTP Millisecond Clock Sync
       │                                    │
       ▼                                    ▼
  Local Windows Outputs              Android Phones / Tablets / TVs
  • Laptop Built-in Speaker          • Phone Speaker (AudioTrack)
  • Paired Bluetooth Speaker(s)      • Paired Bluetooth Speaker (auto-detected)
  • HDMI TV / USB DAC                • Smart TV / Browser (/speaker)
  (Per-speaker ms delay alignment)   (Per-speaker ms delay alignment)
```

---

## 1. Run the Windows Host (1-Click)

1. Make sure **Python 3.10+** is installed on Windows.
2. Pair any Bluetooth speaker(s) you want to drive from your PC in **Windows Settings → Bluetooth & devices**.
3. Double-click **`windows-host\start-windows.bat`** (or run `python server.py` inside `windows-host/`).
4. Your browser opens **`http://localhost:8765`** — the **Sonora Local Studio Console**.
5. **Play Spotify or YouTube Music:**
   - **YouTube Music / Spotify Web (Recommended — works on every PC with zero drivers):** Open `music.youtube.com` or `open.spotify.com` in Chrome/Edge, then in Sonora Studio click **Capture YouTube / Spotify Tab**, select that browser tab, and check **"Also share tab audio"**. Watch the **INPUT** meter turn green!
   - **Spotify Desktop App / VLC / Games:** Click **Capture Windows System Audio** (and pick your active Windows playback device from the dropdown if needed).
   - **Downloaded Songs:** Click **Play MP3 / WAV File** to play any local audio file straight into the surround mix.
6. Under **Windows Local Outputs**, click **Add** next to your Laptop Speaker, Bluetooth Speaker, and/or HDMI TV to route independent surround channels to each one simultaneously.

> **Firewall tip:** When Windows Defender Firewall prompts on first launch, allow Python on **Private networks** (TCP port `8765` and UDP port `8766`) so Android phones can discover and connect to your PC.

> **No Wi-Fi router? Use a Mobile Hotspot!** Turn on your Android phone's Mobile Hotspot and connect your Windows laptop (and other phones) to it — Sonora works with zero internet data!

---

## 2. Install the Native Android App (Kotlin)

1. Open the **`android-app/`** folder in **Android Studio** (Jellyfish / Ladybug or newer).
2. Wait for Gradle sync, then click **Run** (or run `./gradlew assembleDebug`) to install **Sonora Local** on your Android phone(s).
3. Connect your Android phone(s) to the same Wi-Fi (or Mobile Hotspot) as your Windows PC.
4. Open **Sonora Local** on Android:
   - Your Windows PC appears automatically under **Nearby Windows Hosts** — tap **Join**.
   - Or tap **Connect Phone / TV** on Windows and scan the offline QR code (`sonora://join?host=...`).
5. **Using a Bluetooth speaker with your Android phone:**
   - Tap the **Bluetooth** button inside the app to pair/connect your Bluetooth speaker in Android Settings.
   - Sonora automatically detects the connected Bluetooth speaker, displays its name, and applies **+180 ms Bluetooth latency compensation** (+60 ms for BLE Audio).

### Zero-Install Mode (Smart TVs, Tablets, Extra Laptops, Quick Phone Test)
On any device with a browser on the same Wi-Fi, scan the **Browser / Smart TV** QR code in the Windows Studio Console or visit:
```
http://<YOUR-WINDOWS-LAN-IP>:8765/speaker
```

---

## 3. Calibrating Bluetooth Latency to Zero Echo

Bluetooth speakers naturally buffer audio by ~150–220 ms. To lock every speaker in phase:
1. Switch the audio source to **Sync Calibration Pulse (Click + Sub)** in the Studio Console.
2. Adjust each Bluetooth speaker's **Sync Delay Offset** slider (`-5 ms` / `+5 ms` nudges) until the click sounds like a single crisp beat across all speakers.
3. Click **Save** under **Saved Room Setups** to store your calibrated room layout locally in `windows-host/presets.json`.
