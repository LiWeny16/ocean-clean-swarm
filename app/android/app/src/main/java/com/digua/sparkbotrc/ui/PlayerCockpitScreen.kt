package com.digua.sparkbotrc.ui

import androidx.compose.runtime.Composable
import com.digua.sparkbotrc.server.ArenaMapFrame
import com.digua.sparkbotrc.server.TankProtocol
import kotlinx.coroutines.flow.StateFlow

/** Keeps the existing cockpit route while the player UI remains independent of direct-mode tools. */
@Composable
fun PlayerCockpitScreen(
    carId: String, matchState: String, remainingS: Float,
    car: TankProtocol.ArenaCarSnapshot?, connected: Boolean, joystick: Pair<Float, Float>,
    onThrottle: (Float) -> Unit, onSteer: (Float) -> Unit, onStop: () -> Unit,
    onBack: () -> Unit, onSettings: () -> Unit, onAdmin: () -> Unit,
    arenaMapFrame: StateFlow<ArenaMapFrame?>,
    onEmergencyStop: () -> Unit,
    lobby: TankProtocol.PlayerLobby?, starting: Boolean, onStart: () -> Unit,
    continuousDemo: Boolean = false
) = PlayerControlScreen(
    carId, matchState, remainingS, car, connected, joystick,
    onThrottle, onSteer, onStop, onBack, onSettings, onAdmin, arenaMapFrame, onEmergencyStop,
    lobby, starting, onStart, continuousDemo
)
