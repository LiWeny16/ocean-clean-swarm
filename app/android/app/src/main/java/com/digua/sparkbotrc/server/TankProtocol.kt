package com.digua.sparkbotrc.server

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.math.roundToInt

/**
 * Portable JSON protocol definitions for SparkBot Tank remote control & telemetry.
 * Strictly independent of Android UI/Context so the server module can be reused on JVM/PC.
 */
object TankProtocol {
    const val DEFAULT_WS_PORT = 8765
    const val DEFAULT_UDP_DISCOVER_PORT = 8766
    const val DEFAULT_RDK_HUB_HOST = "192.168.1.117"
    const val DISCOVER_REQUEST_MAGIC = "SPARKBOT_DISCOVER"

    internal fun permitsManualDrive(matchState: String): Boolean = true

    val json = Json {
        ignoreUnknownKeys = true
        encodeDefaults = true
        explicitNulls = false
    }

    @Serializable
    data class MoveCommand(
        val type: String = "move",
        val x: Float,
        val y: Float
    )

    @Serializable
    data class DanceCommand(
        val type: String = "dance"
    )

    @Serializable
    data class LightCommand(
        val type: String = "light",
        val mode: Int
    )

    @Serializable
    data class SpeedCommand(
        val type: String = "speed",
        val coeff: Float
    )

    @Serializable
    data class MotorConfigCommand(
        val type: String = "motor_config",
        @SerialName("left_invert") val leftInvert: Boolean,
        @SerialName("right_invert") val rightInvert: Boolean,
        @SerialName("swap_lr") val swapLr: Boolean
    )

    @Serializable
    data class SetWifiCommand(
        val type: String = "set_wifi",
        val ssid: String,
        val password: String,
        @SerialName("server_host") val serverHost: String = "auto",
        @SerialName("server_port") val serverPort: Int = DEFAULT_WS_PORT,
        val reboot: Boolean = true
    )

    @Serializable
    data class PingCommand(
        val type: String = "ping",
        val ts: Long
    )

    @Serializable
    data class DiscoverAck(
        val type: String = "discover_ack",
        @SerialName("ws_port") val wsPort: Int
    )

    sealed interface InboundMessage

    @Serializable
    data class PlayerLobby(
        val boarded: Int = 0,
        val capacity: Int = 4,
        @SerialName("host_car") val hostCar: String? = null
    )

    @Serializable
    data class MatchAck(val cmd: String, val ok: Boolean, val message: String = "") : InboundMessage

    @Serializable
    data class Telemetry(
        val type: String = "telemetry",
        val version: String = "",
        val board: String = "",
        val mac: String = "",
        val ssid: String = "",
        val rssi: Int = 0,
        val ip: String = "",
        @SerialName("free_sram") val freeSram: Long = 0,
        @SerialName("battery_pct") val batteryPct: Int = -1,
        val charging: Boolean = false,
        @SerialName("chassis_online") val chassisOnline: Boolean = false,
        @SerialName("light_mode") val lightMode: Int = 2,
        @SerialName("motor_cfg") val motorCfg: Int = 2,
        @SerialName("uptime_s") val uptimeS: Long = 0
    ) : InboundMessage

    @Serializable
    data class ConfigAck(
        val type: String = "config_ack",
        val ok: Boolean = false,
        val message: String = ""
    ) : InboundMessage

    @Serializable
    data class Pong(
        val type: String = "pong",
        val ts: Long = 0
    ) : InboundMessage

    @Serializable
    data class BindCarCommand(
        val type: String = "bind_car",
        @SerialName("car_id") val carId: String,
        @SerialName("client_name") val clientName: String = "android-app"
    )

    @Serializable
    data class EstopCommand(
        val type: String = "estop",
        @SerialName("car_id") val carId: String = ""
    )

    @Serializable
    data class BindAck(
        val type: String = "bind_ack",
        val ok: Boolean = false,
        @SerialName("car_id") val carId: String = "",
        val message: String = ""
    ) : InboundMessage

    @Serializable
    data class ArenaScores(
        @SerialName("A") val a: Int = 0,
        @SerialName("B") val b: Int = 0,
        @SerialName("C") val c: Int = 0,
        val total: Int = 0
    )

    @Serializable
    data class ArenaCarPose(
        val x: Float = 0f,
        val y: Float = 0f,
        @SerialName("yaw_deg") val yawDeg: Float = 0f,
        val visible: Boolean = false
    )

    @Serializable
    data class RecycleAward(
        val id: String,
        @SerialName("trash_type") val trashType: String,
        val zone: String,
        val points: Int
    ) {
        fun caption(): String {
            val name = when (trashType) {
                "foam" -> "泡沫"
                "bottle_cap" -> "瓶盖"
                "fishing_net" -> "渔网"
                else -> "垃圾"
            }
            return "$name → ${zone.substringBefore('_')} 区  +${points}分"
        }
    }

