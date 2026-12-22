package com.sonora.surround.network

import android.content.Context
import android.net.wifi.WifiManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.SocketTimeoutException

data class DiscoveredHost(
    val hostName: String,
    val roomName: String,
    val ip: String,
    val port: Int,
    val speakerCount: Int,
    val playing: Boolean,
    val lastSeenMs: Long
)

/**
 * Listens on UDP port 8766 for Sonora Windows Host LAN beacons and sends active
 * SONORA_DISCOVER broadcast probes so PCs on the same Wi-Fi or Phone Hotspot appear automatically.
 */
class DiscoveryClient(
    private val context: Context,
    private val discoveryPort: Int = 8766
) {
    private val _hosts = MutableStateFlow<List<DiscoveredHost>>(emptyList())
    val hosts: StateFlow<List<DiscoveredHost>> = _hosts.asStateFlow()

    private val seen = LinkedHashMap<String, DiscoveredHost>()
    private var listenJob: Job? = null
    private var probeJob: Job? = null
    private var socket: DatagramSocket? = null
    private var multicastLock: WifiManager.MulticastLock? = null

    fun start(scope: CoroutineScope) {
        if (listenJob != null) return

        val wifi = context.applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
        multicastLock = wifi?.createMulticastLock("sonora_lan_discovery")?.apply {
            setReferenceCounted(false)
            acquire()
        }

        listenJob = scope.launch(Dispatchers.IO) {
            try {
                val sock = DatagramSocket(null).apply {
                    reuseAddress = true
                    broadcast = true
                    soTimeout = 1000
                    bind(InetSocketAddress(discoveryPort))
                }
                socket = sock
                val buf = ByteArray(2048)

                while (isActive) {
                    try {
                        val packet = DatagramPacket(buf, buf.size)
                        sock.receive(packet)
                        val text = String(packet.data, 0, packet.length, Charsets.UTF_8)
                        parseBeacon(text, packet.address?.hostAddress)
                    } catch (_: SocketTimeoutException) {
                        pruneStaleHosts()
                    } catch (_: Exception) {
                        if (!isActive) break
                    }
                }
            } catch (_: Exception) {
            } finally {
                socket?.close()
                socket = null
            }
        }

        probeJob = scope.launch(Dispatchers.IO) {
            val probeBytes = "SONORA_DISCOVER".toByteArray(Charsets.UTF_8)
            while (isActive) {
                try {
                    val s = socket
                    if (s != null && !s.isClosed) {
                        val bcast = InetAddress.getByName("255.255.255.255")
                        s.send(DatagramPacket(probeBytes, probeBytes.size, bcast, discoveryPort))
                    }
                } catch (_: Exception) {
                }
                delay(2500)
            }
        }
    }

    private fun parseBeacon(jsonText: String, senderIp: String?) {
        try {
            val obj = JSONObject(jsonText)
            if (obj.optString("service") != "sonora-local") return
            val ip = senderIp?.takeIf { it.isNotBlank() && !it.startsWith("127.") }
                ?: obj.optString("ip").takeIf { it.isNotBlank() }
                ?: return
            val port = obj.optInt("port", 8765)
            val key = "$ip:$port"
            val entry = DiscoveredHost(
                hostName = obj.optString("host_name", "Windows PC"),
                roomName = obj.optString("room_name", "Sonora Local Studio"),
                ip = ip,
                port = port,
                speakerCount = obj.optInt("speaker_count", 0),
                playing = obj.optBoolean("playing", false),
                lastSeenMs = System.currentTimeMillis()
            )
            synchronized(seen) {
                seen[key] = entry
                _hosts.value = seen.values.toList()
            }
        } catch (_: Exception) {
        }
    }

    private fun pruneStaleHosts() {
        val cutoff = System.currentTimeMillis() - 8000L
        synchronized(seen) {
            val iter = seen.entries.iterator()
            var changed = false
            while (iter.hasNext()) {
                if (iter.next().value.lastSeenMs < cutoff) {
                    iter.remove()
                    changed = true
                }
            }
            if (changed) {
                _hosts.value = seen.values.toList()
            }
        }
    }

    fun stop() {
        probeJob?.cancel()
        probeJob = null
        listenJob?.cancel()
        listenJob = null
        socket?.close()
        socket = null
        try {
            multicastLock?.takeIf { it.isHeld }?.release()
        } catch (_: Exception) {
        }
        multicastLock = null
    }
}
