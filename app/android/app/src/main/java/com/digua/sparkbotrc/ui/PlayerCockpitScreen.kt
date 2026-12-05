package com.digua.sparkbotrc.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.digua.sparkbotrc.server.TankProtocol
import kotlin.math.ceil

/** Competition player surface: own status and controls; administration lives on the PIN-protected panel. */
@Composable
fun PlayerCockpitScreen(
    carId: String, matchState: String, remainingS: Float,
    car: TankProtocol.ArenaCarSnapshot?, connected: Boolean, joystick: Pair<Float, Float>,
    onThrottle: (Float) -> Unit, onSteer: (Float) -> Unit,
    onBack: () -> Unit, onSettings: () -> Unit, onAdmin: () -> Unit
) {
    val enabled = connected && matchState == "running" && car?.locked == false && car.penaltyState != "PENALTY"
    val faceExpression = rememberDiguaExpression(carId, car, matchState, connected)
    var menu by remember { mutableStateOf(false) }
    LaunchedEffect(enabled) { if (!enabled) { onThrottle(0f); onSteer(0f) } }
    Box(Modifier.fillMaxSize().background(CockpitColors.Background)) {
        OceanIslandBackdrop()
        Column(Modifier.fillMaxSize().safeDrawingPadding().padding(12.dp)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = onBack) { Text("返港") }
                Text("蓝色循环 · $carId", fontWeight = FontWeight.Bold, color = CockpitColors.TextPrimary,
                    modifier = Modifier.weight(1f))
                Text("${ceil(remainingS).toInt()} 秒", color = CockpitColors.TextPrimary)
                Box {
                    IconButton(onClick = { menu = true }) { Icon(Icons.Rounded.MoreVert, "菜单") }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                        DropdownMenuItem(text = { Text("连接设置") }, onClick = { menu = false; onSettings() })
                        DropdownMenuItem(text = { Text("管理员 · PIN 验证") }, onClick = { menu = false; onAdmin() })
                    }
                }
            }
            Column(Modifier.fillMaxWidth().weight(.48f), verticalArrangement = Arrangement.Center,
                horizontalAlignment = Alignment.CenterHorizontally) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    DiguaFace(faceExpression, Modifier.size(56.dp))
                    Column {
                        Text("${car?.score ?: 0} 分", fontSize = 30.sp, fontWeight = FontWeight.Bold, color = CockpitColors.TextPrimary)
                        Text("泡沫 ${car?.foamCount ?: 0}  ·  瓶盖 ${car?.bottleCapCount ?: 0}  ·  鱼网 ${car?.fishingNetCount ?: 0}",
                            color = CockpitColors.TextSecondary)
                    }
                }
                Text(when {
                    !connected -> "连接中，小车已停止"
                    car?.penaltyState == "PENALTY" -> "惩罚 ${ceil(car.penaltyRemainingS).toInt()} 秒 · 摇杆已锁定"
                    car?.penaltyState == "RECOVERY" -> "请驶离危险区域 · 半速行驶 · 暂不可得分"
                    matchState == "preparing" -> "机械臂投放中，请在港口等待"
                    matchState == "running" -> "松开摇杆即停止"
                    matchState == "finished" -> "比赛结束，感谢一起清理海洋"
                    else -> "等待比赛开始或继续"
                }, color = CockpitColors.TextPrimary, modifier = Modifier.padding(top = 6.dp))
            }
            Box(Modifier.fillMaxWidth().weight(.52f)) {
                Row(Modifier.fillMaxSize().alpha(if (enabled) 1f else .4f), horizontalArrangement = Arrangement.spacedBy(20.dp)) {
                    ThrottleStickPanel(Modifier.weight(1f).fillMaxHeight(), joystick.second,
                        onThrottleChanged = { if (enabled) onThrottle(it) })
                    SteerStickPanel(Modifier.weight(1f).fillMaxHeight(), joystick.first,
                        onSteerChanged = { if (enabled) onSteer(it) })
                }
                if (!enabled) Box(Modifier.matchParentSize().pointerInput(Unit) {
                    awaitPointerEventScope { while (true) awaitPointerEvent(PointerEventPass.Initial).changes.forEach { it.consume() } }
                })
            }
        }
    }
}
