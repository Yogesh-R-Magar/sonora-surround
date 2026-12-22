package com.sonora.surround.network

import com.sonora.surround.audio.BinaryFrameParser
import com.sonora.surround.audio.OutputRouteInfo
import com.sonora.surround.audio.SyncAudioPlayer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import org.json.JSONObject
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

data class SpeakerSessionState(
    val connected: Boolean = false,
    val connecting: Boolean = false,
    val hostAddress: String = "",
    val roomName: String = "Sonora Local Studio",
    val speakerId: String = "",
    val role: String = "front_left",
    val roleLabel: String = "Front Left",
    val roleShort: String = "FL",
    val delayMs: Int = 0,
    val muted: Boolean = false,
    val rttMs: Long = 0,
    val driftMs: Long = 0,
    val sampleRate: Int = 48000,
    val vuEnergy: Float = 0f,
    val errorMessage: String? = null
)

val SURROUND_ROLE_LIST = listOf(
    Triple("front_left", "FL", "Front Left"),
    Triple("front_right", "FR", "Front Right"),
    Triple("center", "C", "Center (Vocals)"),
    Triple("rear_left", "RL", "Rear Left"),
    Triple("rear_right", "RR", "Rear Right"),
    Triple("side_left", "SL", "Side Left"),
    Triple("side_right", "SR", "Side Right"),
    Triple("subwoofer", "SUB", "Subwoofer (Bass)"),
    Triple("full", "FULL", "Full Range")
)

/**
 * Manages the local WebSocket session between the Android device and the Windows Sonora Host.
 */
class SurroundClient(private val scope: CoroutineScope) {
    private val httpClient = OkHttpClient.Builder()
        .pingInterval(15, TimeUnit.SECONDS)
        .connectTimeout(5, TimeUnit.SECONDS)
        .build()

    private val clockSync = ClockSync()
    private val _state = MutableStateFlow(SpeakerSessionState())
    val state: StateFlow<SpeakerSessionState> = _state.asStateFlow()

    private val audioPlayer = SyncAudioPlayer(clockSync) { energy, driftMs, rate ->
        val cur = _state.value
        _state.value = cur.copy(
            vuEnergy = energy,
            driftMs = driftMs,
            sampleRate = rate,
            rttMs = clockSync.lastRttMs
        )
    }

    private var webSocket: WebSocket? = null
    private var pingJob: Job? = null

