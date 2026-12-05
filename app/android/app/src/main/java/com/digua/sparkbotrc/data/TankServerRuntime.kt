package com.digua.sparkbotrc.data

import android.content.Context
import android.net.wifi.WifiManager
import com.digua.sparkbotrc.server.HubWsClient
import com.digua.sparkbotrc.server.TankProtocol
import com.digua.sparkbotrc.server.TankWsServer
import com.digua.sparkbotrc.server.UdpDiscoveryResponder
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * Process-wide singleton hosting the WS + UDP server runtime and serializing start/stop transitions
 * so rapid Activity exit/reopen never races on socket bind/close.
 */
@OptIn(ExperimentalCoroutinesApi::class)
object TankServerRuntime {
    val hubClient = HubWsClient()
    val wsServer = TankWsServer(TankProtocol.DEFAULT_WS_PORT)
    val udpResponder = UdpDiscoveryResponder(
        udpPort = TankProtocol.DEFAULT_UDP_DISCOVER_PORT,
        wsPortProvider = { wsServer.port }
    )

    val wsTxDispatcher = Dispatchers.IO.limitedParallelism(1)
    val serverControlDispatcher = Dispatchers.IO.limitedParallelism(1)
    private val runtimeScope = CoroutineScope(SupervisorJob() + serverControlDispatcher)

    private val clientLock = Any()
    private var activeClients = 0
    private var multicastLock: WifiManager.MulticastLock? = null

    init {
        CoroutineScope(SupervisorJob() + wsTxDispatcher).launch {
            while (true) {
                delay(3000L)
                if (wsServer.clientConnected.value) {
                    wsServer.sendPing()
                }
            }
        }
    }

    fun registerClient() {
        synchronized(clientLock) {
            activeClients++
        }
    }

    fun startAutoIfEnabled(appContext: Context, listenPort: Int, autoStart: Boolean) {
        if (!autoStart) return
        val ctx = appContext.applicationContext
        runtimeScope.launch {
            val stillActive = synchronized(clientLock) { activeClients > 0 }
            if (stillActive) {
                acquireMulticastLock(ctx)
                wsServer.ensureStarted(listenPort)
                udpResponder.start()
            }
        }
    }

    fun onClientClosed() {
        val shouldStop: Boolean
        synchronized(clientLock) {
            if (activeClients > 0) {
                activeClients--
            }
            shouldStop = (activeClients == 0)
        }
        if (shouldStop) {
            runtimeScope.launch {
                val stillZero = synchronized(clientLock) { activeClients == 0 }
                if (stillZero) {
                    stopServerSync()
                }
            }
        }
    }

    fun startOrRestartSync(appContext: Context, listenPort: Int) {
        acquireMulticastLock(appContext.applicationContext)
        udpResponder.stop()
        wsServer.start(listenPort)
        udpResponder.start()
    }

    fun stopServerSync() {
        udpResponder.stop()
        wsServer.stop()
        releaseMulticastLock()
    }

    private fun acquireMulticastLock(appContext: Context) {
        runCatching {
            if (multicastLock == null) {
                val wifiManager = appContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
                multicastLock = wifiManager?.createMulticastLock("SparkBotDiscoveryLock")?.apply {
                    setReferenceCounted(false)
                }
            }
            if (multicastLock?.isHeld == false) {
                multicastLock?.acquire()
            }
        }
    }

    private fun releaseMulticastLock() {
        runCatching {
            if (multicastLock?.isHeld == true) {
                multicastLock?.release()
            }
        }
    }
}
