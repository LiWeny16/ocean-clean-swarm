package com.digua.sparkbotrc.server

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.ServerSocket
import java.nio.charset.StandardCharsets

class UdpDiscoveryResponderTest {

    private fun findFreeUdpPort(): Int = DatagramSocket(0).use { it.localPort }

    private fun awaitCondition(timeoutMs: Long = 3000L, predicate: () -> Boolean): Boolean {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (System.currentTimeMillis() < deadline) {
            if (predicate()) return true
            Thread.sleep(20)
        }
        return predicate()
    }

    @Test
    fun `responder answers discover and handles rapid stop and restart`() {
        val udpPort = findFreeUdpPort()
        val wsPort = ServerSocket(0).use { it.localPort }
        val responder = UdpDiscoveryResponder(udpPort = udpPort, wsPortProvider = { wsPort })

        try {
            responder.start()
            assertTrue(awaitCondition { responder.isRunning.value })

            // Rapid stop + restart should not leave isRunning clobbered to false
            responder.stop()
            assertFalse(responder.isRunning.value)
            responder.start()
            assertTrue(awaitCondition { responder.isRunning.value })

            DatagramSocket().use { client ->
                client.soTimeout = 2000
                val reqBytes = TankProtocol.DISCOVER_REQUEST_MAGIC.toByteArray(StandardCharsets.UTF_8)
                val reqPacket = DatagramPacket(
                    reqBytes,
                    reqBytes.size,
                    InetAddress.getByName("127.0.0.1"),
                    udpPort
                )
                client.send(reqPacket)

                val respBuf = ByteArray(256)
                val respPacket = DatagramPacket(respBuf, respBuf.size)
                client.receive(respPacket)
                val respStr = String(respPacket.data, 0, respPacket.length, StandardCharsets.UTF_8)
                assertEquals("""{"type":"discover_ack","ws_port":$wsPort}""", respStr)
            }
        } finally {
            responder.stop()
            assertFalse(responder.isRunning.value)
        }
    }
}
