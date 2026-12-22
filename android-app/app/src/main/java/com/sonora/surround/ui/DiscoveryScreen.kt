package com.sonora.surround.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.sonora.surround.audio.OutputRouteInfo
import com.sonora.surround.network.DiscoveredHost
import com.sonora.surround.ui.theme.StudioAmber
import com.sonora.surround.ui.theme.StudioCanvas
import com.sonora.surround.ui.theme.StudioElevated
import com.sonora.surround.ui.theme.StudioEmerald
import com.sonora.surround.ui.theme.StudioRed
import com.sonora.surround.ui.theme.StudioSky
import com.sonora.surround.ui.theme.StudioSurface
import com.sonora.surround.ui.theme.StudioTextPrimary
import com.sonora.surround.ui.theme.StudioTextSecondary

@Composable
fun DiscoveryScreen(
    deviceName: String,
    onDeviceNameChange: (String) -> Unit,
    outputRoute: OutputRouteInfo,
    hosts: List<DiscoveredHost>,
    connecting: Boolean,
    errorMessage: String?,
    onConnect: (host: String, port: Int) -> Unit,
    onOpenBluetoothSettings: () -> Unit
) {
    var manualIp by remember { mutableStateOf("") }
    var manualPort by remember { mutableStateOf("8765") }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(StudioCanvas)
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 18.dp, vertical = 22.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)
    ) {
        // Header
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Box(
                modifier = Modifier
                    .size(40.dp)
                    .background(StudioElevated, RoundedCornerShape(10.dp)),
                contentAlignment = Alignment.Center
            ) {
                Text("SN", color = StudioAmber, fontWeight = FontWeight.Bold, fontSize = 15.sp)
            }
            Column {
                Text("SONORA LOCAL", color = StudioTextPrimary, fontWeight = FontWeight.Bold, fontSize = 18.sp, letterSpacing = 1.sp)
                Text("100% Offline Wi-Fi & Bluetooth Surround", color = StudioTextSecondary, fontSize = 12.sp)
            }
        }

        // Active Output / Bluetooth Status Card
        Card(
            colors = CardDefaults.cardColors(containerColor = StudioSurface),
            border = BorderStroke(1.dp, Color.White.copy(alpha = 0.08f)),
            shape = RoundedCornerShape(14.dp)
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(14.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = if (outputRoute.isBluetooth) "BLUETOOTH SPEAKER READY" else "ACTIVE AUDIO OUTPUT",
                        color = if (outputRoute.isBluetooth) StudioSky else StudioTextSecondary,
                        fontSize = 10.sp,
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.SemiBold
                    )
                    Spacer(Modifier.height(2.dp))
                    Text(outputRoute.deviceName, color = StudioTextPrimary, fontWeight = FontWeight.SemiBold, fontSize = 15.sp)
                    Text(
                        text = if (outputRoute.isBluetooth) {
                            "Auto +${outputRoute.suggestedDelayMs} ms Bluetooth sync calibration"
                        } else {
                            "Pair a Bluetooth speaker anytime to bridge it into surround"
                        },
                        color = StudioTextSecondary,
                        fontSize = 12.sp
                    )
                }
                OutlinedButton(onClick = onOpenBluetoothSettings) {
                    Text("Bluetooth", fontSize = 12.sp, color = StudioSky)
                }
            }
        }

        // Speaker Name
        OutlinedTextField(
            value = deviceName,
            onValueChange = onDeviceNameChange,
            label = { Text("This Speaker's Name") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )

        if (!errorMessage.isNullOrBlank()) {
            Card(
                colors = CardDefaults.cardColors(containerColor = StudioRed.copy(alpha = 0.14f)),
                border = BorderStroke(1.dp, StudioRed.copy(alpha = 0.4f))
            ) {
                Text(
                    text = errorMessage,
                    color = Color(0xFFFCA5A5),
                    fontSize = 12.sp,
                    modifier = Modifier.padding(12.dp)
                )
            }
        }

        // Auto-Discovered Windows Hosts on Wi-Fi / Hotspot
        Text(
            text = "NEARBY WINDOWS HOSTS (WI-FI / HOTSPOT)",
            color = StudioTextSecondary,
            fontSize = 11.sp,
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.SemiBold
        )

        if (hosts.isEmpty()) {
            Card(
                colors = CardDefaults.cardColors(containerColor = StudioSurface),
                border = BorderStroke(1.dp, Color.White.copy(alpha = 0.08f)),
                shape = RoundedCornerShape(14.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                Column(modifier = Modifier.padding(18.dp)) {
                    Text("Listening on local Wi-Fi...", color = StudioTextPrimary, fontWeight = FontWeight.Medium)
                    Spacer(Modifier.height(4.dp))
                    Text(
                        "Run start-windows.bat on your Windows PC while connected to the same Wi-Fi router or this phone's Mobile Hotspot.",
                        color = StudioTextSecondary,
                        fontSize = 12.sp
                    )
                }
            }
        } else {
            hosts.forEach { host ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = StudioElevated),
                    border = BorderStroke(1.dp, Color.White.copy(alpha = 0.12f)),
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(14.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(host.hostName, color = StudioTextPrimary, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                            Text(
                                "${host.ip}:${host.port} · ${host.speakerCount} speakers",
                                color = StudioTextSecondary,
                                fontFamily = FontFamily.Monospace,
                                fontSize = 12.sp
                            )
                        }
                        Button(
                            onClick = { onConnect(host.ip, host.port) },
                            enabled = !connecting,
                            colors = ButtonDefaults.buttonColors(containerColor = StudioEmerald, contentColor = Color(0xFF062118))
                        ) {
                            Text(if (connecting) "Joining..." else "Join", fontWeight = FontWeight.Bold)
                        }
                    }
                }
            }
        }

        // Manual IP fallback
        Card(
            colors = CardDefaults.cardColors(containerColor = StudioSurface),
            border = BorderStroke(1.dp, Color.White.copy(alpha = 0.08f)),
            shape = RoundedCornerShape(14.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    "DIRECT IP CONNECT",
                    color = StudioTextSecondary,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    fontWeight = FontWeight.SemiBold
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = manualIp,
                        onValueChange = { manualIp = it },
                        label = { Text("Windows LAN IP") },
                        placeholder = { Text("192.168.1.12") },
                        singleLine = true,
                        modifier = Modifier.weight(1.7f)
                    )
                    OutlinedTextField(
                        value = manualPort,
                        onValueChange = { manualPort = it },
                        label = { Text("Port") },
                        singleLine = true,
                        modifier = Modifier.weight(0.8f)
                    )
                }
                Button(
                    onClick = {
                        val ip = manualIp.trim()
                        val port = manualPort.trim().toIntOrNull() ?: 8765
                        if (ip.isNotEmpty()) onConnect(ip, port)
                    },
                    enabled = manualIp.isNotBlank() && !connecting,
                    modifier = Modifier.fillMaxWidth(),
                    colors = ButtonDefaults.buttonColors(containerColor = StudioAmber, contentColor = Color(0xFF111318))
                ) {
                    Text("Connect to Host", fontWeight = FontWeight.Bold)
                }
            }
        }
    }
}
