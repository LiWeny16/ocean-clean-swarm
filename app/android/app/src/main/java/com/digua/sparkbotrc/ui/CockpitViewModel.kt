package com.digua.sparkbotrc.ui

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.digua.sparkbotrc.data.AppSettings
import com.digua.sparkbotrc.data.ProvisioningClient
import com.digua.sparkbotrc.data.ProvisioningResult
import com.digua.sparkbotrc.data.SettingsRepository
import com.digua.sparkbotrc.data.TankServerRuntime
import com.digua.sparkbotrc.server.LocalIpInfo
import com.digua.sparkbotrc.server.NetworkUtils
import com.digua.sparkbotrc.server.ServerStatus
import com.digua.sparkbotrc.server.TankProtocol
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.atomic.AtomicLong

data class ActionNotice(
    val text: String,
    val isError: Boolean = false
)

class CockpitViewModel(application: Application) : AndroidViewModel(application) {

    private val settingsRepo = SettingsRepository(application)
    private val provisioningClient = ProvisioningClient()
    private val hubClient get() = TankServerRuntime.hubClient
    private val wsServer get() = TankServerRuntime.wsServer
    private val udpResponder get() = TankServerRuntime.udpResponder

    private val wsTxDispatcher get() = TankServerRuntime.wsTxDispatcher
    private val serverControlDispatcher get() = TankServerRuntime.serverControlDispatcher

    val settings: StateFlow<AppSettings> = settingsRepo.settingsFlow
        .stateIn(viewModelScope, SharingStarted.Eagerly, AppSettings())

    val hubConnected: StateFlow<Boolean> = hubClient.hubConnected
    val boundCarOnline: StateFlow<Boolean> = hubClient.boundCarOnline
    val hubTelemetry: StateFlow<TankProtocol.Telemetry?> = hubClient.telemetry
    val hubRttMs: StateFlow<Long?> = hubClient.rttMs
    val arenaScores: StateFlow<TankProtocol.ArenaScores> = hubClient.arenaScores
    val arenaCars: StateFlow<Map<String, TankProtocol.ArenaCarSnapshot>> = hubClient.arenaCars
    val arenaMapFrame = hubClient.arenaMapFrame
    val playerLobby = hubClient.lobby
    val startingMatch = hubClient.starting
    val matchState: StateFlow<String> = hubClient.matchState
    val matchRemainingS: StateFlow<Float> = hubClient.matchRemainingS
    val leaderboard: StateFlow<List<TankProtocol.LeaderboardEntry>> = hubClient.leaderboard
    val myClientId: String get() = hubClient.clientIdTag

    val boardedCarId: StateFlow<String?> = hubClient.confirmedCarId
    val boardingCarId: StateFlow<String?> = hubClient.pendingCarId

    private val _previewCarId = MutableStateFlow<String?>(null)
    val previewCarId: StateFlow<String?> = _previewCarId.asStateFlow()

    val serverStatus: StateFlow<ServerStatus> = wsServer.serverStatus
    val clientConnected: StateFlow<Boolean> = wsServer.clientConnected
    val clientAddress: StateFlow<String?> = wsServer.clientAddress
    val telemetry: StateFlow<TankProtocol.Telemetry?> = wsServer.telemetry
    val rttMs: StateFlow<Long?> = wsServer.rttMs
    val lastConfigAck: StateFlow<TankProtocol.ConfigAck?> = wsServer.lastConfigAck
    val udpDiscoveryRunning: StateFlow<Boolean> = udpResponder.isRunning
    val lastDiscoverFrom: StateFlow<String?> = udpResponder.lastDiscoverFrom

    private val _joystickXY = MutableStateFlow(0f to 0f)
    val joystickXY: StateFlow<Pair<Float, Float>> = _joystickXY.asStateFlow()

    private var throttleY = 0f
    private var steerX = 0f

    private val _spinDirection = MutableStateFlow(0)
    val spinDirection: StateFlow<Int> = _spinDirection.asStateFlow()

    private val _selectedSpeedGear = MutableStateFlow(0.75f)
    val selectedSpeedGear: StateFlow<Float> = _selectedSpeedGear.asStateFlow()

