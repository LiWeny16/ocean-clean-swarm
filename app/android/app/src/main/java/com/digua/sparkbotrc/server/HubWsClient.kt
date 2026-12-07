package com.digua.sparkbotrc.server

import android.content.Context
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.SystemClock
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.java_websocket.client.WebSocketClient
import org.java_websocket.handshake.ServerHandshake
import java.net.URI
import java.util.UUID
import java.util.concurrent.TimeUnit
import kotlin.math.roundToInt

/**
 * Resilient WebSocket client connecting an Android device to the RDK S100 Hub (/ws/app)
 * with fast reconnect, Wi-Fi network change detection, and stale-link watchdog.
 */
class HubWsClient {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val lock = Any()

    @Volatile
    private var client: WebSocketClient? = null
    private var connectLoopJob: Job? = null
    private var desiredHost: String = TankProtocol.DEFAULT_RDK_HUB_HOST
    private var desiredPort: Int = TankProtocol.DEFAULT_WS_PORT
    private var desiredCarId: String = ""
    val clientIdTag: String = "app-${UUID.randomUUID()}"
    private var bindTimeoutJob: Job? = null

    @Volatile
    private var lastInboundAtMs: Long = 0L

    @Volatile
    private var isConnecting: Boolean = false

    private var networkCallbackRegistered = false

    private val _hubConnected = MutableStateFlow(false)
    val hubConnected: StateFlow<Boolean> = _hubConnected.asStateFlow()

    private val _confirmedCarId = MutableStateFlow<String?>(null)
    val confirmedCarId: StateFlow<String?> = _confirmedCarId.asStateFlow()

    private val _pendingCarId = MutableStateFlow<String?>(null)
    val pendingCarId: StateFlow<String?> = _pendingCarId.asStateFlow()

    private val _boundCarOnline = MutableStateFlow(false)
    val boundCarOnline: StateFlow<Boolean> = _boundCarOnline.asStateFlow()

    private val _telemetry = MutableStateFlow<TankProtocol.Telemetry?>(null)
    val telemetry: StateFlow<TankProtocol.Telemetry?> = _telemetry.asStateFlow()

    private val _arenaScores = MutableStateFlow(TankProtocol.ArenaScores())
    val arenaScores: StateFlow<TankProtocol.ArenaScores> = _arenaScores.asStateFlow()

    private val _arenaCars = MutableStateFlow<Map<String, TankProtocol.ArenaCarSnapshot>>(emptyMap())
    val arenaCars: StateFlow<Map<String, TankProtocol.ArenaCarSnapshot>> = _arenaCars.asStateFlow()

    private val _arenaMapFrame = MutableStateFlow<ArenaMapFrame?>(null)
    val arenaMapFrame: StateFlow<ArenaMapFrame?> = _arenaMapFrame.asStateFlow()

    private val _matchState = MutableStateFlow("idle")
    val matchState: StateFlow<String> = _matchState.asStateFlow()
    private val _continuousDemo = MutableStateFlow(false)
    val continuousDemo: StateFlow<Boolean> = _continuousDemo.asStateFlow()
    private val _lobby = MutableStateFlow<TankProtocol.PlayerLobby?>(null)
    val lobby = _lobby.asStateFlow()
    private val _starting = MutableStateFlow(false)
    val starting = _starting.asStateFlow()
    private var startTimeout: Job? = null
    private val _startErrors = kotlinx.coroutines.flow.MutableSharedFlow<String>(extraBufferCapacity = 1)
    val startErrors = _startErrors

    private val _matchRemainingS = MutableStateFlow(100f)
    val matchRemainingS: StateFlow<Float> = _matchRemainingS.asStateFlow()

    private val _leaderboard = MutableStateFlow<List<TankProtocol.LeaderboardEntry>>(emptyList())
    val leaderboard: StateFlow<List<TankProtocol.LeaderboardEntry>> = _leaderboard.asStateFlow()

    private val _rttMs = MutableStateFlow<Long?>(null)
    val rttMs: StateFlow<Long?> = _rttMs.asStateFlow()

    private val _lastBindAck = MutableStateFlow<TankProtocol.BindAck?>(null)
    val lastBindAck: StateFlow<TankProtocol.BindAck?> = _lastBindAck.asStateFlow()

