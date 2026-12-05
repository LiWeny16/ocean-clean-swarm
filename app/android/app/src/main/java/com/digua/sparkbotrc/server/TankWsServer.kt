package com.digua.sparkbotrc.server

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.java_websocket.WebSocket
import org.java_websocket.handshake.ClientHandshake
import org.java_websocket.server.WebSocketServer
import java.net.BindException
import java.net.InetSocketAddress
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

sealed interface ServerStatus {
    data object Stopped : ServerStatus
    data class Starting(val port: Int) : ServerStatus
    data class Listening(val port: Int) : ServerStatus
    data class Error(val message: String) : ServerStatus
}

/**
 * Portable WebSocket server hosting the SparkBot Tank control & telemetry endpoint.
 * Accepts connections on both `/` and `/ws` and keeps the newest tank session active.
 */
class TankWsServer(
    initialPort: Int = TankProtocol.DEFAULT_WS_PORT
) {
    @Volatile
    var port: Int = initialPort
        private set

    private val lock = Any()
    private val lifecycleLock = Any()

    @Volatile
    private var wsServer: InternalWsServer? = null
    private var activeSocket: WebSocket? = null

    private val _serverStatus = MutableStateFlow<ServerStatus>(ServerStatus.Stopped)
    val serverStatus: StateFlow<ServerStatus> = _serverStatus.asStateFlow()

    private val _clientConnected = MutableStateFlow(false)
    val clientConnected: StateFlow<Boolean> = _clientConnected.asStateFlow()

    private val _clientAddress = MutableStateFlow<String?>(null)
    val clientAddress: StateFlow<String?> = _clientAddress.asStateFlow()

    private val _telemetry = MutableStateFlow<TankProtocol.Telemetry?>(null)
    val telemetry: StateFlow<TankProtocol.Telemetry?> = _telemetry.asStateFlow()

    private val _rttMs = MutableStateFlow<Long?>(null)
    val rttMs: StateFlow<Long?> = _rttMs.asStateFlow()

    private val _lastConfigAck = MutableStateFlow<TankProtocol.ConfigAck?>(null)
    val lastConfigAck: StateFlow<TankProtocol.ConfigAck?> = _lastConfigAck.asStateFlow()

    fun ensureStarted(listenPort: Int = port) {
        val targetPort = listenPort.coerceIn(1024, 65535)
        val status = _serverStatus.value
        if ((status is ServerStatus.Listening && status.port == targetPort) ||
            (status is ServerStatus.Starting && status.port == targetPort)
        ) {
            return
        }
        start(targetPort)
    }

    fun start(listenPort: Int = port) {
        synchronized(lifecycleLock) {
            val targetPort = listenPort.coerceIn(1024, 65535)
            val maxAttempts = 3
            for (attempt in 1..maxAttempts) {
                val previousServer = detachServerForStop()
                if (previousServer != null) {
                    runCatching { previousServer.stop(1500) }
                }
                val startResultLatch = CountDownLatch(1)
                var bindError: Exception? = null
                synchronized(lock) {
                    port = targetPort
                    _serverStatus.value = ServerStatus.Starting(port)
                    val server = InternalWsServer(
                        address = InetSocketAddress(port),
                        onBindResolved = { err ->
                            bindError = err
                            startResultLatch.countDown()
                        }
                    ).apply {
                        isReuseAddr = true
                        isTcpNoDelay = true
                        connectionLostTimeout = 10
                    }
                    wsServer = server
                    server.start()
                }
                val settled = startResultLatch.await(1500, TimeUnit.MILLISECONDS)
                if (settled && bindError == null) {
                    return
                }
                if (settled && bindError !is BindException) {
                    return
                }
                if (attempt == maxAttempts) {
                    return
                }
                Thread.sleep(250)
            }
        }
    }

    fun stop() {
        synchronized(lifecycleLock) {
            val previousServer = detachServerForStop()
            if (previousServer != null) {
                runCatching { previousServer.stop(1500) }
            }
        }
    }

    private fun detachServerForStop(): InternalWsServer? {
        return synchronized(lock) {
            val current = wsServer
            wsServer = null
            activeSocket = null
            _clientConnected.value = false
            _clientAddress.value = null
            _rttMs.value = null
            _telemetry.value = null
            _serverStatus.value = ServerStatus.Stopped
            current
        }
    }

    fun sendRaw(payload: String): Boolean {
        val socket = synchronized(lock) { activeSocket } ?: return false
        if (!socket.isOpen) return false
        return runCatching {
            socket.send(payload)
            true
        }.getOrElse { false }
    }

    fun sendMove(x: Float, y: Float): Boolean = sendRaw(TankProtocol.encodeMove(x, y))

    fun sendDance(): Boolean = sendRaw(TankProtocol.encodeDance())

    fun sendLight(mode: Int): Boolean = sendRaw(TankProtocol.encodeLight(mode))

    fun sendSpeed(coeff: Float): Boolean = sendRaw(TankProtocol.encodeSpeed(coeff))

    fun sendMotorConfig(leftInvert: Boolean, rightInvert: Boolean, swapLr: Boolean): Boolean =
        sendRaw(TankProtocol.encodeMotorConfig(leftInvert, rightInvert, swapLr))

    fun sendSetWifi(
        ssid: String,
        password: String,
        serverHost: String,
        serverPort: Int,
        reboot: Boolean = true
    ): Boolean = sendRaw(
        TankProtocol.encodeSetWifi(
            ssid = ssid,
            password = password,
            serverHost = serverHost,
            serverPort = serverPort,
            reboot = reboot
        )
    )

    fun sendPing(nowMillis: Long = System.currentTimeMillis()): Boolean =
        sendRaw(TankProtocol.encodePing(nowMillis))

    fun clearLastConfigAck() {
        _lastConfigAck.value = null
    }

    private inner class InternalWsServer(
        address: InetSocketAddress,
        private val onBindResolved: (Exception?) -> Unit
    ) : WebSocketServer(address) {
        override fun onStart() {
            synchronized(lock) {
                if (wsServer === this) {
                    _serverStatus.value = ServerStatus.Listening(port)
                }
            }
            onBindResolved(null)
        }

        override fun onOpen(conn: WebSocket, handshake: ClientHandshake) {
            val path = handshake.resourceDescriptor.orEmpty()
            val validPath = path.isEmpty() || path == "/" || path == "/ws" || path.startsWith("/ws?")
            if (!validPath) {
                runCatching { conn.close(1008, "Unsupported path") }
                return
            }

            val previous: WebSocket?
            synchronized(lock) {
                if (wsServer !== this) {
                    runCatching { conn.close(1000, "Server stopped") }
                    return
                }
                previous = activeSocket
                activeSocket = conn
                val addr = conn.remoteSocketAddress?.address?.hostAddress
                _clientAddress.value = addr
                _clientConnected.value = true
                _rttMs.value = null
                _telemetry.value = null
            }
            if (previous != null && previous !== conn && previous.isOpen) {
                runCatching { previous.close(1000, "Replaced by newer connection") }
            }
        }

        override fun onClose(conn: WebSocket, code: Int, reason: String?, remote: Boolean) {
            synchronized(lock) {
                if (activeSocket === conn) {
                    activeSocket = null
                    _clientConnected.value = false
                    _clientAddress.value = null
                    _rttMs.value = null
                    _telemetry.value = null
                }
            }
        }

        override fun onMessage(conn: WebSocket, message: String) {
            val parsed = TankProtocol.decodeInbound(message) ?: return
            synchronized(lock) {
                if (activeSocket !== conn) return
                when (parsed) {
                    is TankProtocol.Telemetry -> _telemetry.value = parsed
                    is TankProtocol.ConfigAck -> _lastConfigAck.value = parsed
                    is TankProtocol.Pong -> {
                        val now = System.currentTimeMillis()
                        if (parsed.ts > 0 && now >= parsed.ts) {
                            _rttMs.value = (now - parsed.ts).coerceAtMost(9999L)
                        }
                    }
                    else -> Unit
                }
            }
        }

        override fun onError(conn: WebSocket?, ex: Exception) {
            if (conn == null) {
                synchronized(lock) {
                    if (wsServer === this) {
                        _serverStatus.value = ServerStatus.Error(ex.message ?: "WebSocket server error")
                    }
                }
                onBindResolved(ex)
            } else {
                synchronized(lock) {
                    if (activeSocket === conn && !conn.isOpen) {
                        activeSocket = null
                        _clientConnected.value = false
                        _clientAddress.value = null
                        _rttMs.value = null
                        _telemetry.value = null
                    }
                }
            }
        }
    }
}
