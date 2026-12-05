package com.digua.sparkbotrc.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

object CockpitColors {
    // Deep-sea to tropical island blue palette for 《蓝色循环》 (Blue Cycle)
    val Background = Color(0xFF041729)
    val OceanDeep = Color(0xFF031D38)
    val OceanMid = Color(0xFF07365E)
    val OceanShallow = Color(0xFF0C5485)
    val Surface = Color(0xD90A2B4B)
    val SurfaceElevated = Color(0xEB103A61)
    val Border = Color(0xFF286C99)
    val PrimaryCyan = Color(0xFF38BDF8)
    val PrimaryCyanDim = Color(0xFF0284C7)
    val Turquoise = Color(0xFF2DD4BF)
    val Emerald = Color(0xFF34D399)
    val IslandGreen = Color(0xFF22C55E)
    val SandGold = Color(0xFFFDE68A)
    val Amber = Color(0xFFFBBF24)
    val Crimson = Color(0xFFF43F5E)
    val CrimsonDark = Color(0xFF881337)
    val TextPrimary = Color(0xFFF0F9FF)
    val TextSecondary = Color(0xFF93C5FD)
}

private val BlueCycleScheme = darkColorScheme(
    primary = CockpitColors.PrimaryCyan,
    onPrimary = Color(0xFF022036),
    secondary = CockpitColors.Turquoise,
    onSecondary = Color(0xFF022B29),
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
        colorScheme = BlueCycleScheme,
        content = content
    )
}