    fun registerWifiObserver(context: Context) {
        synchronized(lock) {
            if (networkCallbackRegistered) return
            val cm = context.applicationContext.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
                ?: return
            val req = NetworkRequest.Builder()
                .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
                .build()
            runCatching {
                cm.registerNetworkCallback(req, object : ConnectivityManager.NetworkCallback() {
                    override fun onAvailable(network: Network) {
                        if (!_hubConnected.value) {
                            reconnectNow()
                        }
                    }

                    override fun onLinkPropertiesChanged(network: Network, linkProperties: LinkProperties) {
                        if (!_hubConnected.value) {
                            reconnectNow()
                        }
                    }

                    override fun onLost(network: Network) {
                        synchronized(lock) { disconnectLocked() }
                    }
                })
                networkCallbackRegistered = true
            }
        }
    }

    fun start(host: String, port: Int, carId: String = "") {
        val cleanHost = host.trim().ifEmpty { TankProtocol.DEFAULT_RDK_HUB_HOST }
        val cleanPort = port.coerceIn(1, 65535)
        val cleanCar = carId.trim().uppercase()

        synchronized(lock) {
            val endpointChanged = (cleanHost != desiredHost || cleanPort != desiredPort)
            val previousCar = desiredCarId
            desiredHost = cleanHost
            desiredPort = cleanPort
            desiredCarId = cleanCar

            if (endpointChanged) {
                disconnectLocked()
            } else if (_hubConnected.value && previousCar != cleanCar) {
                if (cleanCar.isEmpty()) {
                    sendRaw(TankProtocol.encodeUnbindCar())
                    clearBindingLocked()
                } else {
                    requestBindLocked(cleanCar)
                }
            }

            if (connectLoopJob?.isActive == true) return
            connectLoopJob = scope.launch {
                while (isActive) {
                    val connected = _hubConnected.value
                    val now = System.currentTimeMillis()
                    if (!connected) {
                        connectOnce()
                        delay(1500L)
                    } else if (lastInboundAtMs > 0L && (now - lastInboundAtMs) > STALE_LINK_MS) {
                        synchronized(lock) { disconnectLocked() }
                        connectOnce()
                        delay(1500L)
                    } else {
                        sendPing()
                        delay(2000L)
                    }
                }
            }
        }
    }

    fun selectCar(carId: String): Boolean = synchronized(lock) {
        val cleanCar = carId.trim().uppercase()
        if (cleanCar.isEmpty() || !_hubConnected.value || _pendingCarId.value != null) {
            return@synchronized false
        }
        desiredCarId = cleanCar
        requestBindLocked(cleanCar)
    }

    fun unbindCar() {
        synchronized(lock) {
            desiredCarId = ""
            sendRaw(TankProtocol.encodeUnbindCar())
            clearBindingLocked()
        }
    }

    private fun requestBindLocked(carId: String): Boolean {
        _lastBindAck.value = null
        _pendingCarId.value = carId
        if (!sendRaw(TankProtocol.encodeBindCar(carId, clientIdTag))) {
            _pendingCarId.value = null
            desiredCarId = _confirmedCarId.value.orEmpty()
            return false
        }
        bindTimeoutJob?.cancel()
        bindTimeoutJob = scope.launch {
            delay(BIND_ACK_TIMEOUT_MS)
            synchronized(lock) {
                if (_pendingCarId.value == carId) {
                    desiredCarId = ""
                    sendRaw(TankProtocol.encodeUnbindCar())
                    clearBindingLocked()
                    _lastBindAck.value = TankProtocol.BindAck(ok = false, carId = carId, message = "主控确认超时")
                }
            }
        }
        return true
    }

    fun stop() {
        synchronized(lock) {
            connectLoopJob?.cancel()
            connectLoopJob = null
            desiredCarId = ""
            disconnectLocked()
        }
    }

