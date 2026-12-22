package com.sonora.surround.ui

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.sonora.surround.audio.OutputRouteInfo
import com.sonora.surround.network.SURROUND_ROLE_LIST
import com.sonora.surround.network.SpeakerSessionState
import com.sonora.surround.ui.theme.StudioAmber
import com.sonora.surround.ui.theme.StudioCanvas
import com.sonora.surround.ui.theme.StudioElevated
import com.sonora.surround.ui.theme.StudioEmerald
import com.sonora.surround.ui.theme.StudioInset
import com.sonora.surround.ui.theme.StudioRed
import com.sonora.surround.ui.theme.StudioSky
import com.sonora.surround.ui.theme.StudioSurface
import com.sonora.surround.ui.theme.StudioTextPrimary
import com.sonora.surround.ui.theme.StudioTextSecondary

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun SpeakerConsoleScreen(
    session: SpeakerSessionState,
    outputRoute: OutputRouteInfo,
    onSelectRole: (String) -> Unit,
    onDelayChange: (Int) -> Unit,
    onToggleMute: () -> Unit,
    onOpenBluetoothSettings: () -> Unit,
    onDisconnect: () -> Unit
) {
    val ringScale by animateFloatAsState(
        targetValue = 1f + (if (session.muted) 0f else session.vuEnergy * 0.18f),
        label = "vuScale"
    )
    val accentColor = when {
        session.muted -> StudioRed
        outputRoute.isBluetooth -> StudioSky
        else -> StudioAmber
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(StudioCanvas)
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 18.dp, vertical = 20.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)
    ) {
        // Top Status Bar
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column {
                Text(
                    text = "SYNCED · ${session.hostAddress}",
                    color = StudioEmerald,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    fontWeight = FontWeight.SemiBold
                )
                Text(session.roomName, color = StudioTextPrimary, fontWeight = FontWeight.Bold, fontSize = 17.sp)
            }
            OutlinedButton(onClick = onDisconnect) {
                Text("Leave", color = Color(0xFFFCA5A5), fontSize = 12.sp)
            }
        }

        // Animated Live Surround Role VU Orb
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .padding(vertical = 8.dp),
            contentAlignment = Alignment.Center
        ) {
            Box(
                modifier = Modifier
                    .size(186.dp)
                    .scale(ringScale)
                    .background(accentColor.copy(alpha = 0.10f), CircleShape)
            )
            Box(
                modifier = Modifier
                    .size(156.dp)
                    .background(StudioElevated, CircleShape)
                    .border(2.dp, accentColor, CircleShape),
                contentAlignment = Alignment.Center
            ) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    Text(
                        text = session.roleShort,
                        color = accentColor,
                        fontSize = 34.sp,
                        fontWeight = FontWeight.Bold,
                        fontFamily = FontFamily.Monospace
                    )
                    Text(
                        text = if (session.muted) "MUTED" else session.roleLabel,
                        color = StudioTextSecondary,
                        fontSize = 12.sp
                    )
                }
            }
        }

        // Active Output / Bluetooth Banner
        Card(
            colors = CardDefaults.cardColors(containerColor = StudioSurface),
            border = BorderStroke(1.dp, Color.White.copy(alpha = 0.08f)),
            shape = RoundedCornerShape(12.dp)
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(12.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = if (outputRoute.isBluetooth) "BLUETOOTH OUTPUT" else "PHONE AUDIO OUTPUT",
                        color = if (outputRoute.isBluetooth) StudioSky else StudioTextSecondary,
                        fontSize = 10.sp,
                        fontFamily = FontFamily.Monospace
                    )
                    Text(outputRoute.deviceName, color = StudioTextPrimary, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = onOpenBluetoothSettings) {
                        Text("BT", fontSize = 12.sp, color = StudioSky)
                    }
                    Button(
                        onClick = onToggleMute,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = if (session.muted) StudioRed else StudioElevated,
                            contentColor = StudioTextPrimary
                        )
                    ) {
                        Text(if (session.muted) "Unmute" else "Mute", fontSize = 12.sp)
                    }
                }
            }
        }

        // Surround Role Selector
        Card(
            colors = CardDefaults.cardColors(containerColor = StudioSurface),
            border = BorderStroke(1.dp, Color.White.copy(alpha = 0.08f)),
            shape = RoundedCornerShape(14.dp)
        ) {
            Column(modifier = Modifier.padding(14.dp)) {
                Text(
                    "SURROUND SPEAKER ROLE",
                    color = StudioTextSecondary,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    fontWeight = FontWeight.SemiBold
                )
                Spacer(Modifier.height(10.dp))
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    SURROUND_ROLE_LIST.forEach { (key, short, label) ->
                        val selected = session.role == key
                        val cleanLabel = label.substringBefore(" (")
                        FilterChip(
                            selected = selected,
                            onClick = { onSelectRole(key) },
                            label = { Text("$short · $cleanLabel", fontSize = 12.sp) },
                            colors = FilterChipDefaults.filterChipColors(
                                selectedContainerColor = StudioAmber.copy(alpha = 0.2f),
                                selectedLabelColor = StudioAmber
                            )
                        )
                    }
                }
            }
        }

        // Bluetooth / Sync Delay Calibration
        Card(
            colors = CardDefaults.cardColors(containerColor = StudioSurface),
            border = BorderStroke(1.dp, Color.White.copy(alpha = 0.08f)),
            shape = RoundedCornerShape(14.dp)
        ) {
            Column(modifier = Modifier.padding(14.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Text(
                        "BLUETOOTH / SYNC OFFSET",
                        color = StudioTextSecondary,
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace
                    )
                    Text(
                        "${if (session.delayMs >= 0) "+" else ""}${session.delayMs} ms",
                        color = StudioAmber,
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.Bold
                    )
                }
                Slider(
                    value = session.delayMs.toFloat(),
                    onValueChange = { onDelayChange(it.toInt()) },
                    valueRange = -250f..450f,
                    colors = SliderDefaults.colors(
                        thumbColor = StudioAmber,
                        activeTrackColor = StudioAmber
                    )
                )
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    OutlinedButton(onClick = { onDelayChange(session.delayMs - 5) }) {
                        Text("-5 ms", fontSize = 12.sp)
                    }
                    OutlinedButton(onClick = { onDelayChange(outputRoute.suggestedDelayMs) }) {
                        Text("Auto (${outputRoute.suggestedDelayMs}ms)", fontSize = 12.sp, color = StudioSky)
                    }
                    OutlinedButton(onClick = { onDelayChange(session.delayMs + 5) }) {
                        Text("+5 ms", fontSize = 12.sp)
                    }
                }
            }
        }

        // Live Telemetry Strip
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            TelemetryBox("WI-FI RTT", "${session.rttMs} ms", Modifier.weight(1f))
            TelemetryBox("SYNC DRIFT", "${session.driftMs} ms", Modifier.weight(1f))
            TelemetryBox("AUDIO", "${session.sampleRate / 1000} kHz", Modifier.weight(1f))
        }
    }
}

@Composable
private fun TelemetryBox(label: String, value: String, modifier: Modifier = Modifier) {
    Column(
        modifier = modifier
            .background(StudioInset, RoundedCornerShape(10.dp))
            .border(1.dp, Color.White.copy(alpha = 0.08f), RoundedCornerShape(10.dp))
            .padding(vertical = 10.dp, horizontal = 8.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Text(label, color = StudioTextSecondary, fontSize = 10.sp, fontFamily = FontFamily.Monospace)
        Spacer(Modifier.height(2.dp))
        Text(value, color = StudioTextPrimary, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, fontFamily = FontFamily.Monospace)
    }
}
