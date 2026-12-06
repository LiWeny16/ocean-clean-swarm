package com.digua.sparkbotrc.ui

import android.app.Activity
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Menu
import androidx.compose.material.icons.rounded.StopCircle
import androidx.compose.material.icons.rounded.Timer
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.digua.sparkbotrc.server.ArenaMapFrame
import com.digua.sparkbotrc.server.TankProtocol
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.delay
import kotlin.math.ceil

internal fun recycleCaption(previous: TankProtocol.ArenaCarSnapshot?, car: TankProtocol.ArenaCarSnapshot): String? {
    if (previous == null || car.score <= previous.score) return null
    val seen = previous.recycleAwards.map { it.id }.toSet()
    val awards = car.recycleAwards.filter { it.id !in seen }
    return awards.joinToString("  ·  ") { it.caption() }.ifEmpty { "分类成功  +${car.score - previous.score}分" }
}

/** Landscape cockpit with two-thumb controls and the live arena map between them. */
@Composable
fun PlayerControlScreen(
    carId: String, matchState: String, remainingS: Float,
    car: TankProtocol.ArenaCarSnapshot?, connected: Boolean, joystick: Pair<Float, Float>,
    onThrottle: (Float) -> Unit, onSteer: (Float) -> Unit, onStop: () -> Unit,
    onBack: () -> Unit, onSettings: () -> Unit, onAdmin: () -> Unit,
    arenaMapFrame: StateFlow<ArenaMapFrame?>? = null,
    onEmergencyStop: (() -> Unit)? = null,
    lobby: TankProtocol.PlayerLobby? = null,
    starting: Boolean = false,
    onStart: () -> Unit = {}
) {
    var menuOpen by remember { mutableStateOf(false) }
    // Cancels both held pointers after a full stop; a fresh touch is required to move again.
    var resetToken by remember { mutableIntStateOf(0) }
    val lifecycleOwner = LocalLifecycleOwner.current
    var resumed by remember(lifecycleOwner) {
        mutableStateOf(lifecycleOwner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED))
    }
    val latestStop by rememberUpdatedState(onStop)
    val stopControls = { resetToken++; latestStop() }
    // Give short landscape phones enough vertical room for two large controls.
    // Edge swipes can still reveal system navigation; leaving the cockpit restores the previous bars.
    val window = (LocalContext.current as? Activity)?.window
    val view = LocalView.current
    DisposableEffect(window, view) {
        val bars = window?.let { WindowCompat.getInsetsController(it, view) }
        val previousBehavior = bars?.systemBarsBehavior
        val insets = ViewCompat.getRootWindowInsets(view)
        val restoreStatus = insets?.isVisible(WindowInsetsCompat.Type.statusBars()) != false
        val restoreNavigation = insets?.isVisible(WindowInsetsCompat.Type.navigationBars()) != false
        bars?.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        bars?.hide(WindowInsetsCompat.Type.systemBars())
        onDispose {
            if (restoreStatus) bars?.show(WindowInsetsCompat.Type.statusBars())
            if (restoreNavigation) bars?.show(WindowInsetsCompat.Type.navigationBars())
            if (previousBehavior != null) bars?.systemBarsBehavior = previousBehavior
        }
    }
    DisposableEffect(lifecycleOwner, carId) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) resumed = true
            if (event == Lifecycle.Event.ON_PAUSE || event == Lifecycle.Event.ON_STOP) {
                resumed = false
                resetToken++
                latestStop()
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(observer)
            latestStop()
        }
    }
    val enabled = resumed && !menuOpen && connected && TankProtocol.permitsManualDrive(matchState) &&
        car?.online == true && !car.locked && car.penaltyState !in setOf("PENALTY", "ELIMINATED")
    LaunchedEffect(enabled, carId) { if (!enabled) stopControls() }
    val context = LocalContext.current
    val active = resumed && connected && car != null && matchState == "running"
    var prior by remember(carId, active) { mutableStateOf(car) }
    var reward by remember(carId, active) { mutableStateOf<String?>(null) }
    LaunchedEffect(carId, active, car?.score, car?.penaltyState, car?.recycleAwards) {
        if (active) {
            val previous = prior
            if (previous != null && car.penaltyState in setOf("PENALTY", "ELIMINATED") && previous.penaltyState != car.penaltyState) {
                GameHaptics.penaltyAlert(context)
            }
            val earned = recycleCaption(previous, car)
            if (earned != null) {
                reward = earned
                GameHaptics.recycleSuccess(context)
            }
        }
        prior = car
    }
    LaunchedEffect(reward, car?.score) {
        if (reward != null) {
            delay(2200)
            reward = null
        }
    }
    BackHandler { stopControls(); onBack() }

    Box(Modifier.fillMaxSize().testTag("player-screen")) {
        OceanBackground()
        BoxWithConstraints(Modifier.fillMaxSize().safeDrawingPadding().padding(horizontal = 18.dp, vertical = 8.dp)) {
            val compact = maxHeight < 370.dp
            Column(Modifier.fillMaxSize()) {
                PlayerTopBar(carId, remainingS, menuOpen,
                    lobby = lobby, matchState = matchState, connected = connected, starting = starting,
                    onStart = { stopControls(); onStart() },
                    onBack = { stopControls(); onBack() },
                    onMenu = { stopControls(); menuOpen = true },
                    onDismiss = { menuOpen = false },
                    onSettings = { menuOpen = false; stopControls(); onSettings() },
                    onAdmin = { menuOpen = false; stopControls(); onAdmin() },
                    onEmergencyStop = onEmergencyStop?.let { emergency -> {
                        resetToken++
                        emergency()
                    } })
                Box(Modifier.fillMaxWidth().height(if (compact) 108.dp else 126.dp)) {
                    PlayerHudScenery(Modifier.matchParentSize())
                    Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.Center) {
                        ScorePanel(car?.score ?: 0, compact)
                        if (reward == null) StatsRow(car, compact) else {
                            Text(reward.orEmpty(), color = OceanUi.Ink, fontWeight = FontWeight.Bold,
                                fontSize = if (compact) 14.sp else 16.sp, maxLines = 1,
                                modifier = Modifier.background(OceanUi.Foam, CircleShape)
                                    .padding(horizontal = 16.dp, vertical = 3.dp))
                        }
                        Spacer(Modifier.height(4.dp))
                        PenaltyStateBanner(connected, matchState, car, compact)
                    }
                }
                Row(Modifier.fillMaxWidth().weight(1f).padding(vertical = 4.dp),
                    horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                    ThrottleControlCard(Modifier.weight(1f).fillMaxHeight(), joystick.second,
                        enabled, compact, resetToken, onThrottle, stopControls)
                    if (arenaMapFrame != null) {
                        ArenaMapViewport(carId, arenaMapFrame, Modifier.weight(1.5f).fillMaxHeight())
                    }
                    SteeringControlCard(Modifier.weight(1f).fillMaxHeight(), joystick.first,
                        enabled, compact, resetToken, onSteer, { onSteer(0f) })
                }
            }
        }
    }
}

