package com.digua.sparkbotrc.ui

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import kotlin.math.PI
import kotlin.math.sin

/**
 * Animated deep-sea and tropical island archipelago backdrop for the 《蓝色循环》 game UI.
 */
@Composable
fun OceanIslandBackdrop(modifier: Modifier = Modifier) {
    val transition = rememberInfiniteTransition(label = "oceanWaves")
    val wavePhase by transition.animateFloat(
        initialValue = 0f,
        targetValue = (2f * PI).toFloat(),
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 5200, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "wavePhase"
    )
    val whirlAngle by transition.animateFloat(
        initialValue = 0f,
        targetValue = 360f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 7500, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "whirlAngle"
    )

    Canvas(modifier = modifier.fillMaxSize()) {
        val w = size.width
        val h = size.height

        // Deep azure -> tropical reef gradient
        drawRect(
            brush = Brush.linearGradient(
                colors = listOf(
                    CockpitColors.OceanDeep,
                    CockpitColors.OceanMid,
                    Color(0xFF0A4975),
                    CockpitColors.OceanShallow
                ),
                start = Offset(0f, 0f),
                end = Offset(w, h)
            )
        )

        // Subtle sunlit underwater glow
        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(Color(0x3338BDF8), Color.Transparent),
                center = Offset(w * 0.52f, h * 0.35f),
                radius = w * 0.55f
            ),
            radius = w * 0.55f,
            center = Offset(w * 0.52f, h * 0.35f)
        )

        // Drifting stylized ocean wave ribbons
        for (band in 0..4) {
            val baseY = h * (0.14f + band * 0.19f)
            val path = Path()
            val step = (w / 24f).coerceAtLeast(16f)
            var x = 0f
            path.moveTo(0f, baseY)
            while (x <= w + step) {
                val yOff = sin((x / w) * 10f + wavePhase + band * 1.1f) * 8f
                path.lineTo(x, baseY + yOff)
                x += step
            }
            drawPath(
                path = path,
                color = Color(0x1E7DD3FC),
                style = Stroke(width = 2.5f, cap = StrokeCap.Round)
            )
        }

        // Harbor glow on left edge
        drawRect(
            brush = Brush.horizontalGradient(
                colors = listOf(Color(0x2B2DD4BF), Color.Transparent),
                startX = 0f,
                endX = w * 0.16f
            ),
            size = Size(w * 0.16f, h)
        )

        // Stylized Sandy Islands (referencing the 4 arena islands)
        drawIsland(center = Offset(w * 0.14f, h * 0.84f), rx = w * 0.085f, ry = h * 0.11f)
        drawIsland(center = Offset(w * 0.86f, h * 0.18f), rx = w * 0.095f, ry = h * 0.13f)
        drawIsland(center = Offset(w * 0.78f, h * 0.86f), rx = w * 0.075f, ry = h * 0.095f)
        drawIsland(center = Offset(w * 0.28f, h * 0.22f), rx = w * 0.055f, ry = h * 0.075f)

        // Subtle animated ocean current whirlpool motif
        val whirlCenter = Offset(w * 0.27f, h * 0.72f)
        rotate(degrees = whirlAngle, pivot = whirlCenter) {
            for (ring in 1..3) {
                drawArc(
                    color = Color(0x2838BDF8),
                    startAngle = ring * 65f,
                    sweepAngle = 220f,
                    useCenter = false,
                    topLeft = Offset(whirlCenter.x - ring * 20f, whirlCenter.y - ring * 13f),
                    size = Size(ring * 40f, ring * 26f),
                    style = Stroke(width = 2.2f, cap = StrokeCap.Round)
                )
            }
        }
    }
}

private fun androidx.compose.ui.graphics.drawscope.DrawScope.drawIsland(
    center: Offset,
    rx: Float,
    ry: Float
) {
    // Shallow turquoise reef halo
    drawOval(
        color = Color(0x262DD4BF),
        topLeft = Offset(center.x - rx * 1.38f, center.y - ry * 1.38f),
        size = Size(rx * 2.76f, ry * 2.76f)
    )
    // Foam ring
    drawOval(
        color = Color(0x22E0F2FE),
        topLeft = Offset(center.x - rx * 1.15f, center.y - ry * 1.15f),
        size = Size(rx * 2.30f, ry * 2.30f)
    )
    // Sandy beach
    drawOval(
        color = Color(0x47FDE68A),
        topLeft = Offset(center.x - rx, center.y - ry),
        size = Size(rx * 2f, ry * 2f)
    )
    // Tropical island foliage core
    drawOval(
        color = Color(0x4A22C55E),
        topLeft = Offset(center.x - rx * 0.65f, center.y - ry * 0.65f),
        size = Size(rx * 1.30f, ry * 1.30f)
    )
}
