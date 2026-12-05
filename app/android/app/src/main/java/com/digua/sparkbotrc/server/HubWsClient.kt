package com.digua.sparkbotrc.server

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
import kotlin.math.roundToInt

/**
 * WebSocket client connecting an Android device to the RDK S100 Hub (/ws/app)
 * to control one of the 4 player SparkBots (A1..A4).
 */
class HubWsClient {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val lock = Any()

    @Volatile
    private var client: WebSocketClient? = null
    private var connectLoopJob: Job? = null
    private var desiredHost: String = TankProtocol.DEFAULT_RDK_HUB_HOST
    private var desiredPort: Int = TankProtocol.DEFAULT_WS_PORT
    private var desiredCarId: String = "A1"

    private val _hubConnected = MutableStateFlow(false)
    val hubConnected: StateFlow<Boolean> = _hubConnected.asStateFlow()

    private val _boundCarOnline = MutableStateFlow(false)
    val boundCarOnline: StateFlow<Boolean> = _boundCarOnline.asStateFlow()

    private val _telemetry = MutableStateFlow<TankProtocol.Telemetry?>(null)
    val telemetry: StateFlow<TankProtocol.Telemetry?> = _telemetry.asStateFlow()

    private val _arenaScores = MutableStateFlow(TankProtocol.ArenaScores())
    val arenaScores: StateFlow<TankProtocol.ArenaScores> = _arenaScores.asStateFlow()

    private val _arenaCars = MutableStateFlow<Map<String, TankProtocol.ArenaCarSnapshot>>(emptyMap())
    val arenaCars: StateFlow<Map<String, TankProtocol.ArenaCarSnapshot>> = _arenaCars.asStateFlow()

    private val _rttMs = MutableStateFlow<Long?>(null)
    val rttMs: StateFlow<Long?> = _rttMs.asStateFlow()

    private val _lastBindAck = MutableStateFlow<TankProtocol.BindAck?>(null)
    val lastBindAck: StateFlow<TankProtocol.BindAck?> = _lastBindAck.asStateFlow()

    fun start(host: String, port: Int, carId: String) {
        val cleanHost = host.trim().ifEmpty { TankProtocol.DEFAULT_RDK_HUB_HOST }
        val cleanPort = port.coerceIn(1, 65535)
        val cleanCar = carId.trim().uppercase().ifEmpty { "A1" }

        synchronized(lock) {
            val endpointChanged = (cleanHost != desiredHost || cleanPort != desiredPort)
            desiredHost = cleanHost
            desiredPort = cleanPort
            desiredCarId = cleanCar

            if (endpointChanged) {
                disconnectLocked()
            } else if (_hubConnected.value) {
                sendRaw(TankProtocol.encodeBindCar(desiredCarId))
            }

            if (connectLoopJob?.isActive == true) return
            connectLoopJob = scope.launch {
                while (isActive) {
                    if (!_hubConnected.value) {
                        connectOnce()
                    } else {
                        sendPing()
                    }
                    delay(2500L)
                }
            }
        }
    }

    fun selectCar(carId: String) {
        val cleanCar = carId.trim().uppercase().ifEmpty { "A1" }
        synchronized(lock) {
            desiredCarId = cleanCar
        }
        if (_hubConnected.value) {
            sendRaw(TankProtocol.encodeBindCar(cleanCar))
        }
    }

    fun stop() {
        synchronized(lock) {
            connectLoopJob?.cancel()
            connectLoopJob = null
            disconnectLocked()
        }
    }

    private fun connectOnce() {
        val uri = runCatching { URI("ws://$desiredHost:$desiredPort/ws/app") }.getOrNull() ?: return
        val ws = object : WebSocketClient(uri) {
            override fun onOpen(handshakedata: ServerHandshake?) {
                _hubConnected.value = true
                send(TankProtocol.encodeBindCar(desiredCarId))
            }

            override fun onMessage(message: String?) {
                if (message == null) return
                when (val msg = TankProtocol.decodeInbound(message)) {
                    is TankProtocol.BindAck -> _lastBindAck.value = msg
                    is TankProtocol.Pong -> {
                        val rtt = (System.currentTimeMillis() - msg.ts).coerceAtLeast(0L)
                        _rttMs.value = rtt
                    }
                    is TankProtocol.ArenaState -> {
                        _arenaScores.value = msg.scores
                        _arenaCars.value = msg.cars
                        val car = msg.cars[desiredCarId]
                        _boundCarOnline.value = car?.online == true
                        if (car != null) {
                            _telemetry.value = TankProtocol.Telemetry(
                                version = "2.0.0",
                                board = desiredCarId,
                                mac = car.mac,
                                ssid = "OpenNet-2.4G",
                                rssi = car.rssi,
                                ip = car.ip,
                                batteryPct = car.batteryPct,
                                charging = car.charging,
                                chassisOnline = car.online
                            )
                        }
                    }
                    else -> Unit
                }
            }

            override fun onClose(code: Int, reason: String?, remote: Boolean) {
                _hubConnected.value = false
                _boundCarOnline.value = false
            }

            override fun onError(ex: Exception?) {
                _hubConnected.value = false
            }
        }
        ws.connectionLostTimeout = 6
        synchronized(lock) {
            client?.close()
            client = ws
        }
        runCatching { ws.connectBlocking() }
    }

    private fun disconnectLocked() {
        runCatching { client?.close() }
        client = null
        _hubConnected.value = false
        _boundCarOnline.value = false
    }

    private fun sendRaw(payload: String): Boolean {
        val ws = client ?: return false
        if (!ws.isOpen) return false
        return runCatching {
            ws.send(payload)
            true
        }.getOrDefault(false)
    }

    fun sendMove(x: Float, y: Float): Boolean {
        val sx = ((if (x.isFinite()) x.coerceIn(-1f, 1f) else 0f) * 100f).roundToInt() / 100f
        val sy = ((if (y.isFinite()) y.coerceIn(-1f, 1f) else 0f) * 100f).roundToInt() / 100f
        return sendRaw("""{"type":"move","car_id":"$desiredCarId","x":$sx,"y":$sy}""")
    }

    fun sendEstop(): Boolean = sendRaw(TankProtocol.encodeEstop(desiredCarId))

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
        start(h, p, c)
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
}
