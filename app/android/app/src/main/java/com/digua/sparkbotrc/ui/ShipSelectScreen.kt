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
import androidx.compose.material.icons.rounded.Vibration
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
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
    myClientId: String,
    matchState: String,
    matchRemainingS: Float,
    arenaCars: Map<String, TankProtocol.ArenaCarSnapshot>,
    onPreviewSelectCar: (String) -> Unit,
    onBoardShip: (String) -> Unit,
    onReconnectHub: () -> Unit,
    onOpenSettings: () -> Unit
) {
    val context = LocalContext.current
    val currentSelection = previewCarId?.takeIf { it.isNotEmpty() }
    val selectedMeta = DIGUA_PLAYER_FLEET.firstOrNull { it.id == currentSelection }
    val selectedSnapshot = currentSelection?.let { arenaCars[it] }
    val canBoard = currentSelection != null && (
        selectedSnapshot == null || selectedSnapshot.role == "player"
    )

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
                                text = "轻触认领你的 SparkBot 小船（真车会摇晃亮爱心回应），然后登船出航",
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
                        val a5Online = arenaCars["A5"]?.online == true
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = CockpitColors.SandGold.copy(alpha = 0.14f),
                            border = BorderStroke(1.dp, CockpitColors.SandGold.copy(alpha = 0.45f))
                        ) {
                            Text(
                                text = if (a5Online) "A5洋流号 在线扰动" else "A5洋流号 待机",
                                fontSize = 11.sp,
                                fontWeight = FontWeight.SemiBold,
                                color = CockpitColors.SandGold,
                                modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp)
                            )
                        }

                        Surface(
                            onClick = {
                                GameHaptics.helmTick(context)
                                onReconnectHub()
                            },
                            shape = RoundedCornerShape(10.dp),
                            color = (if (hubConnected) CockpitColors.Turquoise else CockpitColors.Amber).copy(alpha = 0.16f),
                            border = BorderStroke(
                                1.dp,
                                if (hubConnected) CockpitColors.Turquoise else CockpitColors.Amber
                            )
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 9.dp, vertical = 4.dp),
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
                                    text = if (hubConnected) "主控在线 · ${matchRemainingS.toInt()}s" else "连接主控...",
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
                                .size(34.dp)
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
                    val isAiControlled = snap != null && snap.role != "player"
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
                        isSelected = isSelected,
                        isAiControlled = isAiControlled,
                        claimedByOther = claimedOther,
                        onClick = {
                            if (isAiControlled) {
                                GameHaptics.penaltyAlert(context)
                            } else {
                                GameHaptics.tapShipCard(context)
                                onPreviewSelectCar(meta.id)
                            }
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
                            selectedMeta == null -> "请先在上方海港点选一艘空闲的「地瓜号」小船"
                            selectedSnapshot?.online == true ->
                                "已锁定 ${selectedMeta.id}·${selectedMeta.title}（电量 ${selectedSnapshot.batteryPct.takeIf { it >= 0 } ?: "--"}% · 真车已摇晃回应！）"
                            else ->
                                "已选择 ${selectedMeta.id}·${selectedMeta.title}（当前尚未开机上线，也可提前登船等待）"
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
                        contentPadding = PaddingValues(horizontal = 20.dp, vertical = 8.dp),
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = selectedMeta?.accent ?: CockpitColors.PrimaryCyan,
                            contentColor = CockpitColors.OceanDeep,
                            disabledContainerColor = CockpitColors.SurfaceElevated,
                            disabledContentColor = CockpitColors.TextSecondary
                        )
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.PlayArrow,
                            contentDescription = null,
                            modifier = Modifier.size(18.dp)
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = if (selectedMeta != null) "登船起航 · ${selectedMeta.id}" else "请选择地瓜号",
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
    isSelected: Boolean,
    isAiControlled: Boolean,
    claimedByOther: Boolean,
    onClick: () -> Unit
) {
    val transition = rememberInfiniteTransition(label = "shipPulse")
    val bobOffset by transition.animateFloat(
        initialValue = -2.5f,
        targetValue = 2.5f,
        animationSpec = infiniteRepeatable(
            animation = tween(1600, easing = FastOutSlowInEasing),
            repeatMode = RepeatMode.Reverse
        ),
        label = "bob"
    )

    val borderColor by animateColorAsState(
        targetValue = when {
            isSelected -> meta.accent
            isAiControlled -> Color(0xFF475569)
            snapshot?.online == true -> meta.accent.copy(alpha = 0.5f)
            else -> CockpitColors.Border
        },
        label = "cardBorder"
    )

    val cardColor = when {
        isSelected -> meta.accent.copy(alpha = 0.22f)
        isAiControlled -> Color(0xAA081A2C)
        else -> CockpitColors.Surface
    }

    Surface(
        onClick = onClick,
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

            // Stylized Ocean Boat Canvas Illustration
            Canvas(
                modifier = Modifier
                    .size(width = 88.dp, height = 64.dp)
                    .padding(top = (bobOffset + 2.5f).dp)
            ) {
                val cw = size.width
                val ch = size.height
                // Water wake rings
                drawArc(
                    color = meta.accent.copy(alpha = if (isSelected) 0.65f else 0.28f),
                    startAngle = 15f,
                    sweepAngle = 150f,
                    useCenter = false,
                    topLeft = Offset(cw * 0.1f, ch * 0.58f),
                    size = androidx.compose.ui.geometry.Size(cw * 0.8f, ch * 0.34f),
                    style = Stroke(width = 3f)
                )
                // Hull
                val hull = Path().apply {
                    moveTo(cw * 0.16f, ch * 0.62f)
                    lineTo(cw * 0.84f, ch * 0.62f)
                    lineTo(cw * 0.72f, ch * 0.80f)
                    lineTo(cw * 0.28f, ch * 0.80f)
                    close()
                }
                drawPath(hull, color = meta.accent)
                // Cabin / SparkBot Screen
                val cabin = Path().apply {
                    moveTo(cw * 0.34f, ch * 0.62f)
                    lineTo(cw * 0.42f, ch * 0.28f)
                    lineTo(cw * 0.64f, ch * 0.28f)
                    lineTo(cw * 0.70f, ch * 0.62f)
                    close()
                }
                drawPath(cabin, color = CockpitColors.SandGold.copy(alpha = 0.92f))
                // Cute eyes on SparkBot screen
                drawCircle(CockpitColors.OceanDeep, radius = 3.2f, center = Offset(cw * 0.48f, ch * 0.45f))
                drawCircle(CockpitColors.OceanDeep, radius = 3.2f, center = Offset(cw * 0.58f, ch * 0.45f))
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
                        isAiControlled -> "AI 队友自动航行中"
                        claimedByOther -> "⚠️ 已被其他船长认领"
                        isSelected -> "✓ 已摇晃认领 · 准备出航"
                        snapshot?.online == true -> {
                            val bat = if (snapshot.batteryPct >= 0) "${snapshot.batteryPct}%" else "--"
                            "电量 $bat · 信号 ${snapshot.rssi}dBm"
                        }
                        else -> meta.nickname
                    },
                    fontSize = 11.sp,
                    fontWeight = if (isSelected) FontWeight.Bold else FontWeight.Normal,
                    color = when {
                        isAiControlled -> Color(0xFF94A3B8)
                        claimedByOther -> CockpitColors.Amber
                        isSelected -> meta.accent
                        else -> CockpitColors.TextSecondary
                    },
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }
        }
    }
}
