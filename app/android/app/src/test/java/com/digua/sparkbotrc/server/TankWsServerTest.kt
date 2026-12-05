package com.digua.sparkbotrc.server

import org.java_websocket.client.WebSocketClient
import org.java_websocket.handshake.ServerHandshake
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.ServerSocket
import java.net.URI
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class TankWsServerTest {

    private fun findFreePort(): Int = ServerSocket(0).use { it.localPort }

    private fun awaitCondition(timeoutMs: Long = 3000L, predicate: () -> Boolean): Boolean {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (System.currentTimeMillis() < deadline) {
            if (predicate()) return true
            Thread.sleep(20)
        }
        return predicate()
    }

    @Test
    fun `server rejects unsupported path and accepts ws path with telemetry clear on close`() {
        val port = findFreePort()
        val server = TankWsServer(port)
        try {
            server.start(port)
            assertTrue(awaitCondition { server.serverStatus.value is ServerStatus.Listening })

            // Unsupported path should be closed with 1008
            val badCloseLatch = CountDownLatch(1)
            var badCloseCode = -1
            val badClient = object : WebSocketClient(URI("ws://127.0.0.1:$port/invalid")) {
                override fun onOpen(handshakedata: ServerHandshake?) {}
                override fun onMessage(message: String?) {}
                override fun onClose(code: Int, reason: String?, remote: Boolean) {
                    badCloseCode = code
                    badCloseLatch.countDown()
                }
                override fun onError(ex: Exception?) {}
            }
            badClient.connect()
            assertTrue(badCloseLatch.await(3, TimeUnit.SECONDS))
            assertEquals(1008, badCloseCode)
            assertFalse(server.clientConnected.value)

            // Valid /ws path should connect, update telemetry, and clear telemetry on close
            val openLatch = CountDownLatch(1)
            val client = object : WebSocketClient(URI("ws://127.0.0.1:$port/ws")) {
                override fun onOpen(handshakedata: ServerHandshake?) {
                    openLatch.countDown()
                }
                override fun onMessage(message: String?) {}
                override fun onClose(code: Int, reason: String?, remote: Boolean) {}
                override fun onError(ex: Exception?) {}
            }
            client.connect()
            assertTrue(openLatch.await(3, TimeUnit.SECONDS))
            assertTrue(awaitCondition { server.clientConnected.value })

            client.send("""{"type":"telemetry","version":"2.0.0","battery_pct":77,"chassis_online":true}""")
            assertTrue(awaitCondition { server.telemetry.value?.batteryPct == 77 })
            assertNotNull(server.telemetry.value)

            client.closeBlocking()
            assertTrue(awaitCondition { !server.clientConnected.value })
            assertNull(server.telemetry.value)
        } finally {
            server.stop()
        }
    }

    @Test
    fun `server supports ensureStarted and rapid stop then restart on same port`() {
        val port = findFreePort()
        val server = TankWsServer(port)
        try {
            server.ensureStarted(port)
            assertTrue(awaitCondition { server.serverStatus.value is ServerStatus.Listening })
            // ensureStarted on already-listening same port should keep Listening state
            server.ensureStarted(port)
            assertTrue(server.serverStatus.value is ServerStatus.Listening)

            // Stop and immediately start again on the exact same port
            server.stop()
            server.start(port)
            assertTrue(awaitCondition { server.serverStatus.value is ServerStatus.Listening })
        } finally {
            server.stop()
        }
    }
}
