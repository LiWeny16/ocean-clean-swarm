package com.digua.sparkbotrc.ui

import android.os.SystemClock
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.withFrameMillis
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.digua.sparkbotrc.R
import com.digua.sparkbotrc.server.ArenaMapFrame
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.collectLatest

private const val KT_BOARD_ASPECT_RATIO = 1322f / 650f

internal fun DrawScope.arenaMapOffset(x: Float, y: Float): Offset = Offset(
    (x / ARENA_WIDTH_M).coerceIn(0f, 1f) * size.width,
    (1f - y / ARENA_HEIGHT_M).coerceIn(0f, 1f) * size.height
)

@Composable
internal fun ArenaMapViewport(
    selectedCarId: String,
    frames: StateFlow<ArenaMapFrame?>,
    modifier: Modifier = Modifier,
    drawObjects: DrawScope.() -> Unit = {},
    overlay: @Composable BoxScope.() -> Unit = {}
) {
    val tracker = remember(frames) { ArenaMapPoseTracker() }
    val clock = remember(tracker) { mutableLongStateOf(SystemClock.elapsedRealtime()) }
    LaunchedEffect(frames, tracker) {
        frames.collectLatest { frame ->
            if (frame != null) tracker.update(frame)
            val drawsThrough = tracker.drawsThrough() ?: 0L
            do {
                withFrameMillis { clock.longValue = SystemClock.elapsedRealtime() }
            } while (clock.longValue < drawsThrough)
        }
    }
    val locationHint by remember(tracker, selectedCarId) {
        derivedStateOf {
            when {
                tracker.marker(selectedCarId, clock.longValue)?.stale == false -> null
                tracker.hasLocation(selectedCarId) -> "定位暂失"
                else -> "等待定位"
            }
        }
    }
    val textMeasurer = rememberTextMeasurer()

    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(18.dp),
        color = Color.White,
        border = BorderStroke(2.dp, Color.White)
    ) {
        Box(
            modifier = Modifier.fillMaxSize().padding(3.dp),
            contentAlignment = Alignment.Center
        ) {
            Box(
                modifier = Modifier.aspectRatio(KT_BOARD_ASPECT_RATIO)
                    .fillMaxSize()
                    .clip(RoundedCornerShape(14.dp))
            ) {
                Image(
                    painter = painterResource(R.drawable.arena_final_kt),
                    contentDescription = "蓝色循环终版赛道",
                    contentScale = ContentScale.FillBounds,
                    modifier = Modifier.fillMaxSize()
                )
                Canvas(Modifier.fillMaxSize()) {
                    drawObjects()
                    val now = clock.longValue
                    for (car in DIGUA_PLAYER_FLEET) {
                        val marker = tracker.marker(car.id, now) ?: continue
                        val position = arenaMapOffset(marker.pose.x, marker.pose.y)
                        val mine = car.id == selectedCarId
                        val radius = if (mine) 11.dp.toPx() else 8.5.dp.toPx()
                        val accent = when (marker.penaltyState) {
                            "PENALTY" -> Color(0xFFF43F5E)
                            "RECOVERY", "IMMUNE" -> Color(0xFFF59E0B)
                            "ELIMINATED" -> Color(0xFF657382)
                            else -> car.accent
                        }
                        val alpha = marker.opacity * if (marker.online) 1f else 0.50f
                        if (mine || marker.penaltyState != "NORMAL") {
                            drawCircle(
                                color = accent.copy(alpha = alpha),
                                radius = radius * 1.24f,
                                center = position,
                                style = Stroke(1.8.dp.toPx())
                            )
                        }
                        rotate(-marker.pose.yawDeg, pivot = position) {
                            val nose = Path().apply {
                                moveTo(position.x + radius * 1.57f, position.y)
                                lineTo(position.x + radius * 0.6f, position.y - radius * 0.55f)
                                lineTo(position.x + radius * 0.6f, position.y + radius * 0.55f)
                                close()
                            }
                            drawPath(nose, Color.White.copy(alpha = alpha))
                        }
                        drawCircle(Color.White.copy(alpha = alpha), radius, position)
                        drawCircle(accent.copy(alpha = alpha), radius * 0.78f, position)
                        val label = textMeasurer.measure(
                            text = car.id.removePrefix("A"),
                            style = TextStyle(
                                fontSize = if (mine) 10.sp else 8.sp,
                                fontWeight = FontWeight.Bold
                            )
                        )
                        drawText(
                            textLayoutResult = label,
                            color = Color.White.copy(alpha = alpha),
                            topLeft = position - Offset(label.size.width / 2f, label.size.height / 2f)
                        )
                    }
                }
                overlay()
                locationHint?.let { hint ->
                    Surface(
                        modifier = Modifier.align(Alignment.BottomEnd).padding(5.dp),
                        shape = CircleShape,
                        color = Color(0xE6F4FBFF)
                    ) {
                        Text(
                            text = hint,
                            modifier = Modifier.padding(horizontal = 7.dp, vertical = 2.dp),
                            color = Color(0xFF16426B),
                            fontSize = 10.sp,
                            fontWeight = FontWeight.SemiBold
                        )
                    }
                }
            }
        }
    }
}
