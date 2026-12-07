package com.digua.sparkbotrc.ui

import android.os.SystemClock
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Anchor
import androidx.compose.material.icons.rounded.BatteryChargingFull
import androidx.compose.material.icons.rounded.BatteryStd
import androidx.compose.material.icons.rounded.Bolt
import androidx.compose.material.icons.rounded.DirectionsBoat
import androidx.compose.material.icons.rounded.LightMode
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Speed
import androidx.compose.material.icons.rounded.StopCircle
import androidx.compose.material.icons.rounded.Vibration
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.digua.sparkbotrc.server.ArenaMapFrame
import com.digua.sparkbotrc.server.ServerStatus
import com.digua.sparkbotrc.server.TankProtocol
import java.util.Locale
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.StateFlow
import kotlin.math.abs

@Composable
fun CockpitScreen(
    hubMode: Boolean,
    hubConnected: Boolean,
    selectedCarId: String,
    matchState: String,
    matchRemainingS: Float,
    leaderboard: List<TankProtocol.LeaderboardEntry>,
    arenaScores: TankProtocol.ArenaScores,
    arenaCars: Map<String, TankProtocol.ArenaCarSnapshot>,
    arenaMapFrame: StateFlow<ArenaMapFrame?>,
    serverStatus: ServerStatus,
    clientConnected: Boolean,
    clientAddress: String?,
    telemetry: TankProtocol.Telemetry?,
    rttMs: Long?,
    joystickXY: Pair<Float, Float>,
    selectedSpeedGear: Float,
    selectedLightMode: Int,
    onBackToDock: () -> Unit,
    onReconnectHub: () -> Unit,
    onThrottleChanged: (Float) -> Unit,
    onSteerChanged: (Float) -> Unit,
    onSelectSpeedGear: (Float) -> Unit,
    onSelectLightMode: (Int) -> Unit,
    onShakeClick: () -> Unit,
    onGameEventClick: (String, String) -> Unit,
    onDogReactClick: (String) -> Unit,
    onDanceClick: () -> Unit,
    onEmergencyStop: () -> Unit,
    onRetryServer: () -> Unit,
    onOpenSettings: () -> Unit,
    onOpenAdmin: () -> Unit = {},
    onStopPlayerMotion: () -> Unit,
    playerLobby: TankProtocol.PlayerLobby? = null,
    startingMatch: Boolean = false,
    onStartMatch: () -> Unit = {},
    continuousDemo: Boolean = false
) {
    if (hubMode) {
        PlayerCockpitScreen(selectedCarId, matchState, matchRemainingS, arenaCars[selectedCarId],
            hubConnected && clientConnected, joystickXY, onThrottleChanged, onSteerChanged, onStopPlayerMotion,
            onBackToDock, onOpenSettings, onOpenAdmin, arenaMapFrame, onEmergencyStop,
            playerLobby, startingMatch, onStartMatch, continuousDemo)
        return
    }
    val context = LocalContext.current
    val boundSnapshot = arenaCars[selectedCarId]
    val penaltyState = boundSnapshot?.penaltyState ?: "NORMAL"
    var faceReaction by remember(selectedCarId) { mutableStateOf<Pair<String, Long>?>(null) }
    LaunchedEffect(faceReaction) {
        if (faceReaction != null) {
            delay(2200)
            faceReaction = null
        }
    }
    fun react(expression: String) {
        faceReaction = expression to SystemClock.uptimeMillis()
    }
    val faceExpression = rememberDiguaExpression(
        carId = selectedCarId,
        snapshot = boundSnapshot,
        matchState = matchState,
        online = clientConnected,
        reaction = faceReaction?.first
    )

    var prevPenalty by remember { mutableStateOf(penaltyState) }
    LaunchedEffect(penaltyState) {
        if (penaltyState == "PENALTY" && prevPenalty != "PENALTY") {
            GameHaptics.penaltyAlert(context)
        }
        prevPenalty = penaltyState
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(CockpitColors.Background)
    ) {
        OceanIslandBackdrop()

        Column(
            modifier = Modifier
                .fillMaxSize()
                .safeDrawingPadding()
                .padding(horizontal = 8.dp, vertical = 4.dp),
            verticalArrangement = Arrangement.spacedBy(5.dp)
        ) {
            TelemetryBar(
                hubMode = hubMode,
                hubConnected = hubConnected,
                selectedCarId = selectedCarId,
                matchState = matchState,
                matchRemainingS = matchRemainingS,
                leaderboard = leaderboard,
                arenaScores = arenaScores,
                arenaCars = arenaCars,
                serverStatus = serverStatus,
                clientConnected = clientConnected,
                clientAddress = clientAddress,
                telemetry = telemetry,
                rttMs = rttMs,
                onBackToDock = {
                    GameHaptics.helmTick(context)
                    onBackToDock()
                },
                onReconnectHub = onReconnectHub,
                onRetryServer = onRetryServer,
                onOpenSettings = onOpenSettings
            )

            if (penaltyState == "PENALTY" || penaltyState == "RECOVERY") {
                val isPen = penaltyState == "PENALTY"
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = (if (isPen) CockpitColors.Crimson else CockpitColors.Amber).copy(alpha = 0.24f),
                    border = BorderStroke(1.dp, if (isPen) CockpitColors.Crimson else CockpitColors.Amber),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.Center
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.Warning,
                            contentDescription = null,
                            tint = if (isPen) CockpitColors.Crimson else CockpitColors.Amber,
                            modifier = Modifier.size(15.dp)
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = if (isPen) {
                                "触碰漩涡/浮标！地瓜号停机罚时 3 秒（底盘红闪 w9）"
                            } else {
                                "低速脱困保护中：限速 50% · 暂不可得分 · 请迅速驶回安全海域（底盘白闪 w10）"
                            },
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Bold,
                            color = CockpitColors.TextPrimary
                        )
                    }
                }
            }

            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                ThrottleStickPanel(
                    modifier = Modifier
                        .weight(0.9f)
                        .fillMaxHeight(),
                    throttleY = joystickXY.second,
                    onThrottleChanged = onThrottleChanged
                )

                CenterConsolePanel(
                    modifier = Modifier
                        .weight(1.2f)
                        .fillMaxHeight(),
                    hubMode = hubMode,
                    faceExpression = faceExpression,
                    joystickXY = joystickXY,
                    selectedSpeedGear = selectedSpeedGear,
                    selectedLightMode = selectedLightMode,
                    onSelectSpeedGear = { coeff ->
                        GameHaptics.helmTick(context)
                        onSelectSpeedGear(coeff)
                    },
                    onSelectLightMode = { mode ->
                        GameHaptics.helmTick(context)
                        onSelectLightMode(mode)
                    },
                    onShakeClick = {
                        GameHaptics.actionPulse(context)
                        onShakeClick()
                    },
                    onGameEventClick = { ev, msg ->
                        GameHaptics.actionPulse(context)
                        onGameEventClick(ev, msg)
                    },
                    onDogReactClick = { ev ->
                        GameHaptics.actionPulse(context)
                        onDogReactClick(ev)
                    },
                    onDanceClick = {
                        GameHaptics.actionPulse(context)
                        react("happy")
                        onDanceClick()
                    },
                    onEmergencyStop = {
                        GameHaptics.penaltyAlert(context)
                        react("shocked")
                        onEmergencyStop()
                    }
                )

                SteerStickPanel(
                    modifier = Modifier
                        .weight(0.9f)
                        .fillMaxHeight(),
                    steerX = joystickXY.first,
                    onSteerChanged = onSteerChanged
                )
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun TelemetryBar(
    hubMode: Boolean,
    hubConnected: Boolean,
    selectedCarId: String,
    matchState: String,
    matchRemainingS: Float,
    leaderboard: List<TankProtocol.LeaderboardEntry>,
    arenaScores: TankProtocol.ArenaScores,
    arenaCars: Map<String, TankProtocol.ArenaCarSnapshot>,
    serverStatus: ServerStatus,
    clientConnected: Boolean,
    clientAddress: String?,
    telemetry: TankProtocol.Telemetry?,
    rttMs: Long?,
    onBackToDock: () -> Unit,
    onReconnectHub: () -> Unit,
    onRetryServer: () -> Unit,
    onOpenSettings: () -> Unit
) {
    Surface(
        shape = RoundedCornerShape(14.dp),
        color = CockpitColors.Surface,
        border = BorderStroke(1.dp, CockpitColors.Border),
        modifier = Modifier.fillMaxWidth()
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 8.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp)
        ) {
            FlowRow(
                modifier = Modifier.weight(1f),
                horizontalArrangement = Arrangement.spacedBy(5.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                if (hubMode) {
                    val shipAccent = DIGUA_PLAYER_FLEET.firstOrNull { it.id == selectedCarId }?.accent ?: CockpitColors.PrimaryCyan
                    Surface(
                        onClick = onBackToDock,
                        shape = RoundedCornerShape(8.dp),
                        color = CockpitColors.SurfaceElevated,
                        border = BorderStroke(1.dp, CockpitColors.Border)
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 7.dp, vertical = 3.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(3.dp)
                        ) {
                            Icon(
                                imageVector = Icons.AutoMirrored.Rounded.ArrowBack,
                                contentDescription = "返港",
                                tint = CockpitColors.TextSecondary,
                                modifier = Modifier.size(12.dp)
                            )
                            Text(
                                text = "返港换船",
                                fontSize = 11.sp,
                                fontWeight = FontWeight.SemiBold,
                                color = CockpitColors.TextPrimary
                            )
                        }
                    }

                    Surface(
                        shape = RoundedCornerShape(8.dp),
                        color = shipAccent.copy(alpha = 0.22f),
                        border = BorderStroke(1.dp, shipAccent)
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(4.dp)
                        ) {
                            Icon(
                                imageVector = Icons.Rounded.DirectionsBoat,
                                contentDescription = null,
                                tint = shipAccent,
                                modifier = Modifier.size(12.dp)
                            )
                            Text(
                                text = shipTitleFor(selectedCarId),
                                fontWeight = FontWeight.ExtraBold,
                                fontSize = 11.sp,
                                color = CockpitColors.TextPrimary
                            )
                        }
                    }
                    val boundSnapshot = arenaCars[selectedCarId]
                    val myEntry = leaderboard.firstOrNull { it.carId == selectedCarId }
                    val myScore = myEntry?.score ?: boundSnapshot?.score ?: 0
                    val rankSuffix = myEntry?.let { " · #${it.rank}" } ?: ""
                    StatusPill(
                        label = "${matchState.uppercase()} ${String.format(Locale.US, "%.0fs", matchRemainingS)}",
                        accentColor = if (matchState == "running") CockpitColors.Emerald else CockpitColors.PrimaryCyan,
                        leadingDot = matchState == "running"
                    )
                    StatusPill(
                        label = "${myScore}分$rankSuffix (总${arenaScores.total})",
                        accentColor = CockpitColors.SandGold,
                        leadingDot = false
                    )
                    when (boundSnapshot?.penaltyState) {
                        "PENALTY" -> StatusPill(
                            label = "漩涡锁船 3s",
                            accentColor = CockpitColors.Crimson,
                            leadingDot = true
                        )
                        "RECOVERY" -> StatusPill(
                            label = "低速脱困 50%",
                            accentColor = CockpitColors.Amber,
                            leadingDot = true
                        )
                    }
                }

                val activeTelemetry = if (clientConnected) telemetry else null

                val (connText, connColor) = when {
                    hubMode && !hubConnected ->
                        "连接主控中 · 点击重连" to CockpitColors.Amber
                    hubMode && hubConnected && !clientConnected ->
                        "主控已连 · 等待 $selectedCarId" to CockpitColors.Amber
                    clientConnected -> {
                        val ipLabel = clientAddress ?: activeTelemetry?.ip.orEmpty()
                        val rttText = rttMs?.let { " · ${it}ms" } ?: ""
                        "已连接 ${ipLabel.ifBlank { selectedCarId }}$rttText" to CockpitColors.Emerald
                    }
                    serverStatus is ServerStatus.Listening ->
                        "等待连接 WS:${serverStatus.port}" to CockpitColors.Amber
                    serverStatus is ServerStatus.Starting ->
                        "启动中 :${serverStatus.port}" to CockpitColors.Amber
                    serverStatus is ServerStatus.Error ->
                        "服务异常 · 点击重试" to CockpitColors.Crimson
                    else ->
                        "服务未启动" to CockpitColors.TextSecondary
                }

                StatusPill(
                    label = connText,
                    accentColor = connColor,
                    leadingDot = true,
                    onClick = when {
                        hubMode -> onReconnectHub
                        serverStatus is ServerStatus.Error || serverStatus is ServerStatus.Stopped -> onRetryServer
                        else -> null
                    }
                )

                val batteryLabel: String
                val batteryColor: Color
                val batteryIcon: ImageVector
                if (activeTelemetry == null) {
                    batteryLabel = "--"
                    batteryColor = CockpitColors.TextSecondary
                    batteryIcon = Icons.Rounded.BatteryStd
                } else if (activeTelemetry.batteryPct < 0) {
                    batteryLabel = "底盘未上报"
                    batteryColor = CockpitColors.TextSecondary
                    batteryIcon = Icons.Rounded.BatteryStd
                } else {
                    val chargeTag = if (activeTelemetry.charging) " 充电" else ""
                    batteryLabel = "${activeTelemetry.batteryPct}%$chargeTag"
                    batteryColor = when {
                        activeTelemetry.charging -> CockpitColors.PrimaryCyan
                        activeTelemetry.batteryPct <= 20 -> CockpitColors.Crimson
                        activeTelemetry.batteryPct <= 45 -> CockpitColors.Amber
                        else -> CockpitColors.Emerald
                    }
                    batteryIcon = if (activeTelemetry.charging) {
                        Icons.Rounded.BatteryChargingFull
                    } else {
                        Icons.Rounded.BatteryStd
                    }
                }
                TelemetryBadge(icon = batteryIcon, text = batteryLabel, accent = batteryColor)

                val chassisOnline = activeTelemetry?.chassisOnline == true
                StatusPill(
                    label = if (chassisOnline) "底盘在线" else "底盘离线",
                    accentColor = if (chassisOnline) CockpitColors.Emerald else CockpitColors.TextSecondary,
                    leadingDot = true
                )

                val versionText = activeTelemetry?.version?.takeIf { it.isNotBlank() }?.let { "v$it" } ?: "v--"
                TelemetryBadge(icon = Icons.Rounded.Bolt, text = versionText, accent = CockpitColors.PrimaryCyan)

                val wifiText = if (activeTelemetry != null && activeTelemetry.ssid.isNotBlank()) {
                    "${activeTelemetry.ssid} (${activeTelemetry.rssi}dBm)"
                } else {
                    "Wi-Fi --"
                }
                TelemetryBadge(icon = Icons.Rounded.Wifi, text = wifiText, accent = CockpitColors.TextPrimary)

                val sramText = if (activeTelemetry != null && activeTelemetry.freeSram > 0) {
                    String.format(Locale.US, "SRAM %.0fKB", activeTelemetry.freeSram / 1024.0)
                } else {
                    "SRAM --"
                }
                TelemetryBadge(icon = Icons.Rounded.Memory, text = sramText, accent = CockpitColors.TextSecondary)
            }

            IconButton(
                onClick = onOpenSettings,
                modifier = Modifier
                    .size(36.dp)
                    .background(CockpitColors.SurfaceElevated, CircleShape)
            ) {
                Icon(
                    imageVector = Icons.Rounded.Settings,
                    contentDescription = "设置",
                    tint = CockpitColors.PrimaryCyan
                )
            }
        }
    }
}

