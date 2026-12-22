package com.sonora.surround.audio

import android.content.Context
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Build
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

data class OutputRouteInfo(
    val deviceName: String = "Phone Speaker",
    val isBluetooth: Boolean = false,
    val suggestedDelayMs: Int = 0
)

/**
 * Monitors Android audio outputs in real time so any paired Bluetooth A2DP / BLE Audio
 * speaker is automatically detected and surfaced with smart Bluetooth latency calibration.
 */
class BluetoothAudioMonitor(context: Context) {
    private val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager

    private val _route = MutableStateFlow(inspectCurrentRoute())
    val route: StateFlow<OutputRouteInfo> = _route.asStateFlow()

    private val callback = object : AudioDeviceCallback() {
        override fun onAudioDevicesAdded(addedDevices: Array<out AudioDeviceInfo>?) {
            _route.value = inspectCurrentRoute()
        }

        override fun onAudioDevicesRemoved(removedDevices: Array<out AudioDeviceInfo>?) {
            _route.value = inspectCurrentRoute()
        }
    }

    fun start() {
        _route.value = inspectCurrentRoute()
        audioManager.registerAudioDeviceCallback(callback, null)
    }

    fun stop() {
        try {
            audioManager.unregisterAudioDeviceCallback(callback)
        } catch (_: Exception) {
        }
    }

    fun inspectCurrentRoute(): OutputRouteInfo {
        val outputs = audioManager.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
        val btDevice = outputs.firstOrNull { dev ->
            dev.type == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP ||
                (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                    (dev.type == AudioDeviceInfo.TYPE_BLE_SPEAKER ||
                        dev.type == AudioDeviceInfo.TYPE_BLE_HEADSET))
        }
        if (btDevice != null) {
            val label = btDevice.productName?.toString()?.takeIf { it.isNotBlank() } ?: "Bluetooth Speaker"
            val isBle = Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                (btDevice.type == AudioDeviceInfo.TYPE_BLE_SPEAKER || btDevice.type == AudioDeviceInfo.TYPE_BLE_HEADSET)
            return OutputRouteInfo(
                deviceName = label,
                isBluetooth = true,
                // BLE Audio has lower latency (~60 ms) than classic Bluetooth A2DP (~180 ms)
                suggestedDelayMs = if (isBle) 60 else 180
            )
        }

        val wired = outputs.firstOrNull { dev ->
            dev.type == AudioDeviceInfo.TYPE_WIRED_HEADPHONES ||
                dev.type == AudioDeviceInfo.TYPE_WIRED_HEADSET ||
                dev.type == AudioDeviceInfo.TYPE_USB_DEVICE ||
                dev.type == AudioDeviceInfo.TYPE_USB_HEADSET
        }
        if (wired != null) {
            val label = wired.productName?.toString()?.takeIf { it.isNotBlank() } ?: "Wired / USB Audio"
            return OutputRouteInfo(deviceName = label, isBluetooth = false, suggestedDelayMs = 0)
        }

        return OutputRouteInfo(deviceName = "Phone Speaker", isBluetooth = false, suggestedDelayMs = 0)
    }
}
