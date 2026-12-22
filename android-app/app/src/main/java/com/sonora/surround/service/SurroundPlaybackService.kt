package com.sonora.surround.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.net.wifi.WifiManager
import android.os.Binder
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import com.sonora.surround.MainActivity
import com.sonora.surround.audio.BluetoothAudioMonitor
import com.sonora.surround.audio.OutputRouteInfo
import com.sonora.surround.network.SpeakerSessionState
import com.sonora.surround.network.SurroundClient
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

/**
 * Foreground media service keeping Wi-Fi low-latency mode, CPU wake lock,
 * Bluetooth audio monitoring, and synchronized surround playback alive with screen off.
 */
class SurroundPlaybackService : Service() {

    inner class LocalBinder : Binder() {
        fun getService(): SurroundPlaybackService = this@SurroundPlaybackService
    }

    private val binder = LocalBinder()
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    private lateinit var btMonitor: BluetoothAudioMonitor
    private lateinit var surroundClient: SurroundClient

    private var wakeLock: PowerManager.WakeLock? = null
    private var wifiLock: WifiManager.WifiLock? = null
    private var lastRoute: OutputRouteInfo? = null

    val sessionState: StateFlow<SpeakerSessionState>
        get() = surroundClient.state

    val outputRoute: StateFlow<OutputRouteInfo>
        get() = btMonitor.route

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        btMonitor = BluetoothAudioMonitor(this)
        btMonitor.start()
        surroundClient = SurroundClient(serviceScope)

        // Automatically inform the Windows Host whenever a Bluetooth speaker connects/disconnects
        serviceScope.launch {
            btMonitor.route.collectLatest { route ->
                val prev = lastRoute
                lastRoute = route
                if (prev != null && prev != route && surroundClient.state.value.connected) {
                    surroundClient.notifyOutputRouteChanged(route, autoApplyDelay = true)
                }
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder = binder

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            disconnectAndStop()
            return START_NOT_STICKY
        }
        return START_STICKY
    }

    fun connectToHost(host: String, port: Int, deviceName: String) {
        acquireLocks()
        startForeground(NOTIFICATION_ID, buildNotification("Synced with $host:$port"))
        surroundClient.connect(host, port, deviceName, btMonitor.route.value)
    }

    fun updateRole(role: String) = surroundClient.updateRole(role)
    fun updateDelayMs(ms: Int) = surroundClient.updateDelayMs(ms)
    fun toggleMute() = surroundClient.toggleMute()

    fun disconnectAndStop() {
        surroundClient.disconnect()
        releaseLocks()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun acquireLocks() {
        if (wakeLock == null) {
            val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
            wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Sonora::SurroundWakeLock").apply {
                setReferenceCounted(false)
                acquire(6 * 60 * 60 * 1000L) // up to 6 hours
            }
        }
        if (wifiLock == null) {
            val wm = applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
            val mode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                WifiManager.WIFI_MODE_FULL_LOW_LATENCY
            } else {
                @Suppress("DEPRECATION")
                WifiManager.WIFI_MODE_FULL_HIGH_PERF
            }
            wifiLock = wm.createWifiLock(mode, "Sonora::WifiLowLatency").apply {
                setReferenceCounted(false)
                acquire()
            }
        }
    }

    private fun releaseLocks() {
        try {
            wakeLock?.takeIf { it.isHeld }?.release()
        } catch (_: Exception) {
        }
        wakeLock = null
        try {
            wifiLock?.takeIf { it.isHeld }?.release()
        } catch (_: Exception) {
        }
        wifiLock = null
    }

    private fun createNotificationChannel() {
        val mgr = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val channel = NotificationChannel(
            CHANNEL_ID,
            "Sonora Surround Playback",
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = "Keeps local Wi-Fi surround speaker synchronized in the background"
        }
        mgr.createNotificationChannel(channel)
    }

    private fun buildNotification(subtitle: String): Notification {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val stopIntent = PendingIntent.getService(
            this,
            1,
            Intent(this, SurroundPlaybackService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("Sonora Local Surround Active")
            .setContentText(subtitle)
            .setSmallIcon(android.R.drawable.ic_lock_silent_mode_off)
            .setContentIntent(openIntent)
            .setOngoing(true)
            .addAction(android.R.drawable.ic_media_pause, "Disconnect", stopIntent)
            .build()
    }

    override fun onDestroy() {
        surroundClient.disconnect()
        btMonitor.stop()
        releaseLocks()
        serviceScope.cancel()
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL_ID = "sonora_surround_playback"
        private const val NOTIFICATION_ID = 8765
        const val ACTION_STOP = "com.sonora.surround.ACTION_STOP"
    }
}
