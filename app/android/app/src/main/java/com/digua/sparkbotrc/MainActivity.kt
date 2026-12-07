package com.digua.sparkbotrc

import android.os.Bundle
import android.content.Intent
import android.net.Uri
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.digua.sparkbotrc.ui.CockpitColors
import com.digua.sparkbotrc.ui.CockpitScreen
import com.digua.sparkbotrc.ui.CockpitViewModel
import com.digua.sparkbotrc.ui.SettingsScreen
import com.digua.sparkbotrc.ui.ShipSelectScreen
import com.digua.sparkbotrc.ui.SparkBotRcTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            SparkBotRcTheme {
                val vm: CockpitViewModel = viewModel()
                var showSettings by rememberSaveable { mutableStateOf(false) }

                val settings by vm.settings.collectAsStateWithLifecycle()
                val hubConnected by vm.hubConnected.collectAsStateWithLifecycle()
                val boundCarOnline by vm.boundCarOnline.collectAsStateWithLifecycle()
                val hubTelemetry by vm.hubTelemetry.collectAsStateWithLifecycle()
                val hubRttMs by vm.hubRttMs.collectAsStateWithLifecycle()
                val arenaScores by vm.arenaScores.collectAsStateWithLifecycle()
                val arenaCars by vm.arenaCars.collectAsStateWithLifecycle()
                val matchState by vm.matchState.collectAsStateWithLifecycle()
                val continuousDemo by vm.continuousDemo.collectAsStateWithLifecycle()
                val playerLobby by vm.playerLobby.collectAsStateWithLifecycle()
                val startingMatch by vm.startingMatch.collectAsStateWithLifecycle()
                val matchRemainingS by vm.matchRemainingS.collectAsStateWithLifecycle()
                val leaderboard by vm.leaderboard.collectAsStateWithLifecycle()
                val boardedCarId by vm.boardedCarId.collectAsStateWithLifecycle()
                val boardingCarId by vm.boardingCarId.collectAsStateWithLifecycle()
                val previewCarId by vm.previewCarId.collectAsStateWithLifecycle()
                val serverStatus by vm.serverStatus.collectAsStateWithLifecycle()
                val directConnected by vm.clientConnected.collectAsStateWithLifecycle()
                val clientAddress by vm.clientAddress.collectAsStateWithLifecycle()
                val directTelemetry by vm.telemetry.collectAsStateWithLifecycle()
                val directRttMs by vm.rttMs.collectAsStateWithLifecycle()
                val clientConnected = if (settings.hubMode) boundCarOnline else directConnected
                val telemetry = if (settings.hubMode) hubTelemetry else directTelemetry
                val rttMs = if (settings.hubMode) hubRttMs else directRttMs
                val lastConfigAck by vm.lastConfigAck.collectAsStateWithLifecycle()
                val udpDiscoveryRunning by vm.udpDiscoveryRunning.collectAsStateWithLifecycle()
                val lastDiscoverFrom by vm.lastDiscoverFrom.collectAsStateWithLifecycle()
                val joystickXY by vm.joystickXY.collectAsStateWithLifecycle()
                val spinDirection by vm.spinDirection.collectAsStateWithLifecycle()
                val selectedSpeedGear by vm.selectedSpeedGear.collectAsStateWithLifecycle()
                val selectedLightMode by vm.selectedLightMode.collectAsStateWithLifecycle()
                val localIps by vm.localIps.collectAsStateWithLifecycle()
                val notice by vm.notice.collectAsStateWithLifecycle()
                val isProvisioning by vm.isProvisioning.collectAsStateWithLifecycle()

                val snackbarHostState = remember { SnackbarHostState() }
                val lifecycleOwner = LocalLifecycleOwner.current
                DisposableEffect(lifecycleOwner) {
                    val observer = LifecycleEventObserver { _, event ->
                        if (event == Lifecycle.Event.ON_RESUME) {
                            vm.onAppResumed()
                        } else if (event == Lifecycle.Event.ON_STOP) {
                            vm.onAppStopped()
                        } else if (event == Lifecycle.Event.ON_PAUSE) {
                            vm.onAppPaused()
                        }
                    }
                    lifecycleOwner.lifecycle.addObserver(observer)
                    onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
                }

                LaunchedEffect(notice) {
                    val current = notice
                    if (current != null) {
                        snackbarHostState.showSnackbar(current.text)
                        vm.clearNotice()
                    }
                }

                Box(modifier = Modifier.fillMaxSize()) {
                    if (showSettings) {
                        SettingsScreen(
                            settings = settings,
                            serverStatus = serverStatus,
                            clientConnected = clientConnected,
                            udpDiscoveryRunning = udpDiscoveryRunning,
                            lastDiscoverFrom = lastDiscoverFrom,
                            localIps = localIps,
                            lastConfigAck = lastConfigAck,
                            isProvisioning = isProvisioning,
                            onBack = { showSettings = false },
                            onRefreshIps = vm::refreshLocalIps,
                            onSaveHubSettings = vm::updateHubSettings,
                            onRestartServer = vm::restartServer,
                            onStopServer = vm::stopServer,
                            onSendWifiToTank = vm::sendWifiAndServerToTank,
                            onProvisionViaAp = vm::provisionViaHotspotAp,
                            onUpdateMotorCalibration = vm::updateMotorCalibration
                        )
                    } else if (settings.hubMode && boardedCarId == null) {
                        ShipSelectScreen(
                            hubConnected = hubConnected,
                            previewCarId = previewCarId,
                            boardingCarId = boardingCarId,
                            myClientId = vm.myClientId,
                            matchState = matchState,
                            continuousDemo = continuousDemo,
                            matchRemainingS = matchRemainingS,
                            arenaCars = arenaCars,
                            onPreviewSelectCar = vm::selectCarId,
                            onBoardShip = vm::boardShip,
                            onReconnectHub = vm::reconnectHub,
                            onEmergencyStop = vm::emergencyStop,
                            onOpenSettings = {
                                vm.refreshLocalIps()
                                showSettings = true
                            }
                        )
                    } else {
                        val activeShipId = boardedCarId ?: settings.selectedCarId
                        CockpitScreen(
                            hubMode = settings.hubMode,
                            hubConnected = hubConnected,
                            selectedCarId = activeShipId,
                            matchState = matchState,
                            continuousDemo = continuousDemo,
                            matchRemainingS = matchRemainingS,
                            leaderboard = leaderboard,
                            arenaScores = arenaScores,
                            arenaCars = arenaCars,
                            arenaMapFrame = vm.arenaMapFrame,
                            serverStatus = serverStatus,
                            clientConnected = clientConnected,
                            clientAddress = if (settings.hubMode) telemetry?.ip else clientAddress,
                            telemetry = telemetry,
                            rttMs = rttMs,
                            joystickXY = joystickXY,
                            selectedSpeedGear = selectedSpeedGear,
                            selectedLightMode = selectedLightMode,
                            onBackToDock = vm::returnToDock,
                            onReconnectHub = vm::reconnectHub,
                            onThrottleChanged = vm::updateThrottle,
                            onSteerChanged = vm::updateSteer,
                            onSelectSpeedGear = vm::selectSpeedGear,
                            onSelectLightMode = vm::selectLightMode,
                            onShakeClick = vm::triggerShake,
                            onGameEventClick = vm::triggerGameEvent,
                            onDogReactClick = { ev -> vm.triggerDogReact(ev) },
                            onDanceClick = vm::triggerDance,
                            onEmergencyStop = vm::emergencyStop,
                            onStopPlayerMotion = vm::stopPlayerMotion,
                            playerLobby = playerLobby,
                            startingMatch = startingMatch,
                            onStartMatch = vm::startPlayerMatch,
                            onOpenAdmin = {
                                vm.stopPlayerMotion()
                                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("http://${settings.hubHost}:8080/admin")))
                            },
                            onRetryServer = vm::retryServer,
                            onOpenSettings = {
                                vm.stopPlayerMotion()
                                vm.refreshLocalIps()
                                showSettings = true
                            }
                        )
                    }

                    SnackbarHost(
                        hostState = snackbarHostState,
                        modifier = Modifier
                            .align(Alignment.TopCenter)
                            .padding(top = 6.dp, start = 16.dp, end = 16.dp)
                    ) { data ->
                        Snackbar(
                            snackbarData = data,
                            containerColor = CockpitColors.SurfaceElevated,
                            contentColor = CockpitColors.TextPrimary
                        )
                    }
                }
            }
        }
    }
}