@Composable
internal fun ThrottleStickPanel(
    modifier: Modifier,
    throttleY: Float,
    onThrottleChanged: (Float) -> Unit
) {
    val context = LocalContext.current
    var wasEngaged by remember { mutableStateOf(false) }

    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(16.dp),
        color = CockpitColors.Surface,
        border = BorderStroke(1.dp, CockpitColors.Border)
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 10.dp, vertical = 8.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.SpaceBetween
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "🌊 推进器 (航速)",
                    style = MaterialTheme.typography.labelLarge,
                    color = CockpitColors.TextSecondary
                )
                Text(
                    text = String.format(Locale.US, "Y: %+.2f", throttleY),
                    fontFamily = FontFamily.Monospace,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Bold,
                    color = if (throttleY == 0f) CockpitColors.TextSecondary else CockpitColors.PrimaryCyan
                )
            }

            Text(
                text = "▲ 全速向前",
                fontSize = 12.sp,
                fontWeight = FontWeight.SemiBold,
                color = if (throttleY > 0.05f) CockpitColors.Emerald else CockpitColors.TextSecondary
            )

            Box(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .padding(vertical = 4.dp),
                contentAlignment = Alignment.Center
            ) {
                VirtualJoystick(
                    modifier = Modifier.fillMaxSize(),
                    axisMode = JoystickAxisMode.VERTICAL_ONLY,
                    accentColor = CockpitColors.PrimaryCyan,
                    onPositionChanged = { _, y ->
                        val engaged = abs(y) > 0.06f
                        if (engaged && !wasEngaged) {
                            GameHaptics.helmTick(context)
                        }
                        wasEngaged = engaged
                        onThrottleChanged(y)
                    }
                )
            }

            Text(
                text = "▼ 倒车退航",
                fontSize = 12.sp,
                fontWeight = FontWeight.SemiBold,
                color = if (throttleY < -0.05f) CockpitColors.Amber else CockpitColors.TextSecondary
            )
        }
    }
}