    private val _selectedLightMode = MutableStateFlow(2)
    val selectedLightMode: StateFlow<Int> = _selectedLightMode.asStateFlow()

    private val _localIps = MutableStateFlow<List<LocalIpInfo>>(emptyList())
    val localIps: StateFlow<List<LocalIpInfo>> = _localIps.asStateFlow()

    private val _notice = MutableStateFlow<ActionNotice?>(null)
    val notice: StateFlow<ActionNotice?> = _notice.asStateFlow()

    private val _isProvisioning = MutableStateFlow(false)
    val isProvisioning: StateFlow<Boolean> = _isProvisioning.asStateFlow()

    private val moveLock = Any()
    private val moveSeq = AtomicLong(0L)
    private var lastMoveSentMs = 0L
    private var lastSentVector = 0f to 0f
    private var pendingThrottleJob: Job? = null
    private var joystickKeepaliveJob: Job? = null
    private var spinHoldJob: Job? = null
    private var motionEpoch = 0L

    @Volatile private var appResumed = true

    @Volatile
    private var lastLightSelectAtMs = 0L

    init {
        viewModelScope.launch {
            hubClient.startErrors.collect { _notice.value = ActionNotice(it, isError = true) }
        }
        TankServerRuntime.registerClient()
        hubClient.registerWifiObserver(getApplication())
        refreshLocalIps()

        viewModelScope.launch {
            val initial = settingsRepo.settingsFlow.first()
            if (initial.hubMode) {
                // Start in Island Harbor lobby without auto-binding until player picks their own ship.
                hubClient.start(initial.hubHost, initial.hubPort, "")
            } else {
                TankServerRuntime.startAutoIfEnabled(
                    appContext = getApplication(),
                    listenPort = initial.listenPort,
                    autoStart = initial.serverAutoStart
                )
            }
        }

        viewModelScope.launch {
            hubClient.lastBindAck.collect { ack ->
                if (ack != null) {
                    _notice.value = ActionNotice(
                        text = if (ack.ok) "已绑定主控小车 ${ack.carId}" else "绑定失败：${ack.message}",
                        isError = !ack.ok
                    )
                }
            }
        }

        viewModelScope.launch {
            combine(hubConnected, boundCarOnline, boardedCarId, arenaCars, matchState) { connected, online, id, cars, state ->
                val car = cars[id]
                connected && online && id != null && TankProtocol.permitsManualDrive(state) &&
                    car?.online == true && !car.locked && car.penaltyState !in setOf("PENALTY", "ELIMINATED")
            }.distinctUntilChanged().collect { allowed ->
                if (!allowed && settings.value.hubMode) stopPlayerMotion()
            }
        }

        // Sync selected light mode when telemetry arrives, avoiding flicker for 1500ms after user tap
        viewModelScope.launch {
            wsServer.telemetry.collect { t ->
                if (t != null && t.lightMode in 2..8) {
                    if (System.currentTimeMillis() - lastLightSelectAtMs >= LIGHT_SYNC_SUPPRESS_MS) {
                        _selectedLightMode.value = t.lightMode
                    }
                }
            }
        }

        // Surface config_ack from ESP32-S3 as a clear notice
        viewModelScope.launch {
            wsServer.lastConfigAck.collect { ack ->
                if (ack != null) {
                    _notice.value = ActionNotice(
                        text = if (ack.ok) {
                            "小车已保存配置：${ack.message}"
                        } else {
                            "小车配置失败：${ack.message}"
                        },
                        isError = !ack.ok
                    )
                }
            }
        }

        // Sync saved motor polarity calibration & speed gear whenever ESP32-S3 connects
        viewModelScope.launch(wsTxDispatcher) {
            var wasConnected = false
            wsServer.clientConnected.collect { connected ->
                if (connected && !wasConnected) {
                    val current = settingsRepo.settingsFlow.first()
                    wsServer.sendMotorConfig(
                        leftInvert = current.leftMotorInvert,
                        rightInvert = current.rightMotorInvert,
                        swapLr = current.swapLeftRight
                    )
                    wsServer.sendSpeed(_selectedSpeedGear.value)
                }
                if (!connected && !settings.value.hubMode) stopPlayerMotion()
                wasConnected = connected
            }
        }
    }

