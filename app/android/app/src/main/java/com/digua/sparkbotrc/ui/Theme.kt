package com.digua.sparkbotrc.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

object CockpitColors {
    val Background = Color(0xFF0A0E17)
    val Surface = Color(0xFF121926)
    val SurfaceElevated = Color(0xFF1A2436)
    val Border = Color(0xFF28354D)
    val PrimaryCyan = Color(0xFF22D3EE)
    val PrimaryCyanDim = Color(0xFF0E7490)
    val Emerald = Color(0xFF10B981)
    val Amber = Color(0xFFF59E0B)
    val Crimson = Color(0xFFEF4444)
    val CrimsonDark = Color(0xFF7F1D1D)
    val TextPrimary = Color(0xFFF1F5F9)
    val TextSecondary = Color(0xFF94A3B8)
}

private val DarkCockpitScheme = darkColorScheme(
    primary = CockpitColors.PrimaryCyan,
    onPrimary = Color(0xFF002026),
    secondary = CockpitColors.Emerald,
    onSecondary = Color(0xFF002116),
    tertiary = CockpitColors.Amber,
    background = CockpitColors.Background,
    onBackground = CockpitColors.TextPrimary,
    surface = CockpitColors.Surface,
    onSurface = CockpitColors.TextPrimary,
    surfaceVariant = CockpitColors.SurfaceElevated,
    onSurfaceVariant = CockpitColors.TextSecondary,
    error = CockpitColors.Crimson,
    onError = Color.White,
    outline = CockpitColors.Border
)

@Composable
fun SparkBotRcTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = DarkCockpitScheme,
        content = content
    )
}