    fun connect(host: String, port: Int, deviceName: String, route: OutputRouteInfo) {
        disconnect()
        clockSync.reset()

        val initialDelay = route.suggestedDelayMs
        audioPlayer.setUserDelayOffsetMs(initialDelay)

        _state.value = SpeakerSessionState(
            connecting = true,
            hostAddress = "$host:$port",
            delayMs = initialDelay
        )

        val encName = URLEncoder.encode(deviceName.ifBlank { "Android Speaker" }, "UTF-8")
        val encOut = URLEncoder.encode(route.deviceName, "UTF-8")
        val btFlag = if (route.isBluetooth) "1" else "0"
        val wsUrl = "ws://$host:$port/ws?type=android&name=$encName&output=$encOut&bt=$btFlag"

        val request = Request.Builder().url(wsUrl).build()
        webSocket = httpClient.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(ws: WebSocket, response: Response) {
                audioPlayer.start(48000)
                _state.value = _state.value.copy(connected = true, connecting = false, errorMessage = null)
                startClockPingLoop(ws)
            }

            override fun onMessage(ws: WebSocket, text: String) {
                handleControlText(text)
            }

            override fun onMessage(ws: WebSocket, bytes: ByteString) {
                val frame = BinaryFrameParser.parse(bytes.toByteArray()) ?: return
                audioPlayer.enqueue(frame)
            }

            override fun onClosing(ws: WebSocket, code: Int, reason: String) {
                ws.close(1000, null)
            }

            override fun onClosed(ws: WebSocket, code: Int, reason: String) {
                cleanupConnection(null)
            }

            override fun onFailure(ws: WebSocket, t: Throwable, response: Response?) {
                cleanupConnection(t.message ?: "Unable to reach Windows host over Wi-Fi")
            }
        })
    }

    private fun startClockPingLoop(ws: WebSocket) {
        pingJob?.cancel()
        pingJob = scope.launch(Dispatchers.IO) {
            while (isActive) {
                val ping = JSONObject()
                    .put("type", "clock_ping")
                    .put("t0", System.currentTimeMillis())
                    .put("rtt_ms", clockSync.lastRttMs)
                ws.send(ping.toString())
                delay(1800)
            }
        }
    }

    private fun handleControlText(text: String) {
        try {
            val obj = JSONObject(text)
            when (obj.optString("type")) {
                "clock_pong" -> {
                    val t3 = System.currentTimeMillis()
                    clockSync.recordPong(
                        t0 = obj.optLong("t0"),
                        t1 = obj.optLong("t1"),
                        t2 = obj.optLong("t2"),
                        t3 = t3
                    )
                    _state.value = _state.value.copy(rttMs = clockSync.lastRttMs)
                }

                "welcome" -> {
                    val spkId = obj.optString("speaker_id")
                    val bufMs = obj.optInt("buffer_ms", 120)
                    audioPlayer.setBufferTargetMs(bufMs)
                    _state.value = _state.value.copy(speakerId = spkId)
                    obj.optJSONObject("room")?.let { applyRoomJson(it, spkId) }
                }

                "state" -> {
                    obj.optJSONObject("room")?.let { applyRoomJson(it, _state.value.speakerId) }
                }
            }
        } catch (_: Exception) {
        }
    }

    private fun applyRoomJson(room: JSONObject, myId: String) {
        val roomName = room.optString("room_name", "Sonora Local Studio")
        val bufMs = room.optInt("buffer_ms", 120)
        audioPlayer.setBufferTargetMs(bufMs)

        val speakers = room.optJSONArray("speakers") ?: return
        for (i in 0 until speakers.length()) {
            val sp = speakers.optJSONObject(i) ?: continue
            if (sp.optString("id") == myId) {
                val roleKey = sp.optString("role", "full")
                val delayMs = sp.optDouble("delay_ms", 0.0).toInt()
                val muted = sp.optBoolean("muted", false)
                audioPlayer.setUserDelayOffsetMs(delayMs)

                val meta = SURROUND_ROLE_LIST.firstOrNull { it.first == roleKey }
                    ?: Triple(roleKey, "SPK", roleKey)
                _state.value = _state.value.copy(
                    roomName = roomName,
                    role = roleKey,
                    roleShort = meta.second,
                    roleLabel = meta.third,
                    delayMs = delayMs,
                    muted = muted
                )
                break
            }
        }
    }

    fun updateRole(roleKey: String) {
        val id = _state.value.speakerId.ifBlank { return }
        val payload = JSONObject()
            .put("type", "update_speaker")
            .put("id", id)
            .put("role", roleKey)
            .put("snap_position", true)
        webSocket?.send(payload.toString())
    }

    fun updateDelayMs(delayMs: Int) {
        val clamped = delayMs.coerceIn(-250, 450)
        audioPlayer.setUserDelayOffsetMs(clamped)
        _state.value = _state.value.copy(delayMs = clamped)
        val id = _state.value.speakerId.ifBlank { return }
        val payload = JSONObject()
            .put("type", "update_speaker")
            .put("id", id)
            .put("delay_ms", clamped)
        webSocket?.send(payload.toString())
    }

    fun toggleMute() {
        val id = _state.value.speakerId.ifBlank { return }
        val nextMuted = !_state.value.muted
        val payload = JSONObject()
            .put("type", "update_speaker")
            .put("id", id)
            .put("muted", nextMuted)
        webSocket?.send(payload.toString())
    }

    fun notifyOutputRouteChanged(route: OutputRouteInfo, autoApplyDelay: Boolean = true) {
        val ws = webSocket ?: return
        val nextDelay = if (autoApplyDelay) route.suggestedDelayMs else _state.value.delayMs
        if (autoApplyDelay) {
            audioPlayer.setUserDelayOffsetMs(nextDelay)
            _state.value = _state.value.copy(delayMs = nextDelay)
        }
        val payload = JSONObject()
            .put("type", "speaker_hello")
            .put("output_device", route.deviceName)
            .put("is_bluetooth", route.isBluetooth)
            .put("delay_ms", nextDelay)
        ws.send(payload.toString())
    }

    fun disconnect() {
        pingJob?.cancel()
        pingJob = null
        webSocket?.close(1000, "User disconnected")
        webSocket = null
        audioPlayer.stop()
        _state.value = SpeakerSessionState()
    }

    private fun cleanupConnection(err: String?) {
        pingJob?.cancel()
        pingJob = null
        webSocket = null
        audioPlayer.stop()
        _state.value = SpeakerSessionState(connected = false, connecting = false, errorMessage = err)
    }
}