    fun selectCarId(carId: String) {
        _previewCarId.value = carId.trim().uppercase().ifEmpty { null }
    }

    fun boardShip(carId: String) {
        val clean = carId.trim().uppercase()
        if (clean.isEmpty() || !settings.value.hubMode) return
        _previewCarId.value = clean
        if (hubClient.selectCar(clean)) {
            viewModelScope.launch { settingsRepo.updateSelectedCarId(clean) }
        } else {
            _notice.value = ActionNotice("主控尚未就绪，请重试", isError = true)
        }
    }

    fun returnToDock() {
        stopPlayerMotion()
        _previewCarId.value = null
        if (settings.value.hubMode) hubClient.unbindCar()
    }

    fun onAppStopped() {
        appResumed = false
        if (settings.value.hubMode && (boardedCarId.value != null || boardingCarId.value != null)) {
            returnToDock()
        } else {
            stopPlayerMotion()
        }
    }

    fun startPlayerMatch() {
        stopPlayerMotion()
        if (!hubClient.startPlayerMatch()) {
            _notice.value = ActionNotice("请等待首位船长和主控就绪", isError = true)
        }
    }

    fun reconnectHub() {
        viewModelScope.launch(wsTxDispatcher) {
            hubClient.reconnectNow()
            _notice.value = ActionNotice("正在重连 RDK 主控 (${settings.value.hubHost})…")
        }
    }

    fun onAppResumed() {
        appResumed = true
        val cfg = settings.value
        if (cfg.hubMode && !hubConnected.value) {
            hubClient.reconnectNow()
        }
    }

    fun onAppPaused() {
        appResumed = false
        stopPlayerMotion()
    }

    private fun canDrive(): Boolean {
        if (!appResumed) return false
        if (!settings.value.hubMode) return clientConnected.value
        val car = arenaCars.value[boardedCarId.value] ?: return false
        return hubConnected.value && boundCarOnline.value && TankProtocol.permitsManualDrive(matchState.value) &&
            car.online && !car.locked && car.penaltyState !in setOf("PENALTY", "ELIMINATED")
    }

    fun updateHubSettings(hubMode: Boolean, hubHost: String, hubPort: Int, selectedCarId: String) {
        viewModelScope.launch {
            settingsRepo.updateHubSettings(hubMode, hubHost, hubPort, selectedCarId)
            if (hubMode) {
                hubClient.start(hubHost, hubPort)
                _notice.value = ActionNotice("已切换为 RDK 主控模式 ($hubHost:$hubPort · $selectedCarId)")
            } else {
                hubClient.stop()
                _notice.value = ActionNotice("已切换为手机本地 Server 直连调试模式")
            }
        }
    }

    fun refreshLocalIps() {
        viewModelScope.launch(Dispatchers.IO) {
            _localIps.value = NetworkUtils.getLocalIpv4Addresses()
        }
    }

    fun restartServer(listenPort: Int, autoStart: Boolean) {
        viewModelScope.launch {
            settingsRepo.updateServerSettings(listenPort, autoStart)
            val resultStatus = withContext(serverControlDispatcher) {
                TankServerRuntime.startOrRestartSync(getApplication(), listenPort)
                withTimeoutOrNull(2500L) {
                    wsServer.serverStatus.first {
                        it is ServerStatus.Listening || it is ServerStatus.Error
                    }
                } ?: wsServer.serverStatus.value
            }
            refreshLocalIps()
            _notice.value = when (resultStatus) {
                is ServerStatus.Listening -> ActionNotice("WebSocket 服务已监听端口 ${resultStatus.port}")
                is ServerStatus.Error -> ActionNotice("WebSocket 服务启动失败：${resultStatus.message}", isError = true)
                else -> ActionNotice("WebSocket 服务正在启动端口 $listenPort…")
            }
        }
    }

    fun retryServer() {
        viewModelScope.launch {
            val current = settingsRepo.settingsFlow.first()
            restartServer(current.listenPort, current.serverAutoStart)
        }
    }

    fun stopServer() {
        viewModelScope.launch(serverControlDispatcher) {
            TankServerRuntime.stopServerSync()
            _notice.value = ActionNotice("WebSocket 服务已停止")
        }
    }