@Composable
private fun PlayerTopBar(
    carId: String, remainingS: Float, menuOpen: Boolean,
    onBack: () -> Unit, onMenu: () -> Unit, onDismiss: () -> Unit,
    onSettings: () -> Unit, onAdmin: () -> Unit, onEmergencyStop: (() -> Unit)?,
    lobby: TankProtocol.PlayerLobby?, matchState: String, connected: Boolean, starting: Boolean, onStart: () -> Unit
) {
    Row(Modifier.fillMaxWidth().height(48.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onBack, Modifier.size(48.dp).background(OceanUi.DeepBlue, CircleShape)) {
            Icon(Icons.AutoMirrored.Rounded.ArrowBack, "返回选车", tint = Color.White, modifier = Modifier.size(28.dp))
        }
        Column(Modifier.weight(1f).padding(start = 10.dp)) {
            Text("蓝色循环 · $carId", color = Color.White, fontSize = 18.sp, fontWeight = FontWeight.ExtraBold, maxLines = 1)
            Text(lobby?.let { "已登船 ${it.boarded}/${it.capacity} 人" } ?: "正在同步登船人数",
                color = Color.White, fontSize = 12.sp, maxLines = 1, modifier = Modifier.testTag("boarded-count"))
        }
        if (matchState == "idle" || matchState == "finished" || starting) {
            val host = lobby?.hostCar
            if (host == carId) {
                Button(onClick = onStart, enabled = connected && !starting, shape = CircleShape,
                    colors = ButtonDefaults.buttonColors(containerColor = OceanUi.Mint, contentColor = OceanUi.Ink),
                    contentPadding = PaddingValues(horizontal = 16.dp), modifier = Modifier.testTag("player-start")) {
                    Text(if (starting) "正在开赛…" else "开始游戏", fontWeight = FontWeight.ExtraBold)
                }
            } else if (host != null) {
                Text("等待 ${host} 船长开赛", fontSize = 13.sp, fontWeight = FontWeight.Bold, color = Color.White)
            }
            Spacer(Modifier.width(10.dp))
        }
        Row(Modifier.background(OceanUi.Mint, CircleShape).border(2.dp, Color.White.copy(alpha = .8f), CircleShape)
            .padding(horizontal = 15.dp, vertical = 7.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.Timer, null, tint = OceanUi.Ink, modifier = Modifier.size(24.dp))
            Spacer(Modifier.width(6.dp))
            Text("${ceil(remainingS.coerceAtLeast(0f)).toInt()} 秒", color = OceanUi.Ink,
                fontSize = 21.sp, fontWeight = FontWeight.ExtraBold, modifier = Modifier.testTag("match-time"))
        }
        Spacer(Modifier.width(12.dp))
        if (onEmergencyStop != null) {
            IconButton(onEmergencyStop, Modifier.size(48.dp).background(Color(0xFFCC304F), CircleShape)) {
                Icon(Icons.Rounded.StopCircle, "急停小车和机器狗", tint = Color.White, modifier = Modifier.size(26.dp))
            }
            Spacer(Modifier.width(10.dp))
        }
        Box {
            IconButton(onMenu, Modifier.size(48.dp).background(OceanUi.DeepBlue, CircleShape)) {
                Icon(Icons.Rounded.Menu, "菜单", tint = Color.White, modifier = Modifier.size(28.dp))
            }
            DropdownMenu(expanded = menuOpen, onDismissRequest = onDismiss) {
                DropdownMenuItem(text = { Text("连接设置") }, onClick = onSettings)
                DropdownMenuItem(text = { Text("管理入口 · PIN 验证") }, onClick = onAdmin)
            }
        }
    }
}

