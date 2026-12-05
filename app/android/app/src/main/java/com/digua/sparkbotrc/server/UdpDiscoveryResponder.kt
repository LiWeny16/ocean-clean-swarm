package com.digua.sparkbotrc.server

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetSocketAddress
import java.net.SocketTimeoutException
import java.nio.charset.StandardCharsets
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Listens on UDP port 8766 for "SPARKBOT_DISCOVER" broadcasts from ESP32-S3
 * and replies unicast with {"type":"discover_ack","ws_port":<wsPort>}.
 */
class UdpDiscoveryResponder(
    private val udpPort: Int = TankProtocol.DEFAULT_UDP_DISCOVER_PORT,
    private val wsPortProvider: () -> Int
) {
    private val running = AtomicBoolean(false)
    private val lifecycleLock = Any()
    @Volatile
    private var socket: DatagramSocket? = null
    @Volatile
    private var workerThread: Thread? = null

    private val _isRunning = MutableStateFlow(false)
    val isRunning: StateFlow<Boolean> = _isRunning.asStateFlow()

    private val _lastDiscoverFrom = MutableStateFlow<String?>(null)
    val lastDiscoverFrom: StateFlow<String?> = _lastDiscoverFrom.asStateFlow()

    fun start() {
        synchronized(lifecycleLock) {
            if (!running.compareAndSet(false, true)) return
            val thread = Thread({
                runLoop()
            }, "SparkBot-UdpDiscover").apply {
                isDaemon = true
            }
            workerThread = thread
            thread.start()
        }
    }

    fun stop() {
        val threadToJoin: Thread?
        synchronized(lifecycleLock) {
            running.set(false)
            runCatching { socket?.close() }
            socket = null
            threadToJoin = workerThread
            threadToJoin?.interrupt()
            workerThread = null
            _isRunning.value = false
        }
        if (threadToJoin != null && threadToJoin !== Thread.currentThread()) {
            runCatching { threadToJoin.join(500) }
        }
    }

    private fun runLoop() {
        var localSocket: DatagramSocket? = null
        try {
            val sock = DatagramSocket(null).apply {
                reuseAddress = true
                broadcast = true
                soTimeout = 1000
                bind(InetSocketAddress(udpPort))
            }
            localSocket = sock
            synchronized(lifecycleLock) {
                if (!running.get()) {
                    runCatching { sock.close() }
                    return
                }
                socket = sock
                _isRunning.value = true
            }

            val buffer = ByteArray(512)
            while (running.get() && !sock.isClosed) {
                val packet = DatagramPacket(buffer, buffer.size)
                try {
                    sock.receive(packet)
                } catch (_: SocketTimeoutException) {
                    continue
                }
                val payload = String(packet.data, packet.offset, packet.length, StandardCharsets.UTF_8).trim()
                if (payload == TankProtocol.DISCOVER_REQUEST_MAGIC ||
                    payload.startsWith(TankProtocol.DISCOVER_REQUEST_MAGIC)
                ) {
                    val ackBytes = TankProtocol.encodeDiscoverAck(wsPortProvider())
                        .toByteArray(StandardCharsets.UTF_8)
                    val reply = DatagramPacket(ackBytes, ackBytes.size, packet.address, packet.port)
                    runCatching { sock.send(reply) }
                    _lastDiscoverFrom.value = packet.address?.hostAddress
                }
            }
        } catch (_: Exception) {
            // Socket closed during stop or bind failure; state updated in finally.
        } finally {
            runCatching { localSocket?.close() }
            synchronized(lifecycleLock) {
                if (socket === localSocket) {
                    socket = null
                    running.set(false)
                    _isRunning.value = false
                } else if (localSocket == null && workerThread === Thread.currentThread()) {
                    running.set(false)
                    _isRunning.value = false
                }
            }
        }
    }
}