    fun updateJoystick(x: Float, y: Float) {
        if (!canDrive()) { stopPlayerMotion(); return }
        val safeX = if (x.isFinite()) x.coerceIn(-1f, 1f) else 0f
        val safeY = if (y.isFinite()) y.coerceIn(-1f, 1f) else 0f
        synchronized(moveLock) {
            steerX = safeX
            throttleY = safeY
            _joystickXY.value = safeX to safeY
        }
        if (_spinDirection.value != 0) return
        dispatchThrottledMove(safeX, safeY)
    }

    fun updateThrottle(y: Float) {
        if (!canDrive()) { stopPlayerMotion(); return }
        val safeY = if (y.isFinite()) y.coerceIn(-1f, 1f) else 0f
        val combinedX: Float
        synchronized(moveLock) {
            throttleY = safeY
            combinedX = steerX
            _joystickXY.value = combinedX to safeY
        }
        if (_spinDirection.value != 0) return
        dispatchThrottledMove(combinedX, safeY)
    }

    fun updateSteer(x: Float) {
        if (!canDrive()) { stopPlayerMotion(); return }
        val safeX = if (x.isFinite()) x.coerceIn(-1f, 1f) else 0f
        val combinedY: Float
        synchronized(moveLock) {
            steerX = safeX
            combinedY = throttleY
            _joystickXY.value = safeX to combinedY
        }
        if (_spinDirection.value != 0) return
        // A released steering axis must not wait behind the movement rate limiter.
        dispatchThrottledMove(safeX, combinedY, immediate = safeX == 0f)
    }

    /**
     * Hold-to-spin direction: -1 = spin left, +1 = spin right, 0 = released.
     */
    fun setSpinHold(direction: Int) {
        if (!canDrive()) { stopPlayerMotion(); return }
        val normalized = direction.coerceIn(-1, 1)
        synchronized(moveLock) {
            if (_spinDirection.value == normalized) return
            _spinDirection.value = normalized
            spinHoldJob?.cancel()
            spinHoldJob = null
            pendingThrottleJob?.cancel()
            pendingThrottleJob = null
            joystickKeepaliveJob?.cancel()
            joystickKeepaliveJob = null

            if (normalized == 0) {
                val (jx, jy) = _joystickXY.value
                dispatchImmediateMoveLocked(jx, jy)
                if (jx != 0f || jy != 0f) {
                    ensureJoystickKeepaliveLocked()
                }
            } else {
                val spinX = normalized.toFloat()
                dispatchImmediateMoveLocked(spinX, 0f)
                spinHoldJob = viewModelScope.launch {
                    while (_spinDirection.value == normalized) {
                        delay(150L)
                        synchronized(moveLock) {
                            if (_spinDirection.value == normalized) {
                                dispatchImmediateMoveLocked(spinX, 0f)
                            }
                        }
                    }
                }
            }
        }
    }

    private fun dispatchThrottledMove(x: Float, y: Float, immediate: Boolean = false) {
        synchronized(moveLock) {
            if (x == 0f && y == 0f) {
                pendingThrottleJob?.cancel()
                pendingThrottleJob = null
                joystickKeepaliveJob?.cancel()
                joystickKeepaliveJob = null
                if (lastSentVector != (0f to 0f)) {
                    dispatchImmediateMoveLocked(0f, 0f)
                } else {
                    // Bump generation so any in-flight throttled work cannot fire stale non-zero values.
                    moveSeq.incrementAndGet()
                }
                return
            }

            ensureJoystickKeepaliveLocked()

            if (immediate) {
                pendingThrottleJob?.cancel()
                pendingThrottleJob = null
                moveSeq.incrementAndGet()
                dispatchImmediateMoveLocked(x, y, forceVector = true)
                return
            }

            val now = System.currentTimeMillis()
            val elapsed = now - lastMoveSentMs
            if (elapsed >= MOVE_THROTTLE_MS) {
                pendingThrottleJob?.cancel()
                pendingThrottleJob = null
                dispatchImmediateMoveLocked(x, y)
            } else {
                pendingThrottleJob?.cancel()
                val scheduledSeq = moveSeq.incrementAndGet()
                val waitMs = (MOVE_THROTTLE_MS - elapsed).coerceAtLeast(4L)
                pendingThrottleJob = viewModelScope.launch {
                    delay(waitMs)
                    synchronized(moveLock) {
                        if (scheduledSeq == moveSeq.get() && _spinDirection.value == 0) {
                            val (latestX, latestY) = _joystickXY.value
                            dispatchImmediateMoveLocked(latestX, latestY)
                        }
                    }
                }
            }
        }
    }

