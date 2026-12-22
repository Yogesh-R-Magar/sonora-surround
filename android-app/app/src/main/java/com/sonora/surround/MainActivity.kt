package com.sonora.surround

import android.Manifest
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.lifecycleScope
import com.sonora.surround.audio.OutputRouteInfo
import com.sonora.surround.network.DiscoveryClient
import com.sonora.surround.network.SpeakerSessionState
import com.sonora.surround.service.SurroundPlaybackService
import com.sonora.surround.ui.DiscoveryScreen
import com.sonora.surround.ui.SpeakerConsoleScreen
import com.sonora.surround.ui.theme.SonoraTheme
import kotlinx.coroutines.flow.MutableStateFlow

class MainActivity : ComponentActivity() {

    private lateinit var discoveryClient: DiscoveryClient
    private var playbackService: SurroundPlaybackService? by mutableStateOf(null)
    private var pendingDeepLink: Pair<String, Int>? = null
    private var deviceName by mutableStateOf(Build.MODEL ?: "Android Speaker")

    private val fallbackSession = MutableStateFlow(SpeakerSessionState())
    private val fallbackRoute = MutableStateFlow(OutputRouteInfo())

    private val permissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { /* Permissions are optional enhancements for BT device name & foreground notification */ }

    private val serviceConnection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName?, service: IBinder?) {
            val svc = (service as SurroundPlaybackService.LocalBinder).getService()
            playbackService = svc
            pendingDeepLink?.let { (host, port) ->
                pendingDeepLink = null
                startAndJoin(svc, host, port)
            }
        }

        override fun onServiceDisconnected(name: ComponentName?) {
            playbackService = null
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        requestRuntimePermissions()

        discoveryClient = DiscoveryClient(this)
        discoveryClient.start(lifecycleScope)

        val svcIntent = Intent(this, SurroundPlaybackService::class.java)
        bindService(svcIntent, serviceConnection, Context.BIND_AUTO_CREATE)

        handleDeepLinkIntent(intent)

        setContent {
            SonoraTheme {
                val svc = playbackService
                val session by (svc?.sessionState ?: fallbackSession).collectAsState()
                val route by (svc?.outputRoute ?: fallbackRoute).collectAsState()
                val hosts by discoveryClient.hosts.collectAsState()

                if (session.connected) {
                    SpeakerConsoleScreen(
                        session = session,
                        outputRoute = route,
                        onSelectRole = { svc?.updateRole(it) },
                        onDelayChange = { svc?.updateDelayMs(it) },
                        onToggleMute = { svc?.toggleMute() },
                        onOpenBluetoothSettings = { openBluetoothSettings() },
                        onDisconnect = { svc?.disconnectAndStop() }
                    )
                } else {
                    DiscoveryScreen(
                        deviceName = deviceName,
                        onDeviceNameChange = { deviceName = it },
                        outputRoute = route,
                        hosts = hosts,
                        connecting = session.connecting,
                        errorMessage = session.errorMessage,
                        onConnect = { host, port ->
                            val s = playbackService ?: return@DiscoveryScreen
                            startAndJoin(s, host, port)
                        },
                        onOpenBluetoothSettings = { openBluetoothSettings() }
                    )
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleDeepLinkIntent(intent)
    }

    private fun handleDeepLinkIntent(intent: Intent?) {
        val uri = intent?.data ?: return
        if (uri.scheme == "sonora" && uri.host == "join") {
            val host = uri.getQueryParameter("host") ?: return
            val port = uri.getQueryParameter("port")?.toIntOrNull() ?: 8765
            val svc = playbackService
            if (svc != null) {
                startAndJoin(svc, host, port)
            } else {
                pendingDeepLink = host to port
            }
        }
    }

    private fun startAndJoin(svc: SurroundPlaybackService, host: String, port: Int) {
        val svcIntent = Intent(this, SurroundPlaybackService::class.java)
        startForegroundService(svcIntent)
        svc.connectToHost(host, port, deviceName)
    }

    private fun openBluetoothSettings() {
        startActivity(Intent(Settings.ACTION_BLUETOOTH_SETTINGS))
    }

    private fun requestRuntimePermissions() {
        val perms = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            perms.add(Manifest.permission.BLUETOOTH_CONNECT)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            perms.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        if (perms.isNotEmpty()) {
            permissionLauncher.launch(perms.toTypedArray())
        }
    }

    override fun onDestroy() {
        discoveryClient.stop()
        try {
            unbindService(serviceConnection)
        } catch (_: Exception) {
        }
        super.onDestroy()
    }
}