    @Serializable
    data class ArenaCarSnapshot(
        val role: String = "player",
        val online: Boolean = false,
        val mac: String = "",
        val ip: String = "",
        val version: String = "",
        @SerialName("free_sram") val freeSram: Long = 0,
        @SerialName("battery_pct") val batteryPct: Int = -1,
        val charging: Boolean = false,
        val rssi: Int = 0,
        val locked: Boolean = false,
        @SerialName("penalty_state") val penaltyState: String = "NORMAL",
        @SerialName("speed_cap") val speedCap: Float = 1.0f,
        val score: Int = 0,
        @SerialName("recycle_awards") val recycleAwards: List<RecycleAward> = emptyList(),
        @SerialName("foam_count") val foamCount: Int = 0,
        @SerialName("bottle_cap_count") val bottleCapCount: Int = 0,
        @SerialName("fishing_net_count") val fishingNetCount: Int = 0,
        @SerialName("penalty_remaining_s") val penaltyRemainingS: Float = 0f,
        @SerialName("penalty_count") val penaltyCount: Int = 0,
        @SerialName("claimed_by") val claimedBy: String = "",
        @SerialName("control_mode") val controlMode: String? = null,
        val joinable: Boolean? = null,
        val pose: ArenaCarPose = ArenaCarPose()
    ) {
        val canJoin: Boolean get() = joinable ?: (role == "player" && claimedBy.isBlank())
        val aiDriven: Boolean get() = controlMode == "ai" || (controlMode == null && role != "player")
    }

    @Serializable
    data class LeaderboardEntry(
        @SerialName("car_id") val carId: String = "",
        val role: String = "player",
        val score: Int = 0,
        val foam: Int = 0,
        @SerialName("bottle_cap") val bottleCap: Int = 0,
        @SerialName("fishing_net") val fishingNet: Int = 0,
        @SerialName("total_items") val totalItems: Int = 0,
        @SerialName("penalty_state") val penaltyState: String = "NORMAL",
        val online: Boolean = false,
        val rank: Int = 1
    )

    @Serializable
    data class ArenaState(
        val type: String = "arena_state",
        val ts: Double = 0.0,
        @SerialName("protocol_version") val protocolVersion: Int = 2,
        @SerialName("match_state") val matchState: String = "idle",
        @SerialName("continuous_demo") val continuousDemo: Boolean = false,
        @SerialName("remaining_s") val remainingS: Float = 100f,
        val scores: ArenaScores = ArenaScores(),
        val leaderboard: List<LeaderboardEntry> = emptyList(),
        @SerialName("bound_car") val boundCar: String? = null,
        val cars: Map<String, ArenaCarSnapshot> = emptyMap(),
        val lobby: PlayerLobby? = null
    ) : InboundMessage

    private fun round2(value: Float): Float {
        if (!value.isFinite()) return 0f
        return (value * 100f).roundToInt() / 100f
    }

    fun encodeMove(x: Float, y: Float): String {
        val safeX = if (x.isFinite()) x.coerceIn(-1f, 1f) else 0f
        val safeY = if (y.isFinite()) y.coerceIn(-1f, 1f) else 0f
        return json.encodeToString(MoveCommand(x = round2(safeX), y = round2(safeY)))
    }

    fun encodeDance(): String = json.encodeToString(DanceCommand())

    fun encodeLight(mode: Int): String =
        json.encodeToString(LightCommand(mode = mode.coerceIn(2, 8)))

    fun encodeSpeed(coeff: Float): String {
        val safeCoeff = if (coeff.isFinite()) coeff.coerceIn(0.2f, 1.0f) else 0.5f
        return json.encodeToString(SpeedCommand(coeff = round2(safeCoeff)))
    }

    fun encodeMotorConfig(leftInvert: Boolean, rightInvert: Boolean, swapLr: Boolean): String =
        json.encodeToString(
            MotorConfigCommand(
                leftInvert = leftInvert,
                rightInvert = rightInvert,
                swapLr = swapLr
            )
        )

    fun encodeSetWifi(
        ssid: String,
        password: String,
        serverHost: String = "auto",
        serverPort: Int = DEFAULT_WS_PORT,
        reboot: Boolean = true
    ): String = json.encodeToString(
        SetWifiCommand(
            ssid = ssid,
            password = password,
            serverHost = serverHost.ifBlank { "auto" },
            serverPort = serverPort.coerceIn(1, 65535),
            reboot = reboot
        )
    )

    fun encodePing(tsMillis: Long): String = json.encodeToString(PingCommand(ts = tsMillis))

    fun encodeBindCar(carId: String, clientName: String = "android-app"): String =
        json.encodeToString(BindCarCommand(carId = carId.trim().uppercase(), clientName = clientName))

    fun encodeUnbindCar(): String = """{"type":"unbind_car"}"""

    fun encodeEstop(carId: String): String =
        json.encodeToString(EstopCommand(carId = carId))

    fun encodeDogEstop(): String = """{"type":"estop"}"""

    fun encodeDiscoverAck(wsPort: Int): String =
        json.encodeToString(DiscoverAck(wsPort = wsPort))

    fun decodeInbound(raw: String): InboundMessage? {
        return runCatching {
            val element = json.parseToJsonElement(raw)
            val type = element.jsonObject["type"]?.jsonPrimitive?.content ?: return null
            when (type) {
                "telemetry" -> json.decodeFromJsonElement(Telemetry.serializer(), element)
                "config_ack" -> json.decodeFromJsonElement(ConfigAck.serializer(), element)
                "pong" -> json.decodeFromJsonElement(Pong.serializer(), element)
                "bind_ack" -> json.decodeFromJsonElement(BindAck.serializer(), element)
                "match_ack" -> json.decodeFromJsonElement(MatchAck.serializer(), element)
                "arena_state" -> json.decodeFromJsonElement(ArenaState.serializer(), element)
                else -> null
            }
        }.getOrNull()
    }
}