    private fun ensureJoystickKeepaliveLocked() {
        if (joystickKeepaliveJob?.isActive == true) return
        joystickKeepaliveJob = viewModelScope.launch {
            while (true) {
                delay(JOYSTICK_KEEPALIVE_MS)
                synchronized(moveLock) {
                    val (latestX, latestY) = _joystickXY.value
                    if (_spinDirection.value != 0 || (latestX == 0f && latestY == 0f)) {
                        joystickKeepaliveJob = null
                        return@launch
                    }
                    if (System.currentTimeMillis() - lastMoveSentMs >= JOYSTICK_KEEPALIVE_MIN_GAP_MS) {
                        dispatchImmediateMoveLocked(latestX, latestY)
                    }
                }
            }
        }
    }

    private fun dispatchImmediateMoveLocked(x: Float, y: Float, forceVector: Boolean = false) {
        lastMoveSentMs = System.currentTimeMillis()
        lastSentVector = x to y
        val queuedEpoch = motionEpoch
        viewModelScope.launch(wsTxDispatcher) {
            val (latestX, latestY) = synchronized(moveLock) {
                when {
                    queuedEpoch != motionEpoch || !canDrive() || (x == 0f && y == 0f) -> 0f to 0f
                    forceVector -> x to y
                    _spinDirection.value != 0 -> _spinDirection.value.toFloat() to 0f
                    else -> _joystickXY.value
                }
            }
            if (settings.value.hubMode) {
                hubClient.sendMove(latestX, latestY)
            } else {
                wsServer.sendMove(latestX, latestY)
            }
        }
    }

    /** Normal player release/navigation stop: no admin command and no debug snackbar. */
    fun stopPlayerMotion() {
        synchronized(moveLock) {
            // Even already-queued partial-axis frames must not revive movement after a stop.
            motionEpoch++
            spinHoldJob?.cancel()
            spinHoldJob = null
            pendingThrottleJob?.cancel()
            pendingThrottleJob = null
            joystickKeepaliveJob?.cancel()
            joystickKeepaliveJob = null
            moveSeq.incrementAndGet()
            _spinDirection.value = 0
            throttleY = 0f
            steerX = 0f
            _joystickXY.value = 0f to 0f
            dispatchImmediateMoveLocked(0f, 0f)
        }
    }

    fun emergencyStop() {
        stopPlayerMotion()
        if (settings.value.hubMode) {
            viewModelScope.launch(wsTxDispatcher) {
                val sent = hubClient.sendEstop()
                _notice.value = if (sent) ActionNotice("已发送急停指令")
                else ActionNotice("主控未连接，急停指令未送达", isError = true)
            }
        } else {
            _notice.value = ActionNotice("已发送小车停止指令")
        }
    }

    fun triggerDance() {
        viewModelScope.launch(wsTxDispatcher) {
            val sent = if (settings.value.hubMode) hubClient.sendDance() else wsServer.sendDance()
            if (!sent) {
                _notice.value = ActionNotice("小车未连接，无法触发跳舞", isError = true)
            }
        }
    }

    fun triggerShake() {
        viewModelScope.launch(wsTxDispatcher) {
            val sent = if (settings.value.hubMode) {
                hubClient.sendShake()
            } else {
                false
            }
            if (sent) {
                _notice.value = ActionNotice("已发送摇一摇确认动作")
            } else {
                _notice.value = ActionNotice("未连接 RDK 主控或小车离线", isError = true)
            }
        }
    }

    fun triggerGameEvent(event: String, label: String) {
        viewModelScope.launch(wsTxDispatcher) {
            val sent = if (settings.value.hubMode) {
                hubClient.sendGameEvent(event, message = label)
            } else {
                false
            }
            if (!sent) {
                _notice.value = ActionNotice("未连接 RDK 主控，状态表情未下发", isError = true)
            }
        }
    }