    private fun connectOnce() {
        if (isConnecting) return
        val uri = runCatching { URI("ws://$desiredHost:$desiredPort/ws/app") }.getOrNull() ?: return
        isConnecting = true
        try {
            val ws = object : WebSocketClient(uri) {
                override fun onOpen(handshakedata: ServerHandshake?) {
                    synchronized(lock) {
                        if (client !== this) return
                        lastInboundAtMs = System.currentTimeMillis()
                        _hubConnected.value = true
                        if (desiredCarId.isNotEmpty()) requestBindLocked(desiredCarId)
                    }
                }

                override fun onMessage(message: String?) {
                    if (message == null || client !== this) return
                    lastInboundAtMs = System.currentTimeMillis()
                    when (val msg = TankProtocol.decodeInbound(message)) {
                        is TankProtocol.BindAck -> synchronized(lock) {
                            if (client !== this || _pendingCarId.value != msg.carId) return
                            bindTimeoutJob?.cancel()
                            _pendingCarId.value = null
                            if (msg.ok) _confirmedCarId.value = msg.carId
                            else desiredCarId = _confirmedCarId.value.orEmpty()
                            _lastBindAck.value = msg
                        }
                        is TankProtocol.Pong -> {
                            val rtt = (System.currentTimeMillis() - msg.ts).coerceAtLeast(0L)
                            _rttMs.value = rtt
                        }
                        is TankProtocol.ArenaState -> synchronized(lock) {
                            if (client !== this) return
                            _matchState.value = msg.matchState
                            _continuousDemo.value = msg.continuousDemo
                            _lobby.value = msg.lobby
                            if (msg.matchState == "running") clearStartLocked()
                            _matchRemainingS.value = msg.remainingS
                            _arenaScores.value = msg.scores
                            _leaderboard.value = msg.leaderboard
                            _arenaCars.value = msg.cars
                            _arenaMapFrame.value = ArenaMapFrame(msg.cars, SystemClock.elapsedRealtime())
                            val confirmed = _confirmedCarId.value
                            if (_pendingCarId.value == null && confirmed != null && msg.boundCar != confirmed) {
                                desiredCarId = ""
                                clearBindingLocked()
                            }
                            val car = _confirmedCarId.value?.let { msg.cars[it] }
                            _boundCarOnline.value = car?.online == true
                            _telemetry.value = car?.let {
                                TankProtocol.Telemetry(
                                    version = car.version.ifBlank { "2.0.0" },
                                    board = _confirmedCarId.value.orEmpty(),
                                    mac = car.mac,
                                    ssid = "OpenNet-2.4G",
                                    rssi = car.rssi,
                                    ip = car.ip,
                                    freeSram = car.freeSram,
                                    batteryPct = car.batteryPct,
                                    charging = car.charging,
                                    chassisOnline = car.online
                                )
                            }
                        }
                        is TankProtocol.MatchAck -> synchronized(lock) {
                            if (client === this && msg.cmd == "player_start") {
                                clearStartLocked()
                                if (!msg.ok) _startErrors.tryEmit(msg.message.ifBlank { "主控未能开赛" })
                            }
                        }
                        else -> Unit
                    }
                }

                override fun onClose(code: Int, reason: String?, remote: Boolean) {
                    synchronized(lock) {
                        if (client !== this) return
                        _hubConnected.value = false
                        clearBindingLocked()
                    }
                }

                override fun onError(ex: Exception?) {
                    synchronized(lock) {
                        if (client !== this) return
                        _hubConnected.value = false
                        clearBindingLocked()
                    }
                }
            }
            ws.isTcpNoDelay = true
            ws.connectionLostTimeout = 4
            synchronized(lock) {
                runCatching { client?.close() }
                client = ws
            }
            runCatching { ws.connectBlocking(2500L, TimeUnit.MILLISECONDS) }
        } finally {
            isConnecting = false
        }
    }

    private fun clearBindingLocked() {
        clearStartLocked()
        _lobby.value = null
        bindTimeoutJob?.cancel()
        bindTimeoutJob = null
        _pendingCarId.value = null
        _confirmedCarId.value = null
        _boundCarOnline.value = false
        _telemetry.value = null
    }

    private fun disconnectLocked() {
        val previous = client
        client = null
        _hubConnected.value = false
        clearBindingLocked()
        _arenaCars.value = emptyMap()
        _arenaMapFrame.value = null
        lastInboundAtMs = 0L
        runCatching { previous?.close() }
    }

    private fun sendRaw(payload: String): Boolean {
        val ws = client ?: return false
        if (!ws.isOpen) return false
        return runCatching {
            ws.send(payload)
            true
        }.getOrDefault(false)
    }

