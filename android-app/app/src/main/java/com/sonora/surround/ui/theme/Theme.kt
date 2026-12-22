package com.sonora.surround.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val StudioCanvas = Color(0xFF0C0D10)
val StudioSurface = Color(0xFF14161B)
val StudioElevated = Color(0xFF1C1F26)
val StudioInset = Color(0xFF090A0D)
val StudioAmber = Color(0xFFF59E0B)
val StudioEmerald = Color(0xFF10B981)
val StudioSky = Color(0xFF38BDF8)
val StudioRed = Color(0xFFEF4444)
val StudioTextPrimary = Color(0xFFF3F4F6)
val StudioTextSecondary = Color(0xFF9CA3AF)

private val SonoraColorScheme = darkColorScheme(
    primary = StudioAmber,
    onPrimary = Color(0xFF111318),
    secondary = StudioEmerald,
    onSecondary = Color(0xFF062118),
    tertiary = StudioSky,
    background = StudioCanvas,
    onBackground = StudioTextPrimary,
    surface = StudioSurface,
    onSurface = StudioTextPrimary,
    surfaceVariant = StudioElevated,
    onSurfaceVariant = StudioTextSecondary,
    error = StudioRed
)

@Composable
fun SonoraTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = SonoraColorScheme,
        content = content
    )
}
