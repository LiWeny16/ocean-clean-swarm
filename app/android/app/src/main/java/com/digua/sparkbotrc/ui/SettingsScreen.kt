package com.digua.sparkbotrc.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Router
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.digua.sparkbotrc.data.AppSettings
import com.digua.sparkbotrc.server.LocalIpInfo
import com.digua.sparkbotrc.server.ServerStatus
import com.digua.sparkbotrc.server.TankProtocol

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    settings: AppSettings,
    serverStatus: ServerStatus,
    clientConnected: Boolean,
    udpDiscoveryRunning: Boolean,
    lastDiscoverFrom: String?,
    localIps: List<LocalIpInfo>,
    lastConfigAck: TankProtocol.ConfigAck?,
    isProvisioning: Boolean,
    onBack: () -> Unit,
    onRefreshIps: () -> Unit,
    onSaveHubSettings: (hubMode: Boolean, hubHost: String, hubPort: Int, selectedCarId: String) -> Unit,
    onRestartServer: (listenPort: Int, autoStart: Boolean) -> Unit,
    onStopServer: () -> Unit,
    onSendWifiToTank: (ssid: String, password: String, serverHost: String, serverPort: Int, reboot: Boolean) -> Unit,
    onProvisionViaAp: (ssid: String, password: String, serverHost: String, serverPort: Int) -> Unit,
    onUpdateMotorCalibration: (leftInvert: Boolean, rightInvert: Boolean, swapLr: Boolean) -> Unit
) {
    var hubModeInput by remember(settings.hubMode) {
        mutableStateOf(settings.hubMode)
    }
    var hubHostInput by remember(settings.hubHost) {
        mutableStateOf(settings.hubHost)
    }
    var hubPortInput by remember(settings.hubPort) {
        mutableStateOf(settings.hubPort.toString())
    }
    var selectedCarInput by remember(settings.selectedCarId) {
        mutableStateOf(settings.selectedCarId)
    }
    var listenPortInput by remember(settings.listenPort) {
        mutableStateOf(settings.listenPort.toString())
    }
    var autoStartInput by remember(settings.serverAutoStart) {
        mutableStateOf(settings.serverAutoStart)
    }
    var targetHostInput by remember(settings.targetServerHost) {
        mutableStateOf(settings.targetServerHost)
    }
    var targetPortInput by remember(settings.targetServerPort) {
        mutableStateOf(settings.targetServerPort.toString())
    }
    var ssidInput by remember(settings.savedSsid) {
        mutableStateOf(settings.savedSsid)
    }
    var passwordInput by remember(settings.savedPassword) {
        mutableStateOf(settings.savedPassword)
    }
    var passwordVisible by remember { mutableStateOf(false) }
    var rebootAfterSave by remember { mutableStateOf(true) }

    Scaffold(
        modifier = Modifier
            .fillMaxSize()
            .safeDrawingPadding(),
        containerColor = CockpitColors.Background,
        topBar = {
            TopAppBar(
                title = { Text("服务与小车配网设置", fontWeight = FontWeight.SemiBold) },
                navigationIcon = {
                    IconButton(onClick = onBack) {
                        Icon(
                            imageVector = Icons.AutoMirrored.Rounded.ArrowBack,
                            contentDescription = "返回遥控界面"
                        )
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = CockpitColors.Surface,
                    titleContentColor = CockpitColors.TextPrimary,
                    navigationIconContentColor = CockpitColors.PrimaryCyan
                )
            )
        }
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .padding(horizontal = 16.dp, vertical = 12.dp)
                .verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            // Card -1: RDK S100 Master Hub settings
            SectionCard(title = "RDK S100 主控 Hub 连接 (比赛默认)", icon = Icons.Rounded.Router) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text("通过 RDK 主控 Hub 控制小车", color = CockpitColors.TextPrimary, fontSize = 14.sp)
                    Switch(
                        checked = hubModeInput,
                        onCheckedChange = { hubModeInput = it }
                    )
                }
                FilledTonalButton(
                    onClick = {
                        hubModeInput = true
                        hubHostInput = TankProtocol.DEFAULT_RDK_HUB_HOST
                        hubPortInput = TankProtocol.DEFAULT_WS_PORT.toString()
                        onSaveHubSettings(
                            true,
                            TankProtocol.DEFAULT_RDK_HUB_HOST,
                            TankProtocol.DEFAULT_WS_PORT,
                            selectedCarInput
                        )
                    },
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text("连接现场 S100 · ${TankProtocol.DEFAULT_RDK_HUB_HOST}")
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    OutlinedTextField(
                        value = hubHostInput,
                        onValueChange = { hubHostInput = it },
                        label = { Text("主控地址") },
                        singleLine = true,
                        modifier = Modifier.weight(1.4f)
                    )
                    OutlinedTextField(
                        value = hubPortInput,
                        onValueChange = { hubPortInput = it.filter(Char::isDigit).take(5) },
                        label = { Text("端口") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                        modifier = Modifier.weight(0.7f)
                    )
                    OutlinedTextField(
                        value = selectedCarInput,
                        onValueChange = { selectedCarInput = it.uppercase().take(3) },
                        label = { Text("车号(A1-A4)") },
                        singleLine = true,
                        modifier = Modifier.weight(0.9f)
                    )
                }
                Button(
                    onClick = {
                        val p = hubPortInput.toIntOrNull()?.coerceIn(1, 65535) ?: TankProtocol.DEFAULT_WS_PORT
                        onSaveHubSettings(hubModeInput, hubHostInput, p, selectedCarInput)
                    },
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text("保存并连接主控 Hub")
                }
            }

            // Card 0: Chassis motor polarity & differential calibration
            SectionCard(title = "底盘电机方向校准（差速极性）", icon = Icons.Rounded.Tune) {
                Text(
                    text = "若推油门出现原地旋转或左右相反，可在此直接反转或互换履带通道（实时下发并保存至小车）。",
                    color = CockpitColors.TextSecondary,
                    fontSize = 12.sp
                )
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text("左履带电机反转", color = CockpitColors.TextPrimary, fontSize = 14.sp)
                    Switch(
                        checked = settings.leftMotorInvert,
                        onCheckedChange = { checked ->
                            onUpdateMotorCalibration(checked, settings.rightMotorInvert, settings.swapLeftRight)
                        }
                    )
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text("右履带电机反转（SparkBot默认开启）", color = CockpitColors.TextPrimary, fontSize = 14.sp)
                    Switch(
                        checked = settings.rightMotorInvert,
                        onCheckedChange = { checked ->
                            onUpdateMotorCalibration(settings.leftMotorInvert, checked, settings.swapLeftRight)
                        }
                    )
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text("左右履带通道互换", color = CockpitColors.TextPrimary, fontSize = 14.sp)
                    Switch(
                        checked = settings.swapLeftRight,
                        onCheckedChange = { checked ->
                            onUpdateMotorCalibration(settings.leftMotorInvert, settings.rightMotorInvert, checked)
                        }
                    )
                }
            }

            // Card 1: Phone local IPs & UDP Discovery
            SectionCard(title = "手机本机网络与发现服务", icon = Icons.Rounded.Router) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = if (udpDiscoveryRunning) {
                            "UDP 自动发现应答运行中 (:${TankProtocol.DEFAULT_UDP_DISCOVER_PORT})"
                        } else {
                            "UDP 自动发现应答未运行"
                        },
                        color = if (udpDiscoveryRunning) CockpitColors.Emerald else CockpitColors.TextSecondary,
                        fontSize = 13.sp
                    )
                    IconButton(onClick = onRefreshIps) {
                        Icon(Icons.Rounded.Refresh, contentDescription = "刷新本机 IP", tint = CockpitColors.PrimaryCyan)
                    }
                }

                if (lastDiscoverFrom != null) {
                    Text(
                        text = "最近发现请求来自：$lastDiscoverFrom",
                        color = CockpitColors.TextSecondary,
                        fontSize = 12.sp
                    )
                }

                if (localIps.isEmpty()) {
                    Text(
                        text = "未检测到可用 IPv4 地址（请开启手机热点或连接 Wi-Fi）",
                        color = CockpitColors.Amber,
                        fontSize = 13.sp
                    )
                } else {
                    localIps.forEach { info ->
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text(
                                text = "[${info.kind.label}] ${info.interfaceName}: ${info.ipAddress}",
                                fontFamily = FontFamily.Monospace,
                                fontSize = 13.sp,
                                color = CockpitColors.TextPrimary
                            )
                            TextButton(onClick = { targetHostInput = info.ipAddress }) {
                                Text("填入目标IP")
                            }
                        }
                    }
                }
            }

            // Card 2: Built-in WebSocket Server settings
            SectionCard(title = "手机内置 WebSocket Server", icon = Icons.Rounded.Router) {
                val statusLabel = when (serverStatus) {
                    is ServerStatus.Listening -> "监听中 ws://0.0.0.0:${serverStatus.port}/ws"
                    is ServerStatus.Starting -> "正在启动 :${serverStatus.port}…"
                    is ServerStatus.Error -> "启动错误：${serverStatus.message}"
                    ServerStatus.Stopped -> "已停止"
                }
                Text(
                    text = "当前状态：$statusLabel",
                    color = if (serverStatus is ServerStatus.Listening) {
                        CockpitColors.Emerald
                    } else {
                        CockpitColors.Amber
                    },
                    fontSize = 13.sp
                )

                OutlinedTextField(
                    value = listenPortInput,
                    onValueChange = { listenPortInput = it.filter(Char::isDigit).take(5) },
                    label = { Text("Server 监听端口（默认 8765）") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    modifier = Modifier.fillMaxWidth()
                )

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text("启动 APP 时自动开启服务", color = CockpitColors.TextPrimary, fontSize = 14.sp)
                    Switch(
                        checked = autoStartInput,
                        onCheckedChange = { autoStartInput = it }
                    )
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Button(
                        onClick = {
                            val port = listenPortInput.toIntOrNull()?.coerceIn(1024, 65535)
                                ?: TankProtocol.DEFAULT_WS_PORT
                            listenPortInput = port.toString()
                            onRestartServer(port, autoStartInput)
                        },
                        modifier = Modifier.weight(1f)
                    ) {
                        Text("保存并重启服务")
                    }
                    OutlinedButton(
                        onClick = onStopServer,
                        modifier = Modifier.weight(0.6f)
                    ) {
                        Text("停止服务")
                    }
                }
            }

            // Card 3: Target Server & Tank Wi-Fi Provisioning
            SectionCard(title = "小车 Wi-Fi 与目标 Server 下发", icon = Icons.Rounded.Wifi) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    OutlinedTextField(
                        value = targetHostInput,
                        onValueChange = { targetHostInput = it },
                        label = { Text("小车目标 Server Host") },
                        placeholder = { Text("auto 或 IP") },
                        singleLine = true,
                        modifier = Modifier.weight(1f)
                    )
                    TextButton(onClick = { targetHostInput = "auto" }) {
                        Text("设为 auto")
                    }
                }

                OutlinedTextField(
                    value = targetPortInput,
                    onValueChange = { targetPortInput = it.filter(Char::isDigit).take(5) },
                    label = { Text("小车目标 Server 端口") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    modifier = Modifier.fillMaxWidth()
                )

                OutlinedTextField(
                    value = ssidInput,
                    onValueChange = { ssidInput = it },
                    label = { Text("2.4GHz Wi-Fi 名称 (SSID)") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )

                OutlinedTextField(
                    value = passwordInput,
                    onValueChange = { passwordInput = it },
                    label = { Text("Wi-Fi 密码") },
                    singleLine = true,
                    visualTransformation = if (passwordVisible) {
                        VisualTransformation.None
                    } else {
                        PasswordVisualTransformation()
                    },
                    trailingIcon = {
                        IconButton(onClick = { passwordVisible = !passwordVisible }) {
                            Icon(
                                imageVector = if (passwordVisible) {
                                    Icons.Rounded.VisibilityOff
                                } else {
                                    Icons.Rounded.Visibility
                                },
                                contentDescription = "显示/隐藏密码"
                            )
                        }
                    },
                    modifier = Modifier.fillMaxWidth()
                )

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text("在线下发后重启小车使配置生效", color = CockpitColors.TextPrimary, fontSize = 13.sp)
                    Switch(
                        checked = rebootAfterSave,
                        onCheckedChange = { rebootAfterSave = it }
                    )
                }

                val targetPort = targetPortInput.toIntOrNull()?.coerceIn(1, 65535)
                    ?: TankProtocol.DEFAULT_WS_PORT

                Button(
                    onClick = {
                        onSendWifiToTank(
                            ssidInput,
                            passwordInput,
                            targetHostInput,
                            targetPort,
                            rebootAfterSave
                        )
                    },
                    enabled = ssidInput.isNotBlank(),
                    modifier = Modifier.fillMaxWidth(),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = CockpitColors.PrimaryCyan,
                        contentColor = CockpitColors.Background
                    )
                ) {
                    Icon(Icons.AutoMirrored.Rounded.Send, contentDescription = null)
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = if (clientConnected) "下发到小车（在线 WS）" else "保存并下发到小车",
                        fontWeight = FontWeight.Bold
                    )
                }

                FilledTonalButton(
                    onClick = {
                        onProvisionViaAp(
                            ssidInput,
                            passwordInput,
                            targetHostInput,
                            targetPort
                        )
                    },
                    enabled = !isProvisioning && ssidInput.isNotBlank(),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    if (isProvisioning) {
                        CircularProgressIndicator(
                            modifier = Modifier.height(18.dp).width(18.dp),
                            strokeWidth = 2.dp
                        )
                        Spacer(Modifier.width(8.dp))
                    }
                    Text("从配网热点 192.168.4.1 下发（Xiaozhi-xxxx AP）")
                }

                if (lastConfigAck != null) {
                    Text(
                        text = "最近小车回执：${if (lastConfigAck.ok) "成功" else "失败"} - ${lastConfigAck.message}",
                        color = if (lastConfigAck.ok) CockpitColors.Emerald else CockpitColors.Crimson,
                        fontSize = 12.sp
                    )
                }
            }
        }
    }
}

@Composable
private fun SectionCard(
    title: String,
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    content: @Composable () -> Unit
) {
    Surface(
        shape = RoundedCornerShape(14.dp),
        color = CockpitColors.Surface,
        border = BorderStroke(1.dp, CockpitColors.Border),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Icon(icon, contentDescription = null, tint = CockpitColors.PrimaryCyan)
                Text(
                    text = title,
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                    color = CockpitColors.TextPrimary
                )
            }
            content()
        }
    }
}
