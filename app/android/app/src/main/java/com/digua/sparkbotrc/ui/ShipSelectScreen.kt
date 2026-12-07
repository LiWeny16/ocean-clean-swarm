package com.digua.sparkbotrc.ui

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.DirectionsBoat
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.StopCircle
import androidx.compose.material.icons.rounded.Vibration
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.digua.sparkbotrc.server.TankProtocol

data class DiguaShipMeta(
    val id: String,
    val title: String,
    val nickname: String,
    val accent: Color
)

val DIGUA_PLAYER_FLEET = listOf(
    DiguaShipMeta("A1", "海豚地瓜号", "极速蓝湾号", Color(0xFF38BDF8)),
    DiguaShipMeta("A2", "珊瑚地瓜号", "翡翠浅滩号", Color(0xFF2DD4BF)),
    DiguaShipMeta("A3", "海星地瓜号", "阳光岛礁号", Color(0xFFFBBF24)),
    DiguaShipMeta("A4", "鲸鲨地瓜号", "深海探险号", Color(0xFFA78BFA))
)

fun shipTitleFor(carId: String): String {
    val meta = DIGUA_PLAYER_FLEET.firstOrNull { it.id == carId }
    return if (meta != null) "${meta.id} · ${meta.title}" else carId
}

@Composable
fun ShipSelectScreen(
    hubConnected: Boolean,
    previewCarId: String?,
    boardingCarId: String?,
    myClientId: String,
    matchState: String,
    matchRemainingS: Float,
    arenaCars: Map<String, TankProtocol.ArenaCarSnapshot>,
    onPreviewSelectCar: (String) -> Unit,
    onBoardShip: (String) -> Unit,
    onReconnectHub: () -> Unit,
    onOpenSettings: () -> Unit,
    onEmergencyStop: (() -> Unit)? = null,
    continuousDemo: Boolean = false
) {
    val context = LocalContext.current
    val currentSelection = previewCarId?.takeIf { it.isNotEmpty() }
    val selectedMeta = DIGUA_PLAYER_FLEET.firstOrNull { it.id == currentSelection }
    val selectedSnapshot = currentSelection?.let { arenaCars[it] }
    val canBoard = hubConnected && boardingCarId == null && currentSelection != null
    val ships = DIGUA_PLAYER_FLEET.mapNotNull { arenaCars[it.id] }
    val captainCount = ships.count { it.claimedBy.isNotBlank() }
    val aiCount = ships.count { it.aiDriven }
    val phase = when {
        continuousDemo && matchState == "running" -> "自由演示 · 实时计分"
        matchState == "preparing" -> "赛场准备"
        matchState == "running" -> "竞赛中 · ${matchRemainingS.toInt()} 秒"
        matchState == "paused" -> "比赛暂停"
        matchState == "finished" -> "比赛结束"
        else -> "等待开赛"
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
                .padding(horizontal = 14.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            // Top Maritime Harbor Header
            Surface(
                shape = RoundedCornerShape(16.dp),
                color = CockpitColors.Surface,
                border = BorderStroke(1.dp, CockpitColors.Border),
                modifier = Modifier.fillMaxWidth()
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 14.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                        modifier = Modifier.weight(1f)
                    ) {
                        Box(
                            modifier = Modifier
                                .size(38.dp)
                                .background(CockpitColors.PrimaryCyan.copy(alpha = 0.2f), CircleShape),
                            contentAlignment = Alignment.Center
                        ) {
                            Icon(
                                imageVector = Icons.Rounded.DirectionsBoat,
                                contentDescription = null,
                                tint = CockpitColors.PrimaryCyan,
                                modifier = Modifier.size(22.dp)
                            )
                        }
                        Column {
                            Text(
                                text = "蓝色循环 · 地瓜号登船港",
                                fontSize = 16.sp,
                                fontWeight = FontWeight.ExtraBold,
                                color = CockpitColors.TextPrimary
                            )
                            Text(
                                text = if (ships.isEmpty() || !hubConnected) {
                                    "等待主控同步舰队"
                                } else {
                                    "${captainCount} 位船长 · ${aiCount} 艘 AI 代驾"
                                },
                                fontSize = 11.sp,
                                color = CockpitColors.TextSecondary,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }
                    }

                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        if (onEmergencyStop != null) {
                            IconButton(
                                onClick = onEmergencyStop,
                                modifier = Modifier.size(48.dp).background(Color(0xFFB91C32), CircleShape)
                            ) {
                                Icon(Icons.Rounded.StopCircle, "机器狗急停", tint = Color.White)
                            }
                        }

                        Surface(
                            onClick = {
                                GameHaptics.helmTick(context)
                                onReconnectHub()
                            },
                            modifier = Modifier.heightIn(min = 48.dp),
                            shape = RoundedCornerShape(12.dp),
                            color = (if (hubConnected) CockpitColors.Turquoise else CockpitColors.Amber).copy(alpha = 0.16f),
                            border = BorderStroke(
                                1.dp,
                                if (hubConnected) CockpitColors.Turquoise else CockpitColors.Amber
                            )
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 10.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(5.dp)
                            ) {
                                Box(
                                    modifier = Modifier
                                        .size(7.dp)
                                        .background(
                                            if (hubConnected) CockpitColors.Emerald else CockpitColors.Amber,
                                            CircleShape
                                        )
                                )
                                Text(
                                    text = if (hubConnected) "主控在线 · $phase" else "重连主控",
                                    fontSize = 11.sp,
                                    fontWeight = FontWeight.Bold,
                                    color = if (hubConnected) CockpitColors.Turquoise else CockpitColors.Amber
                                )
                                Icon(
                                    imageVector = Icons.Rounded.Refresh,
                                    contentDescription = "重连",
                                    tint = if (hubConnected) CockpitColors.Turquoise else CockpitColors.Amber,
                                    modifier = Modifier.size(13.dp)
                                )
                            }
                        }

                        IconButton(
                            onClick = {
                                GameHaptics.helmTick(context)
                                onOpenSettings()
                            },
                            modifier = Modifier
                                .size(48.dp)
                                .background(CockpitColors.SurfaceElevated, CircleShape)
                        ) {
                            Icon(
                                imageVector = Icons.Rounded.Settings,
                                contentDescription = "设置",
                                tint = CockpitColors.PrimaryCyan,
                                modifier = Modifier.size(18.dp)
                            )
                        }
                    }
                }
            }

            // 4 Ship Cards Row (A1..A4)
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f),
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                DIGUA_PLAYER_FLEET.forEach { meta ->
                    val snap = arenaCars[meta.id]
                    val joinable = hubConnected && snap?.canJoin == true
                    val isSelected = currentSelection == meta.id
                    val claimedOther = snap != null &&
                        snap.claimedBy.isNotBlank() &&
                        snap.claimedBy != myClientId
                    ShipDockCard(
                        modifier = Modifier
                            .weight(1f)
                            .fillMaxHeight(),
                        meta = meta,
                        snapshot = snap,
                        matchState = matchState,
                        isSelected = isSelected,
                        joinable = joinable,
                        isBoarding = boardingCarId == meta.id,
                        canPreview = joinable && boardingCarId == null,
                        claimedByOther = claimedOther,
                        onClick = {
                            GameHaptics.tapShipCard(context)
                            onPreviewSelectCar(meta.id)
                        }
                    )
                }
            }

            // Bottom Launch Bar
            Surface(
                shape = RoundedCornerShape(16.dp),
                color = CockpitColors.Surface,
                border = BorderStroke(1.dp, CockpitColors.Border),
                modifier = Modifier.fillMaxWidth()
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 14.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        modifier = Modifier.weight(1f)
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.Vibration,
                            contentDescription = null,
                            tint = selectedMeta?.accent ?: CockpitColors.TextSecondary,
                            modifier = Modifier.size(18.dp)
                        )
                        val hintText = when {
                            boardingCarId != null -> "等待主控确认 $boardingCarId 的接管请求"
                            !hubConnected -> "连接主控后查看实时空位"
                            selectedMeta == null -> "点选一艘可接管的地瓜号"
                            selectedSnapshot?.canJoin != true -> "${selectedMeta.id} 当前不可接管"
                            selectedSnapshot.online -> "${selectedMeta.id} · 电量 ${selectedSnapshot.batteryPct.takeIf { it >= 0 } ?: "—"}%"
                            else -> "${selectedMeta.id} 尚未上线，可以预留席位"
                        }
                        Text(
                            text = hintText,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = CockpitColors.TextPrimary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis
                        )
                    }

                    Spacer(Modifier.width(12.dp))

                    Button(
                        onClick = {
                            val ship = currentSelection ?: return@Button
                            GameHaptics.boardShip(context)
                            onBoardShip(ship)
                        },
                        enabled = canBoard,
                        modifier = Modifier.heightIn(min = 48.dp),
                        contentPadding = PaddingValues(horizontal = 20.dp, vertical = 8.dp),
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = selectedMeta?.accent ?: CockpitColors.PrimaryCyan,
                            contentColor = CockpitColors.OceanDeep,
                            disabledContainerColor = CockpitColors.SurfaceElevated,
                            disabledContentColor = CockpitColors.TextSecondary
                        )
                    ) {
                        if (boardingCarId != null) {
                            CircularProgressIndicator(
                                modifier = Modifier.size(16.dp),
                                strokeWidth = 2.dp,
                                color = CockpitColors.PrimaryCyan
                            )
                        } else {
                            Icon(Icons.Rounded.PlayArrow, contentDescription = null, modifier = Modifier.size(18.dp))
                        }
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = when {
                                boardingCarId != null -> "正在登船"
                                selectedMeta != null -> "登船 · ${selectedMeta.id}"
                                else -> "选择船只"
                            },
                            fontSize = 13.sp,
                            fontWeight = FontWeight.ExtraBold
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun ShipDockCard(
    modifier: Modifier,
    meta: DiguaShipMeta,
    snapshot: TankProtocol.ArenaCarSnapshot?,
    matchState: String,
    isSelected: Boolean,
    joinable: Boolean,
    isBoarding: Boolean,
    canPreview: Boolean,
    claimedByOther: Boolean,
    onClick: () -> Unit
) {
    val faceExpression = rememberDiguaExpression(
        carId = meta.id,
        snapshot = snapshot,
        matchState = matchState,
        online = snapshot?.online == true,
        selected = isSelected
    )
    val bobOffset = if (isSelected && joinable) {
        val pulse = rememberInfiniteTransition(label = "selectedShip")
        val offset by pulse.animateFloat(
            initialValue = -2f,
            targetValue = 2f,
            animationSpec = infiniteRepeatable(tween(1600, easing = FastOutSlowInEasing), RepeatMode.Reverse),
            label = "bob"
        )
        offset
    } else 0f

    val borderColor by animateColorAsState(
        targetValue = when {
            isSelected -> meta.accent
            joinable -> meta.accent.copy(alpha = 0.45f)
            claimedByOther -> CockpitColors.Amber.copy(alpha = 0.45f)
            snapshot?.online == true -> meta.accent.copy(alpha = 0.5f)
            else -> CockpitColors.Border
        },
        label = "cardBorder"
    )

    val cardColor = when {
        isSelected -> meta.accent.copy(alpha = 0.22f)
        joinable -> meta.accent.copy(alpha = 0.09f)
        else -> CockpitColors.Surface
    }

    Surface(
        onClick = onClick,
        enabled = canPreview,
        modifier = modifier,
        shape = RoundedCornerShape(16.dp),
        color = cardColor,
        border = BorderStroke(if (isSelected) 2.2.dp else 1.2.dp, borderColor)
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 10.dp, vertical = 10.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.SpaceBetween
        ) {
            // Top ID + Online dot
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = meta.accent.copy(alpha = 0.2f),
                    border = BorderStroke(1.dp, meta.accent.copy(alpha = 0.55f))
                ) {
                    Text(
                        text = meta.id,
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.ExtraBold,
                        fontSize = 12.sp,
                        color = meta.accent,
                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp)
                    )
                }

                val isOnline = snapshot?.online == true
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    Box(
                        modifier = Modifier
                            .size(7.dp)
                            .background(
                                if (isOnline) CockpitColors.Emerald else Color(0xFF64748B),
                                CircleShape
                            )
                    )
                    Text(
                        text = if (isOnline) "在线" else "离线",
                        fontSize = 11.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = if (isOnline) CockpitColors.Emerald else CockpitColors.TextSecondary
                    )
                }
            }

            Box(
                modifier = Modifier
                    .size(width = 88.dp, height = 64.dp)
                    .graphicsLayer { translationY = bobOffset.dp.toPx() },
                contentAlignment = Alignment.TopCenter
            ) {
                Canvas(Modifier.matchParentSize()) {
                    val cw = size.width
                    val ch = size.height
                    drawArc(
                        color = meta.accent.copy(alpha = if (isSelected) 0.65f else 0.28f),
                        startAngle = 15f,
                        sweepAngle = 150f,
                        useCenter = false,
                        topLeft = Offset(cw * 0.1f, ch * 0.64f),
                        size = androidx.compose.ui.geometry.Size(cw * 0.8f, ch * 0.34f),
                        style = Stroke(width = 3f)
                    )
                    val hull = Path().apply {
                        moveTo(cw * 0.16f, ch * 0.67f)
                        lineTo(cw * 0.84f, ch * 0.67f)
                        lineTo(cw * 0.72f, ch * 0.86f)
                        lineTo(cw * 0.28f, ch * 0.86f)
                        close()
                    }
                    drawPath(hull, color = meta.accent)
                }
                DiguaFace(faceExpression, Modifier.size(46.dp))
            }

            // Ship Name + Telemetry / Role Badge
            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(3.dp)
            ) {
                Text(
                    text = meta.title,
                    fontSize = 14.sp,
                    fontWeight = FontWeight.ExtraBold,
                    color = CockpitColors.TextPrimary
                )
                Text(
                    text = when {
                        isBoarding -> "正在登船"
                        claimedByOther -> "已有船长"
                        joinable && snapshot?.online != true -> "待上线 · 可预留"
                        joinable && snapshot?.aiDriven == true -> "AI 代驾 · 可接管"
                        joinable -> "席位开放 · 可登船"
                        snapshot?.aiDriven == true -> "AI 队友"
                        else -> "等待主控同步"
                    },
                    fontSize = 11.sp,
                    fontWeight = if (isSelected) FontWeight.Bold else FontWeight.Normal,
                    color = when {
                        claimedByOther -> CockpitColors.Amber
                        joinable || isBoarding -> meta.accent
                        else -> CockpitColors.TextSecondary
                    },
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }
        }
    }
}