    fun triggerDogReact(event: String, text: String = "") {
        viewModelScope.launch(wsTxDispatcher) {
            val sent = if (settings.value.hubMode) {
                hubClient.sendDogReact(event, text)
            } else {
                false
            }
            if (!sent) {
                _notice.value = ActionNotice("未连接 RDK 主控，机器狗反馈未发送", isError = true)
            }
        }
    }

    fun selectLightMode(mode: Int) {
        val clamped = mode.coerceIn(2, 8)
        lastLightSelectAtMs = System.currentTimeMillis()
        _selectedLightMode.value = clamped
        viewModelScope.launch(wsTxDispatcher) {
            val sent = if (settings.value.hubMode) hubClient.sendLight(clamped) else wsServer.sendLight(clamped)
            if (!sent) {
                _notice.value = ActionNotice("小车未连接，灯效 w$clamped 未发送", isError = true)
            }
        }
    }

    fun selectSpeedGear(coeff: Float) {
        _selectedSpeedGear.value = coeff
        viewModelScope.launch(wsTxDispatcher) {
            val sent = if (settings.value.hubMode) hubClient.sendSpeed(coeff) else wsServer.sendSpeed(coeff)
            if (!sent) {
                _notice.value = ActionNotice("小车未连接，速度系数未发送", isError = true)
            }
        }
    }

    fun updateMotorCalibration(leftInvert: Boolean, rightInvert: Boolean, swapLr: Boolean) {
        viewModelScope.launch {
            settingsRepo.updateMotorCalibration(leftInvert, rightInvert, swapLr)
            val sent = withContext(wsTxDispatcher) {
                wsServer.sendMotorConfig(leftInvert, rightInvert, swapLr)
            }
            _notice.value = if (sent) {
                ActionNotice("已下发底盘电机校准配置")
            } else {
                ActionNotice("已保存电机校准（将在小车连接后自动同步）")
            }
        }
    }

    fun sendWifiAndServerToTank(
        ssid: String,
        password: String,
        serverHost: String,
        serverPort: Int,
        reboot: Boolean = true
    ) {
        viewModelScope.launch {
            settingsRepo.updateTargetAndWifi(
                targetServerHost = serverHost,
                targetServerPort = serverPort,
                savedSsid = ssid,
                savedPassword = password
            )
            wsServer.clearLastConfigAck()
            val sent = withContext(wsTxDispatcher) {
                wsServer.sendSetWifi(
                    ssid = ssid.trim(),
                    password = password,
                    serverHost = serverHost.trim().ifEmpty { "auto" },
                    serverPort = serverPort,
                    reboot = reboot
                )
            }
            _notice.value = if (sent) {
                ActionNotice("已下发配置到小车，等待小车回执…")
            } else {
                ActionNotice("已保存本地配置，但当前小车未在线（可尝试离线配网入口）", isError = true)
            }
        }
    }

    fun provisionViaHotspotAp(
        ssid: String,
        password: String,
        serverHost: String,
        serverPort: Int
    ) {
        viewModelScope.launch {
            _isProvisioning.value = true
            settingsRepo.updateTargetAndWifi(
                targetServerHost = serverHost,
                targetServerPort = serverPort,
                savedSsid = ssid,
                savedPassword = password
            )
            val result = provisioningClient.submitWifiCredentials(ssid.trim(), password)
            _isProvisioning.value = false
            _notice.value = when (result) {
                is ProvisioningResult.Success -> ActionNotice(result.message)
                is ProvisioningResult.Failure -> ActionNotice(result.error, isError = true)
            }
        }
    }

    fun clearNotice() {
        _notice.value = null
    }

    override fun onCleared() {
        super.onCleared()
        TankServerRuntime.onClientClosed()
    }

    companion object {
        private const val MOVE_THROTTLE_MS = 20L
        private const val JOYSTICK_KEEPALIVE_MS = 100L
        private const val JOYSTICK_KEEPALIVE_MIN_GAP_MS = 90L
        private const val LIGHT_SYNC_SUPPRESS_MS = 1500L
    }
}
