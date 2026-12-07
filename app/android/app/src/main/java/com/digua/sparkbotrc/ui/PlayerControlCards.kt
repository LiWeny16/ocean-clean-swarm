package com.digua.sparkbotrc.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Gamepad
import androidx.compose.material.icons.rounded.Toys
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.disabled
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlin.math.abs
import kotlin.math.min

@Composable
internal fun ThrottleControlCard(
    modifier: Modifier, value: Float, enabled: Boolean, compact: Boolean, resetToken: Int,
    onChange: (Float) -> Unit, onRelease: () -> Unit
) = ControlCard(modifier, "推进器（前进 / 后退）", Icons.Rounded.Toys, enabled, compact, mirror = false) {
    DirectionLabel("▲  前进")
    MomentaryAxisControl(Modifier.weight(1f).fillMaxWidth(), JoystickAxisMode.VERTICAL_ONLY,
        value, enabled, resetToken, "throttle-control", "推进器，上推前进，下拉后退，松手停止", onChange, onRelease)
    DirectionLabel("▼  后退")
}

@Composable
internal fun SteeringControlCard(
    modifier: Modifier, value: Float, enabled: Boolean, compact: Boolean, resetToken: Int,
    onChange: (Float) -> Unit, onRelease: () -> Unit
) = ControlCard(modifier, "方向（左 / 右）", Icons.Rounded.Gamepad, enabled, compact, mirror = true) {
    MomentaryAxisControl(Modifier.weight(1f).fillMaxWidth(), JoystickAxisMode.HORIZONTAL_ONLY,
        value, enabled, resetToken, "steering-control", "方向，向左左转，向右右转，松手回正", onChange, onRelease)
    Row(Modifier.fillMaxWidth().padding(horizontal = 14.dp), horizontalArrangement = Arrangement.SpaceBetween) {
        DirectionLabel("◀  左转")
        DirectionLabel("右转  ▶")
    }
    Spacer(Modifier.height(6.dp))
}

@Composable
private fun ControlCard(
    modifier: Modifier, title: String, icon: ImageVector, enabled: Boolean, compact: Boolean, mirror: Boolean,
    content: @Composable ColumnScope.() -> Unit
) {
    Column(modifier.shadow(3.dp, RoundedCornerShape(28.dp))
        .background(OceanUi.Foam, RoundedCornerShape(28.dp))
        .border(2.dp, Color.White.copy(alpha = .9f), RoundedCornerShape(28.dp))
        .padding(5.dp).alpha(if (enabled) 1f else .48f)) {
        Row(Modifier.padding(horizontal = 12.dp, vertical = if (compact) 6.dp else 10.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(if (compact) 30.dp else 38.dp).background(OceanUi.Blue, CircleShape), contentAlignment = Alignment.Center) {
                Icon(icon, null, tint = Color.White, modifier = Modifier.size(if (compact) 22.dp else 28.dp))
            }
            Text(title, color = OceanUi.Ink, fontSize = if (compact) 17.sp else 20.sp,
                fontWeight = FontWeight.ExtraBold, maxLines = 1, modifier = Modifier.padding(start = 10.dp))
        }
        Box(Modifier.fillMaxWidth().weight(1f).clip(RoundedCornerShape(23.dp))) {
            ControlWellScenery(Modifier.matchParentSize(), mirror)
            Column(Modifier.fillMaxSize().padding(8.dp),
                horizontalAlignment = Alignment.CenterHorizontally, content = content)
        }
    }
}

@Composable
private fun DirectionLabel(label: String) {
    Text(label, fontSize = 14.sp, lineHeight = 18.sp, fontWeight = FontWeight.Bold, color = Color.White,
        modifier = Modifier.background(OceanUi.DeepBlue, CircleShape).padding(horizontal = 14.dp, vertical = 2.dp))
}