@Composable
private fun ScorePanel(score: Int, compact: Boolean) {
    Box(Modifier.height(if (compact) 48.dp else 62.dp).background(OceanUi.DeepBlue, RoundedCornerShape(40.dp))
        .padding(horizontal = 38.dp, vertical = 0.dp), contentAlignment = Alignment.Center) {
        Text("$score 分", color = Color.White, fontSize = if (compact) 34.sp else 48.sp,
            lineHeight = if (compact) 40.sp else 56.sp, fontWeight = FontWeight.ExtraBold,
            modifier = Modifier.testTag("player-score"))
    }
}

@Composable
private fun StatsRow(car: TankProtocol.ArenaCarSnapshot?, compact: Boolean) {
    Text("泡沫 ${car?.foamCount ?: 0}   ·   瓶盖 ${car?.bottleCapCount ?: 0}   ·   鱼网 ${car?.fishingNetCount ?: 0}",
        color = OceanUi.Ink, fontSize = if (compact) 14.sp else 16.sp, lineHeight = if (compact) 18.sp else 22.sp,
        fontWeight = FontWeight.Bold, maxLines = 1,
        modifier = Modifier.testTag("recycling-counts").padding(top = 3.dp)
            .background(OceanUi.Foam, CircleShape).padding(horizontal = 24.dp, vertical = 3.dp))
}

@Composable
internal fun PenaltyStateBanner(connected: Boolean, matchState: String, car: TankProtocol.ArenaCarSnapshot?, compact: Boolean = false) {
    val penalty = car?.penaltyState == "PENALTY"
    val recovery = car?.penaltyState == "RECOVERY"
    val eliminated = car?.penaltyState == "ELIMINATED"
    val immune = car?.penaltyState == "IMMUNE"
    val hint = when {
        !connected || car?.online != true -> "连接中 · 小车已停止"
        eliminated -> "第 3 次触险 · 本局出局"
        penalty && matchState == "idle" -> "练习罚停 · 剩余 ${ceil(car.penaltyRemainingS).toInt()} 秒"
        penalty -> "第 ${car.penaltyCount.coerceAtLeast(1)} 次警告 · 罚停 ${ceil(car.penaltyRemainingS).toInt()} 秒"
        matchState == "preparing" -> "垃圾投放中 · 请在港口等待"
        matchState == "finished" -> "比赛结束 · 谢谢一起清理海洋"
        matchState == "paused" -> "比赛暂停 · 操控已锁定"
        immune -> "无敌 ${ceil(car.penaltyRemainingS).toInt()} 秒 · 可以全速驶出"
        recovery -> "请驶离危险区域 · 半速行驶 · 暂不可得分"
        car.locked -> "操控暂时锁定 · 请稍候"
        matchState == "idle" -> "赛前试车 · 松开摇杆即停止"
        !TankProtocol.permitsManualDrive(matchState) -> "等待主控同步"
        else -> "松开摇杆即停止"
    }
    Text(hint, fontSize = if (compact) 12.sp else 14.sp, lineHeight = if (compact) 16.sp else 20.sp,
        fontWeight = FontWeight.Bold, maxLines = 1,
        color = if (penalty || recovery || immune) OceanUi.Ink else Color.White,
        modifier = Modifier.testTag("control-hint")
            .background(when { eliminated -> Color(0xFF7C2933); penalty -> Color(0xFFFFD8C1); recovery || immune -> Color(0xFFFFEEAA); else -> OceanUi.DeepBlue }, CircleShape)
            .padding(horizontal = 18.dp, vertical = 2.dp))
}