@Composable
internal fun SteerStickPanel(
    modifier: Modifier,
    steerX: Float,
    onSteerChanged: (Float) -> Unit
) {
    val context = LocalContext.current
    var wasEngaged by remember { mutableStateOf(false) }

    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(16.dp),
        color = CockpitColors.Surface,
        border = BorderStroke(1.dp, CockpitColors.Border)
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 10.dp, vertical = 8.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.SpaceBetween
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "🧭 海洋舵盘 (转向)",
                    style = MaterialTheme.typography.labelLarge,
                    color = CockpitColors.TextSecondary
                )
                Text(
                    text = String.format(Locale.US, "X: %+.2f", steerX),
                    fontFamily = FontFamily.Monospace,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Bold,
                    color = if (steerX == 0f) CockpitColors.TextSecondary else CockpitColors.SandGold
                )
            }

            Box(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth(),
                contentAlignment = Alignment.Center
            ) {
                VirtualJoystick(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(140.dp),
                    axisMode = JoystickAxisMode.HORIZONTAL_ONLY,
                    accentColor = CockpitColors.Turquoise,
                    onPositionChanged = { x, _ ->
                        val engaged = abs(x) > 0.06f
                        if (engaged && !wasEngaged) {
                            GameHaptics.helmTick(context)
                        }
                        wasEngaged = engaged
                        onSteerChanged(x)
                    }
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text(
                    text = "◀ 左旋",
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = if (steerX < -0.05f) CockpitColors.Amber else CockpitColors.TextSecondary
                )
                Text(
                    text = "差速转向",
                    fontSize = 11.sp,
                    color = CockpitColors.TextSecondary
                )
                Text(
                    text = "右旋 ▶",
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = if (steerX > 0.05f) CockpitColors.Amber else CockpitColors.TextSecondary
                )
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CenterConsolePanel(
    modifier: Modifier,
    hubMode: Boolean,
    faceExpression: String,
    joystickXY: Pair<Float, Float>,
    selectedSpeedGear: Float,
    selectedLightMode: Int,
    onSelectSpeedGear: (Float) -> Unit,
    onSelectLightMode: (Int) -> Unit,
    onShakeClick: () -> Unit,
    onGameEventClick: (String, String) -> Unit,
    onDogReactClick: (String) -> Unit,
    onDanceClick: () -> Unit,
    onEmergencyStop: () -> Unit
) {
    val (x, y) = joystickXY
    val (leftPct, rightPct) = VirtualJoystickMath.computeDifferentialTracks(x, y, selectedSpeedGear)
    val motionSummary = when {
        abs(x) < 0.05f && abs(y) < 0.05f -> "待命 STOP"
        abs(y) < 0.05f && x < 0f -> "原地左旋"
        abs(y) < 0.05f && x > 0f -> "原地右旋"
        y > 0f && abs(x) < 0.05f -> "直行前进"
        y < 0f && abs(x) < 0.05f -> "直行后退"
        y > 0f && x > 0f -> "前右差速"
        y > 0f && x < 0f -> "前左差速"
        y < 0f && x > 0f -> "后右差速"
        else -> "后左差速"
    }

    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(16.dp),
        color = CockpitColors.Surface,
        border = BorderStroke(1.dp, CockpitColors.Border)
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 8.dp, vertical = 6.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            Column(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                // Head display alongside the differential drive readout.
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = CockpitColors.SurfaceElevated,
                    border = BorderStroke(1.dp, CockpitColors.Border),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 8.dp, vertical = 4.dp),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        DiguaFace(faceExpression, Modifier.size(46.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = motionSummary,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.SemiBold,
                                color = if (leftPct == 0 && rightPct == 0) CockpitColors.TextSecondary else CockpitColors.Emerald
                            )
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                Text(
                                    text = String.format(Locale.US, "L %+d%%", leftPct),
                                    fontFamily = FontFamily.Monospace,
                                    fontSize = 11.sp,
                                    fontWeight = FontWeight.Bold,
                                    color = if (leftPct == 0) CockpitColors.TextSecondary else CockpitColors.PrimaryCyan
                                )
                                Text(
                                    text = String.format(Locale.US, "R %+d%%", rightPct),
                                    fontFamily = FontFamily.Monospace,
                                    fontSize = 11.sp,
                                    fontWeight = FontWeight.Bold,
                                    color = if (rightPct == 0) CockpitColors.TextSecondary else CockpitColors.PrimaryCyan
                                )
                            }
                        }
                    }
                }

                // Speed gears
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(5.dp)
                ) {
                    val gears = listOf(
                        0.5f to "0.5x 慢",
                        0.75f to "0.75x 标",
                        1.0f to "1.0x 全"
                    )
                    gears.forEach { (coeff, title) ->
                        val selected = abs(selectedSpeedGear - coeff) < 0.01f
                        Surface(
                            onClick = { onSelectSpeedGear(coeff) },
                            modifier = Modifier
                                .weight(1f)
                                .height(25.dp),
                            shape = RoundedCornerShape(7.dp),
                            color = if (selected) CockpitColors.PrimaryCyan.copy(alpha = 0.22f) else CockpitColors.SurfaceElevated,
                            border = BorderStroke(1.dp, if (selected) CockpitColors.PrimaryCyan else CockpitColors.Border)
                        ) {
                            Box(contentAlignment = Alignment.Center) {
                                Text(
                                    text = title,
                                    fontSize = 11.sp,
                                    fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                                    color = if (selected) CockpitColors.PrimaryCyan else CockpitColors.TextSecondary
                                )
                            }
                        }
                    }
                }

                // Light mode selector 2..8
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    (2..8).forEach { mode ->
                        val selected = selectedLightMode == mode
                        Surface(
                            onClick = { onSelectLightMode(mode) },
                            modifier = Modifier
                                .weight(1f)
                                .height(24.dp),
                            shape = RoundedCornerShape(7.dp),
                            color = if (selected) CockpitColors.Amber.copy(alpha = 0.22f) else CockpitColors.SurfaceElevated,
                            border = BorderStroke(
                                1.dp,
                                if (selected) CockpitColors.Amber else CockpitColors.Border
                            )
                        ) {
                            Box(contentAlignment = Alignment.Center) {
                                Text(
                                    text = "w$mode",
                                    fontSize = 10.sp,
                                    fontFamily = FontFamily.Monospace,
                                    fontWeight = if (selected) FontWeight.Bold else FontWeight.Normal,
                                    color = if (selected) CockpitColors.Amber else CockpitColors.TextSecondary
                                )
                            }
                        }
                    }
                }

                if (hubMode) {
                    FlowRow(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(4.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        val events = listOf(
                            Triple("selected", "😍选中", "Player Ready!"),
                            Triple("playing", "😎游玩", "Go!"),
                            Triple("scored", "😆得分", "+10 pts!"),
                            Triple("arm_busy", "😯机械臂", "Arm Busy"),
                            Triple("paused", "😴暂停", "Paused"),
                            Triple("victory", "🙂胜利", "Victory!")
                        )
                        events.forEach { (ev, label, msg) ->
                            Surface(
                                onClick = { onGameEventClick(ev, msg) },
                                shape = RoundedCornerShape(6.dp),
                                color = CockpitColors.SurfaceElevated,
                                border = BorderStroke(1.dp, CockpitColors.Border)
                            ) {
                                Text(
                                    text = label,
                                    fontSize = 10.sp,
                                    color = CockpitColors.TextPrimary,
                                    modifier = Modifier.padding(horizontal = 5.dp, vertical = 2.dp)
                                )
                            }
                        }
                        listOf("cheer" to "🐶夸奖", "taunt" to "🐶嘲讽", "sad" to "🐶伤心").forEach { (ev, label) ->
                            Surface(
                                onClick = { onDogReactClick(ev) },
                                shape = RoundedCornerShape(6.dp),
                                color = CockpitColors.SurfaceElevated,
                                border = BorderStroke(1.dp, CockpitColors.PrimaryCyan.copy(alpha = 0.55f))
                            ) {
                                Text(
                                    text = label,
                                    fontSize = 10.sp,
                                    color = CockpitColors.PrimaryCyan,
                                    modifier = Modifier.padding(horizontal = 5.dp, vertical = 2.dp)
                                )
                            }
                        }
                    }
                }
            }

            // Pinned Shake + Dance + Emergency Stop always visible without scrolling
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(5.dp)
            ) {
                if (hubMode) {
                    FilledTonalButton(
                        onClick = onShakeClick,
                        modifier = Modifier
                            .weight(0.95f)
                            .height(36.dp),
                        contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 6.dp),
                        shape = RoundedCornerShape(9.dp),
                        colors = ButtonDefaults.filledTonalButtonColors(
                            containerColor = CockpitColors.SurfaceElevated,
                            contentColor = CockpitColors.Amber
                        )
                    ) {
                        Icon(Icons.Rounded.Vibration, contentDescription = null, modifier = Modifier.size(14.dp))
                        Spacer(Modifier.width(3.dp))
                        Text("摇一摇", fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
                    }
                }

                FilledTonalButton(
                    onClick = onDanceClick,
                    modifier = Modifier
                        .weight(0.85f)
                        .height(36.dp),
                    contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 6.dp),
                    shape = RoundedCornerShape(9.dp),
                    colors = ButtonDefaults.filledTonalButtonColors(
                        containerColor = CockpitColors.SurfaceElevated,
                        contentColor = CockpitColors.PrimaryCyan
                    )
                ) {
                    Icon(Icons.Rounded.MusicNote, contentDescription = null, modifier = Modifier.size(14.dp))
                    Spacer(Modifier.width(3.dp))
                    Text("跳舞", fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
                }

                Button(
                    onClick = onEmergencyStop,
                    modifier = Modifier
                        .weight(1.05f)
                        .height(36.dp),
                    contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 6.dp),
                    shape = RoundedCornerShape(9.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = CockpitColors.Crimson,
                        contentColor = Color.White
                    )
                ) {
                    Icon(Icons.Rounded.Anchor, contentDescription = null, modifier = Modifier.size(14.dp))
                    Spacer(Modifier.width(3.dp))
                    Text("抛锚急停", fontSize = 11.sp, fontWeight = FontWeight.Bold)
                }
            }
        }
    }
}

@Composable
private fun StatusPill(
    label: String,
    accentColor: Color,
    leadingDot: Boolean,
    onClick: (() -> Unit)? = null
) {
    Surface(
        onClick = { onClick?.invoke() },
        enabled = onClick != null,
        shape = RoundedCornerShape(8.dp),
        color = accentColor.copy(alpha = 0.14f),
        border = BorderStroke(1.dp, accentColor.copy(alpha = 0.45f))
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 7.dp, vertical = 3.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            if (leadingDot) {
                Box(
                    modifier = Modifier
                        .size(6.dp)
                        .background(accentColor, CircleShape)
                )
            }
            Text(
                text = label,
                color = accentColor,
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}

@Composable
private fun TelemetryBadge(
    icon: ImageVector,
    text: String,
    accent: Color
) {
    Surface(
        shape = RoundedCornerShape(8.dp),
        color = CockpitColors.SurfaceElevated
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 7.dp, vertical = 3.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = accent,
                modifier = Modifier.size(12.dp)
            )
            Text(
                text = text,
                color = CockpitColors.TextPrimary,
                fontSize = 11.sp,
                fontFamily = FontFamily.Monospace,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}