    private fun clearStartLocked() {
        startTimeout?.cancel()
        startTimeout = null
        _starting.value = false
    }

    fun startPlayerMatch(): Boolean = synchronized(lock) {
        val car = _confirmedCarId.value ?: return@synchronized false
        if (!_hubConnected.value || !_boundCarOnline.value || _lobby.value?.hostCar != car ||
            _starting.value || _matchState.value !in setOf("idle", "finished")) return@synchronized false
        if (!sendRaw("""{"type":"player_start"}""")) return@synchronized false
        _starting.value = true
        startTimeout = scope.launch {
            delay(5000)
            synchronized(lock) {
                if (_starting.value && _matchState.value in setOf("idle", "finished")) {
                    _starting.value = false
                    _startErrors.tryEmit("主控尚未确认开赛，可以重试")
                }
            }
        }
        true
    }

    fun sendMove(x: Float, y: Float): Boolean {
        val carId = _confirmedCarId.value ?: return false
        if (!_hubConnected.value) return false
        val sx = ((if (x.isFinite()) x.coerceIn(-1f, 1f) else 0f) * 100f).roundToInt() / 100f
        val sy = ((if (y.isFinite()) y.coerceIn(-1f, 1f) else 0f) * 100f).roundToInt() / 100f
        return sendRaw("""{"type":"move","car_id":"$carId","x":$sx,"y":$sy}""")
    }

    fun sendEstop(): Boolean = sendRaw(
        _confirmedCarId.value?.let(TankProtocol::encodeEstop) ?: TankProtocol.encodeDogEstop()
    )

    fun sendDance(): Boolean = sendRaw("""{"type":"dance","car_id":"$desiredCarId"}""")

    fun sendShake(emotion: String = "loving", message: String = "Hello $desiredCarId!"): Boolean {
        val safeEmo = emotion.replace("\"", "")
        val safeMsg = message.replace("\"", "")
        return sendRaw("""{"type":"shake","car_id":"$desiredCarId","emotion":"$safeEmo","status":"$desiredCarId · SELECTED","message":"$safeMsg"}""")
    }

    fun sendEmotion(emotion: String, statusLabel: String = "", message: String = ""): Boolean {
        val safeEmo = emotion.replace("\"", "")
        val safeStatus = (statusLabel.ifBlank { "$desiredCarId · ${safeEmo.uppercase()}" }).replace("\"", "")
        val safeMsg = message.replace("\"", "")
        return sendRaw("""{"type":"emotion","car_id":"$desiredCarId","emotion":"$safeEmo","status":"$safeStatus","message":"$safeMsg"}""")
    }

    fun sendGameEvent(event: String, message: String = ""): Boolean {
        val safeEv = event.replace("\"", "")
        val safeMsg = message.replace("\"", "")
        return sendRaw("""{"type":"game_event","car_id":"$desiredCarId","event":"$safeEv","message":"$safeMsg"}""")
    }

    fun sendDogReact(event: String, text: String = "", volume: Int = 95): Boolean {
        val safeEv = event.replace("\"", "")
        val safeText = text.replace("\"", "")
        return sendRaw("""{"type":"dog_react","event":"$safeEv","text":"$safeText","volume":$volume}""")
    }

    fun sendLight(mode: Int): Boolean {
        val m = mode.coerceIn(2, 8)
        return sendRaw("""{"type":"light","car_id":"$desiredCarId","mode":$m}""")
    }

    fun sendSpeed(coeff: Float): Boolean {
        val c = ((if (coeff.isFinite()) coeff.coerceIn(0.2f, 1.0f) else 0.75f) * 100f).roundToInt() / 100f
        return sendRaw("""{"type":"speed","car_id":"$desiredCarId","coeff":$c}""")
    }

    fun sendPing(): Boolean = sendRaw(TankProtocol.encodePing(System.currentTimeMillis()))

    fun reconnectNow() {
        val h: String
        val p: Int
        val c: String
        synchronized(lock) {
            disconnectLocked()
            h = desiredHost
            p = desiredPort
            c = desiredCarId
        }
        scope.launch {
            start(h, p, c)
        }
    }

    companion object {
        private const val STALE_LINK_MS = 6500L
        private const val BIND_ACK_TIMEOUT_MS = 3500L
    }
}
