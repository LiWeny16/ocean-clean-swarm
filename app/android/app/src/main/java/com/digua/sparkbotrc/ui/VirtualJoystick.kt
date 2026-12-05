package com.digua.sparkbotrc.ui

import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateOffsetAsState
import androidx.compose.animation.core.spring
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.unit.IntSize
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.roundToInt

enum class JoystickAxisMode {
    OMNI_2D,
    VERTICAL_ONLY,
    HORIZONTAL_ONLY
}

data class JoystickVector(
    val x: Float,
    val y: Float,
    val thumbOffsetX: Float,
    val thumbOffsetY: Float
)

/**
 * Pure math helpers for twin-stick differential drive and 2D joystick vectors.
 * Screen +X is right (+1.0), screen -Y (up) is forward (+1.0).
 */
object VirtualJoystickMath {
    const val DEFAULT_DEADZONE_RATIO = 0.06f

    fun computeVector(
        dxPixels: Float,
        dyPixels: Float,
        maxRadiusPixels: Float,
        deadzoneRatio: Float = DEFAULT_DEADZONE_RATIO,
        axisMode: JoystickAxisMode = JoystickAxisMode.OMNI_2D
    ): JoystickVector {
        if (!dxPixels.isFinite() || !dyPixels.isFinite() || !maxRadiusPixels.isFinite() || maxRadiusPixels <= 0f) {
            return JoystickVector(0f, 0f, 0f, 0f)
        }

        val effDx = if (axisMode == JoystickAxisMode.VERTICAL_ONLY) 0f else dxPixels
        val effDy = if (axisMode == JoystickAxisMode.HORIZONTAL_ONLY) 0f else dyPixels

        val distance = hypot(effDx.toDouble(), effDy.toDouble()).toFloat()
        if (!distance.isFinite()) {
            return JoystickVector(0f, 0f, 0f, 0f)
        }
        val clampedDist = distance.coerceAtMost(maxRadiusPixels)
        val scale = if (distance > 0f) clampedDist / distance else 0f
        val clampedDx = effDx * scale
        val clampedDy = effDy * scale

        val normMag = (clampedDist / maxRadiusPixels).coerceIn(0f, 1f)
        val safeDeadzone = if (deadzoneRatio.isFinite()) deadzoneRatio.coerceIn(0f, 0.9f) else DEFAULT_DEADZONE_RATIO

        if (normMag <= safeDeadzone || clampedDist == 0f) {
            return JoystickVector(
                x = 0f,
                y = 0f,
                thumbOffsetX = clampedDx,
                thumbOffsetY = clampedDy
            )
        }

        val rescaledMag = ((normMag - safeDeadzone) / (1f - safeDeadzone)).coerceIn(0f, 1f)
        val dirX = clampedDx / clampedDist
        val dirY = clampedDy / clampedDist

        // Screen Y points downward, whereas RC +Y is forward (upward).
        val x = if (axisMode == JoystickAxisMode.VERTICAL_ONLY) 0f else round2((dirX * rescaledMag).coerceIn(-1f, 1f))
        val y = if (axisMode == JoystickAxisMode.HORIZONTAL_ONLY) 0f else round2((-dirY * rescaledMag).coerceIn(-1f, 1f))

        return JoystickVector(
            x = if (x == -0f) 0f else x,
            y = if (y == -0f) 0f else y,
            thumbOffsetX = clampedDx,
            thumbOffsetY = clampedDy
        )
    }