/** One pointer per axis, no pointer hand-off and no latched motion. The 88dp grab target is larger than the thumb. */
@Composable
internal fun MomentaryAxisControl(
    modifier: Modifier, axis: JoystickAxisMode, value: Float, enabled: Boolean, resetToken: Int,
    tag: String, description: String, onChange: (Float) -> Unit, onRelease: () -> Unit
) {
    var dimensions by remember { mutableStateOf(IntSize.Zero) }
    var dragging by remember { mutableStateOf(false) }
    val change by rememberUpdatedState(onChange)
    val release by rememberUpdatedState(onRelease)
    val vertical = axis == JoystickAxisMode.VERTICAL_ONLY
    val density = LocalDensity.current
    val thumbPx = with(density) { 26.dp.toPx() }
    val hitPx = with(density) { 44.dp.toPx() }
    val insetPx = with(density) { 4.dp.toPx() }
    Canvas(modifier.testTag(tag).onSizeChanged { dimensions = it }.semantics {
        contentDescription = description
        stateDescription = if (!enabled) "已锁定" else if (value == 0f) "已回中" else "操控中"
        if (!enabled) disabled()
    }.pointerInput(enabled, resetToken, axis) {
        if (!enabled) return@pointerInput
        awaitEachGesture {
            val down = awaitFirstDown(requireUnconsumed = true)
            val center = Offset(dimensions.width / 2f, dimensions.height / 2f)
            // Touching the end of the rail must not suddenly apply full speed.
            if (abs(down.position.x - center.x) > hitPx || abs(down.position.y - center.y) > hitPx) return@awaitEachGesture
            down.consume()
            val origin = down.position
            val span = if (vertical) dimensions.height.toFloat() else dimensions.width.toFloat()
            val radius = min(thumbPx, span * .29f)
            // Short landscape screens still require a deliberate drag, not a few pixels to full speed.
            val travel = (span / 2f - radius - insetPx).coerceAtLeast(hitPx)
            dragging = true
            try {
                while (true) {
                    val pointer = awaitPointerEvent().changes.firstOrNull { it.id == down.id } ?: break
                    if (!pointer.pressed || pointer.isConsumed) break
                    pointer.consume()
                    val delta = pointer.position - origin
                    val vector = VirtualJoystickMath.computeVector(delta.x, delta.y, travel, axisMode = axis)
                    change(if (vertical) vector.y else vector.x)
                }
            } finally {
                dragging = false
                release()
            }
        }
    }) {
        val span = if (vertical) size.height else size.width
        val radius = min(thumbPx, span * .29f)
        val travel = (span / 2f - radius - insetPx).coerceAtLeast(1f)
        val thickness = radius * 2f + insetPx * 2f
        val railSize = if (vertical) Size(thickness, size.height - insetPx * 2) else Size(size.width - insetPx * 2, thickness)
        val railOrigin = center - Offset(railSize.width / 2, railSize.height / 2)
        val railBrush = Brush.verticalGradient(listOf(OceanUi.DeepBlue, Color(0xFF40A7CB)))
        drawRoundRect(railBrush, railOrigin, railSize, CornerRadius(thickness / 2))
        drawRoundRect(Color.White.copy(alpha = .8f), railOrigin, railSize, CornerRadius(thickness / 2), style = Stroke(2.dp.toPx()))
        val railStart = if (vertical) center - Offset(0f, travel) else center - Offset(travel, 0f)
        val railEnd = if (vertical) center + Offset(0f, travel) else center + Offset(travel, 0f)
        drawLine(Color.White.copy(alpha = .13f), railStart, railEnd, 7.dp.toPx(), androidx.compose.ui.graphics.StrokeCap.Round)
        val safeValue = if (enabled) value.coerceIn(-1f, 1f) else 0f
        val thumb = center + if (vertical) Offset(0f, -safeValue * travel) else Offset(safeValue * travel, 0f)
        drawCircle(OceanUi.Ink.copy(alpha = .16f), radius, thumb + Offset(0f, 3.dp.toPx()))
        drawCircle(Brush.verticalGradient(listOf(Color(0xFFB1FFE1), Color(0xFF31DCC0)), thumb.y - radius, thumb.y + radius), radius, thumb)
        drawCircle(Color.White, radius, thumb, style = Stroke((if (dragging) 3 else 2).dp.toPx()))
        for (i in -1..1) {
            val dot = thumb + if (vertical) Offset(i * 6.dp.toPx(), 0f) else Offset(0f, i * 6.dp.toPx())
            drawCircle(OceanUi.Ink.copy(alpha = .28f), 1.5.dp.toPx(), dot)
        }
    }
}