    /**
     * Normalized differential drive mixer matching the ESP32-C2 chassis kinematics:
     * x = +1 spins right (left track forward, right track backward), y = +1 drives forward.
     */
    fun computeDifferentialTracks(x: Float, y: Float, speedScale: Float = 1.0f): Pair<Int, Int> {
        val safeX = if (x.isFinite()) x.coerceIn(-1f, 1f) else 0f
        val safeY = if (y.isFinite()) y.coerceIn(-1f, 1f) else 0f
        val safeScale = if (speedScale.isFinite()) speedScale.coerceIn(0.2f, 1.0f) else 1.0f

        val maxAllowed = 100f * safeScale
        var left = (safeY + safeX) * maxAllowed
        var right = (safeY - safeX) * maxAllowed
        val peak = max(abs(left), abs(right))
        if (peak > maxAllowed && peak > 0f) {
            val ratio = maxAllowed / peak
            left *= ratio
            right *= ratio
        }
        return left.roundToInt().coerceIn(-100, 100) to right.roundToInt().coerceIn(-100, 100)
    }

    private fun round2(value: Float): Float {
        if (!value.isFinite()) return 0f
        return (value * 100f).roundToInt() / 100f
    }
}

@Composable
fun VirtualJoystick(
    modifier: Modifier = Modifier,
    axisMode: JoystickAxisMode = JoystickAxisMode.OMNI_2D,
    deadzoneRatio: Float = VirtualJoystickMath.DEFAULT_DEADZONE_RATIO,
    enabled: Boolean = true,
    accentColor: Color = CockpitColors.PrimaryCyan,
    onPositionChanged: (x: Float, y: Float) -> Unit
) {
    var boxSize by remember { mutableStateOf(IntSize.Zero) }
    var isDragging by remember { mutableStateOf(false) }
    var targetThumbOffset by remember { mutableStateOf(Offset.Zero) }

    val animatedThumbOffset by animateOffsetAsState(
        targetValue = targetThumbOffset,
        animationSpec = if (isDragging) {
            spring(stiffness = Spring.StiffnessHigh, dampingRatio = Spring.DampingRatioNoBouncy)
        } else {
            spring(stiffness = Spring.StiffnessMediumLow, dampingRatio = Spring.DampingRatioMediumBouncy)
        },
        label = "joystickThumb"
    )

    fun computeTravelAndThumb(width: Float, height: Float): Pair<Float, Float> {
        return when (axisMode) {
            JoystickAxisMode.OMNI_2D -> {
                val outerRadius = (minOf(width, height) / 2f) * 0.86f
                val thumbRadius = outerRadius * 0.26f
                val maxTravel = (outerRadius - thumbRadius * 0.45f).coerceAtLeast(1f)
                maxTravel to thumbRadius
            }
            JoystickAxisMode.VERTICAL_ONLY -> {
                val trackHalfWidth = (width / 2f) * 0.66f
                val thumbRadius = minOf(trackHalfWidth * 0.62f, height * 0.16f).coerceAtLeast(14f)
                val maxTravel = ((height / 2f) - thumbRadius * 1.25f).coerceAtLeast(1f)
                maxTravel to thumbRadius
            }
            JoystickAxisMode.HORIZONTAL_ONLY -> {
                val trackHalfHeight = (height / 2f) * 0.66f
                val thumbRadius = minOf(trackHalfHeight * 0.62f, width * 0.16f).coerceAtLeast(14f)
                val maxTravel = ((width / 2f) - thumbRadius * 1.25f).coerceAtLeast(1f)
                maxTravel to thumbRadius
            }
        }
    }

    val sizedModifier = if (axisMode == JoystickAxisMode.OMNI_2D) {
        modifier.aspectRatio(1f)
    } else {
        modifier
    }

    Box(
        modifier = sizedModifier
            .onSizeChanged { boxSize = it }
            .pointerInput(enabled, deadzoneRatio, axisMode) {
                if (!enabled) return@pointerInput
                awaitEachGesture {
                    val down = awaitFirstDown(requireUnconsumed = false)
                    down.consume()
                    isDragging = true

                    val w = boxSize.width.toFloat()
                    val h = boxSize.height.toFloat()
                    val center = Offset(w / 2f, h / 2f)
                    val (maxTravel, _) = computeTravelAndThumb(w, h)

                    fun emitFromPointer(pos: Offset) {
                        val delta = pos - center
                        val vec = VirtualJoystickMath.computeVector(
                            dxPixels = delta.x,
                            dyPixels = delta.y,
                            maxRadiusPixels = maxTravel,
                            deadzoneRatio = deadzoneRatio,
                            axisMode = axisMode
                        )
                        targetThumbOffset = Offset(vec.thumbOffsetX, vec.thumbOffsetY)
                        onPositionChanged(vec.x, vec.y)
                    }

                    try {
                        val activePointerId = down.id
                        emitFromPointer(down.position)
                        while (true) {
                            val event = awaitPointerEvent(PointerEventPass.Main)
                            val change = event.changes.firstOrNull { it.id == activePointerId }
                            if (change == null) {
                                if (event.changes.none { it.pressed }) {
                                    break
                                }
                                continue
                            }
                            if (!change.pressed) {
                                break
                            }
                            change.consume()
                            emitFromPointer(change.position)
                        }
                    } finally {
                        isDragging = false
                        targetThumbOffset = Offset.Zero
                        onPositionChanged(0f, 0f)
                    }
                }
            }
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val center = Offset(size.width / 2f, size.height / 2f)
            val (maxTravel, thumbRadius) = computeTravelAndThumb(size.width, size.height)
            val deadzoneDist = maxTravel * deadzoneRatio

            when (axisMode) {
                JoystickAxisMode.OMNI_2D -> {
                    val outerRadius = (size.minDimension / 2f) * 0.86f
                    drawCircle(
                        brush = Brush.radialGradient(
                            colors = listOf(CockpitColors.SurfaceElevated, CockpitColors.Surface),
                            center = center,
                            radius = outerRadius
                        ),
                        radius = outerRadius,
                        center = center
                    )
                    drawCircle(
                        color = if (isDragging) accentColor else CockpitColors.Border,
                        radius = outerRadius,
                        center = center,
                        style = Stroke(width = 3.5f)
                    )
                    drawCircle(
                        color = CockpitColors.Border.copy(alpha = 0.55f),
                        radius = maxTravel * 0.55f,
                        center = center,
                        style = Stroke(
                            width = 1.5f,
                            pathEffect = PathEffect.dashPathEffect(floatArrayOf(8f, 8f))
                        )
                    )
                    drawCircle(
                        color = accentColor.copy(alpha = 0.35f),
                        radius = deadzoneDist,
                        center = center,
                        style = Stroke(width = 2f)
                    )
                    drawLine(
                        color = CockpitColors.Border.copy(alpha = 0.7f),
                        start = Offset(center.x - outerRadius + 10f, center.y),
                        end = Offset(center.x + outerRadius - 10f, center.y),
                        strokeWidth = 1.5f
                    )
                    drawLine(
                        color = CockpitColors.Border.copy(alpha = 0.7f),
                        start = Offset(center.x, center.y - outerRadius + 10f),
                        end = Offset(center.x, center.y + outerRadius - 10f),
                        strokeWidth = 1.5f
                    )
                }

                JoystickAxisMode.VERTICAL_ONLY -> {
                    val slotWidth = minOf(size.width * 0.64f, thumbRadius * 2.5f)
                    val slotHeight = (maxTravel + thumbRadius) * 2f
                    val topLeft = Offset(center.x - slotWidth / 2f, center.y - slotHeight / 2f)
                    val corner = CornerRadius(slotWidth / 2f, slotWidth / 2f)

                    drawRoundRect(
                        color = CockpitColors.SurfaceElevated,
                        topLeft = topLeft,
                        size = Size(slotWidth, slotHeight),
                        cornerRadius = corner
                    )
                    drawRoundRect(
                        color = if (isDragging) accentColor else CockpitColors.Border,
                        topLeft = topLeft,
                        size = Size(slotWidth, slotHeight),
                        cornerRadius = corner,
                        style = Stroke(width = 3f)
                    )
                    // Center axis rail + deadzone band
                    drawLine(
                        color = CockpitColors.Border.copy(alpha = 0.7f),
                        start = Offset(center.x, center.y - maxTravel),
                        end = Offset(center.x, center.y + maxTravel),
                        strokeWidth = 2.5f
                    )
                    drawLine(
                        color = accentColor.copy(alpha = 0.45f),
                        start = Offset(center.x - slotWidth * 0.32f, center.y - deadzoneDist),
                        end = Offset(center.x + slotWidth * 0.32f, center.y - deadzoneDist),
                        strokeWidth = 1.5f
                    )
                    drawLine(
                        color = accentColor.copy(alpha = 0.45f),
                        start = Offset(center.x - slotWidth * 0.32f, center.y + deadzoneDist),
                        end = Offset(center.x + slotWidth * 0.32f, center.y + deadzoneDist),
                        strokeWidth = 1.5f
                    )
                }

                JoystickAxisMode.HORIZONTAL_ONLY -> {
                    val slotHeight = minOf(size.height * 0.64f, thumbRadius * 2.5f)
                    val slotWidth = (maxTravel + thumbRadius) * 2f
                    val topLeft = Offset(center.x - slotWidth / 2f, center.y - slotHeight / 2f)
                    val corner = CornerRadius(slotHeight / 2f, slotHeight / 2f)

                    drawRoundRect(
                        color = CockpitColors.SurfaceElevated,
                        topLeft = topLeft,
                        size = Size(slotWidth, slotHeight),
                        cornerRadius = corner
                    )
                    drawRoundRect(
                        color = if (isDragging) accentColor else CockpitColors.Border,
                        topLeft = topLeft,
                        size = Size(slotWidth, slotHeight),
                        cornerRadius = corner,
                        style = Stroke(width = 3f)
                    )
                    // Center axis rail + deadzone band
                    drawLine(
                        color = CockpitColors.Border.copy(alpha = 0.7f),
                        start = Offset(center.x - maxTravel, center.y),
                        end = Offset(center.x + maxTravel, center.y),
                        strokeWidth = 2.5f
                    )
                    drawLine(
                        color = accentColor.copy(alpha = 0.45f),
                        start = Offset(center.x - deadzoneDist, center.y - slotHeight * 0.32f),
                        end = Offset(center.x - deadzoneDist, center.y + slotHeight * 0.32f),
                        strokeWidth = 1.5f
                    )
                    drawLine(
                        color = accentColor.copy(alpha = 0.45f),
                        start = Offset(center.x + deadzoneDist, center.y - slotHeight * 0.32f),
                        end = Offset(center.x + deadzoneDist, center.y + slotHeight * 0.32f),
                        strokeWidth = 1.5f
                    )
                }
            }

            val thumbCenter = center + if (isDragging) targetThumbOffset else animatedThumbOffset

            val displayedOffset = if (isDragging) targetThumbOffset else animatedThumbOffset
            if (displayedOffset.getDistance() > 2f) {
                drawLine(
                    color = accentColor.copy(alpha = 0.75f),
                    start = center,
                    end = thumbCenter,
                    strokeWidth = 6f
                )
            }

            drawCircle(
                color = accentColor.copy(alpha = if (isDragging) 0.28f else 0.14f),
                radius = thumbRadius * 1.32f,
                center = thumbCenter
            )

            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(
                        if (isDragging) accentColor else accentColor.copy(alpha = 0.92f),
                        accentColor.copy(alpha = 0.55f)
                    ),
                    center = thumbCenter - Offset(thumbRadius * 0.2f, thumbRadius * 0.2f),
                    radius = thumbRadius * 1.1f
                ),
                radius = thumbRadius,
                center = thumbCenter
            )

            drawCircle(
                color = Color.White.copy(alpha = 0.48f),
                radius = thumbRadius,
                center = thumbCenter,
                style = Stroke(width = 2f)
            )
        }
    }
}
