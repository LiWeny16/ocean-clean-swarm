package com.digua.sparkbotrc.server

import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TankProtocolTest {

    @Test
    fun `lobby follows the server captain and recognizes a rejected start`() {
        val state = TankProtocol.decodeInbound(
            """{"type":"arena_state","lobby":{"boarded":2,"capacity":4,"host_car":"A2"}}"""
        ) as TankProtocol.ArenaState
        assertEquals(TankProtocol.PlayerLobby(2, 4, "A2"), state.lobby)
        val legacy = TankProtocol.decodeInbound("""{"type":"arena_state"}""") as TankProtocol.ArenaState
        assertNull(legacy.lobby)
        val ack = TankProtocol.decodeInbound(
            """{"type":"match_ack","cmd":"player_start","ok":false,"message":"等待船长"}"""
        ) as TankProtocol.MatchAck
        assertFalse(ack.ok)
        assertEquals("等待船长", ack.message)
    }



    @Test
    fun `manual driving is available before and during a match`() {
        assertTrue(TankProtocol.permitsManualDrive("idle"))
        assertTrue(TankProtocol.permitsManualDrive("running"))
        for (state in listOf("preparing", "paused", "finished", "")) {
            assertFalse(TankProtocol.permitsManualDrive(state))
        }
    }

    @Test
    fun `dog emergency stop from the lobby needs no car selection`() {
        val command = TankProtocol.json.parseToJsonElement(TankProtocol.encodeDogEstop()).jsonObject
        assertEquals("estop", command["type"]?.jsonPrimitive?.content)
        assertFalse(command.containsKey("car_id"))
    }

    @Test
    fun `encodeMove clamps range and includes type move`() {
        val raw = TankProtocol.encodeMove(1.5f, -1.8f)
        val obj = TankProtocol.json.parseToJsonElement(raw).jsonObject
        assertEquals("move", obj["type"]?.jsonPrimitive?.content)
        assertEquals(1.0f, obj["x"]?.jsonPrimitive?.content?.toFloat())
        assertEquals(-1.0f, obj["y"]?.jsonPrimitive?.content?.toFloat())
    }

    @Test
    fun `encodeDance light speed ping discoverAck produce expected types`() {
        assertEquals("{\"type\":\"dance\"}", TankProtocol.encodeDance())

        val lightObj = TankProtocol.json.parseToJsonElement(TankProtocol.encodeLight(99)).jsonObject
        assertEquals("light", lightObj["type"]?.jsonPrimitive?.content)
        assertEquals(8, lightObj["mode"]?.jsonPrimitive?.content?.toInt())

        val speedObj = TankProtocol.json.parseToJsonElement(TankProtocol.encodeSpeed(0.75f)).jsonObject
        assertEquals("speed", speedObj["type"]?.jsonPrimitive?.content)
        assertEquals(0.75f, speedObj["coeff"]?.jsonPrimitive?.content?.toFloat())

        val pingObj = TankProtocol.json.parseToJsonElement(TankProtocol.encodePing(1733023000L)).jsonObject
        assertEquals("ping", pingObj["type"]?.jsonPrimitive?.content)
        assertEquals(1733023000L, pingObj["ts"]?.jsonPrimitive?.content?.toLong())

        val ackObj = TankProtocol.json.parseToJsonElement(TankProtocol.encodeDiscoverAck(8765)).jsonObject
        assertEquals("discover_ack", ackObj["type"]?.jsonPrimitive?.content)
        assertEquals(8765, ackObj["ws_port"]?.jsonPrimitive?.content?.toInt())

        val motorObj = TankProtocol.json.parseToJsonElement(
            TankProtocol.encodeMotorConfig(leftInvert = false, rightInvert = true, swapLr = true)
        ).jsonObject
        assertEquals("motor_config", motorObj["type"]?.jsonPrimitive?.content)
        assertEquals("false", motorObj["left_invert"]?.jsonPrimitive?.content)
        assertEquals("true", motorObj["right_invert"]?.jsonPrimitive?.content)
        assertEquals("true", motorObj["swap_lr"]?.jsonPrimitive?.content)
    }

    @Test
    fun `encodeSetWifi includes all required fields`() {
        val raw = TankProtocol.encodeSetWifi(
            ssid = "MyWifi",
            password = "secret",
            serverHost = "",
            serverPort = 8765,
            reboot = true
        )
        val obj = TankProtocol.json.parseToJsonElement(raw).jsonObject
        assertEquals("set_wifi", obj["type"]?.jsonPrimitive?.content)
        assertEquals("MyWifi", obj["ssid"]?.jsonPrimitive?.content)
        assertEquals("secret", obj["password"]?.jsonPrimitive?.content)
        assertEquals("auto", obj["server_host"]?.jsonPrimitive?.content)
        assertEquals(8765, obj["server_port"]?.jsonPrimitive?.content?.toInt())
        assertEquals("true", obj["reboot"]?.jsonPrimitive?.content)
    }

    @Test
    fun `decodeInbound parses telemetry config_ack and pong`() {
        val telemetryJson = """
            {
              "type": "telemetry",
              "version": "2.0.0",
              "board": "esp-sparkbot",
              "mac": "cc:68:c7:a1:24:40",
              "ssid": "Burger-King-5G",
              "rssi": -52,
              "ip": "192.168.43.100",
              "free_sram": 135815,
              "battery_pct": 85,
              "charging": false,
              "chassis_online": true,
              "light_mode": 3,
              "uptime_s": 42,
              "extra_future_field": "ignored"
            }
        """.trimIndent()

        val msg = TankProtocol.decodeInbound(telemetryJson)
        assertTrue(msg is TankProtocol.Telemetry)
        val t = msg as TankProtocol.Telemetry
        assertEquals("2.0.0", t.version)
        assertEquals("Burger-King-5G", t.ssid)
        assertEquals(-52, t.rssi)
        assertEquals(135815L, t.freeSram)
        assertEquals(85, t.batteryPct)
        assertFalse(t.charging)
        assertTrue(t.chassisOnline)
        assertEquals(3, t.lightMode)

        val ack = TankProtocol.decodeInbound("""{"type":"config_ack","ok":true,"message":"saved"}""")
        assertEquals(TankProtocol.ConfigAck(type = "config_ack", ok = true, message = "saved"), ack)

        val pong = TankProtocol.decodeInbound("""{"type":"pong","ts":1733023000}""")
        assertEquals(TankProtocol.Pong(type = "pong", ts = 1733023000L), pong)
    }

    @Test
    fun `encodeMove and encodeSpeed handle NaN and Infinity safely`() {
        val moveNan = TankProtocol.encodeMove(Float.NaN, Float.POSITIVE_INFINITY)
        val moveObj = TankProtocol.json.parseToJsonElement(moveNan).jsonObject
        assertEquals(0.0f, moveObj["x"]?.jsonPrimitive?.content?.toFloat())
        assertEquals(0.0f, moveObj["y"]?.jsonPrimitive?.content?.toFloat())

        val speedNan = TankProtocol.encodeSpeed(Float.NaN)
        val speedObj = TankProtocol.json.parseToJsonElement(speedNan).jsonObject
        assertEquals(0.5f, speedObj["coeff"]?.jsonPrimitive?.content?.toFloat())
    }

    @Test
    fun `encodeBindCar and encodeUnbindCar produce valid commands`() {
        val bindObj = TankProtocol.json.parseToJsonElement(TankProtocol.encodeBindCar("a2", "phone-2")).jsonObject
        assertEquals("bind_car", bindObj["type"]?.jsonPrimitive?.content)
        assertEquals("A2", bindObj["car_id"]?.jsonPrimitive?.content)
        assertEquals("phone-2", bindObj["client_name"]?.jsonPrimitive?.content)

        val unbindObj = TankProtocol.json.parseToJsonElement(TankProtocol.encodeUnbindCar()).jsonObject
        assertEquals("unbind_car", unbindObj["type"]?.jsonPrimitive?.content)
    }

    @Test
    fun `decodeInbound handles unknown or malformed json safely`() {
        assertNull(TankProtocol.decodeInbound("not-json"))
        assertNull(TankProtocol.decodeInbound("""{"type":"unknown_msg"}"""))
        assertNull(TankProtocol.decodeInbound("""{"hello":"world"}"""))
    }

    @Test
    fun `decodeInbound parses Blue Cycle arena_state leaderboard and penalty`() {
        val raw = """
            {
              "type": "arena_state",
              "ts": 123.4,
              "protocol_version": 2,
              "match_state": "running",
              "remaining_s": 82.5,
              "scores": {"A": 2, "B": 4, "C": 6, "total": 12},
              "leaderboard": [{"car_id": "A1", "role": "player", "score": 12, "foam": 1, "bottle_cap": 1, "fishing_net": 1, "rank": 1}],
              "bound_car": "A1",
              "cars": {
                "A1": {"role": "player", "control_mode": "human", "joinable": false, "claimed_by": "phone-1", "online": true, "score": 6, "penalty_state": "PENALTY", "speed_cap": 0.0, "foam_count": 1, "bottle_cap_count": 1, "fishing_net_count": 1, "penalty_remaining_s": 2.2},
                "A3": {"role": "ai_safe", "control_mode": "ai", "joinable": true, "online": true}
              }
            }
        """.trimIndent()
        val msg = TankProtocol.decodeInbound(raw) as TankProtocol.ArenaState
        assertEquals("running", msg.matchState)
        assertEquals(82.5f, msg.remainingS)
        assertEquals(12, msg.scores.total)
        assertEquals("PENALTY", msg.cars["A1"]?.penaltyState)
        assertEquals("phone-1", msg.cars["A1"]?.claimedBy)
        assertEquals(false, msg.cars["A1"]?.canJoin)
        assertEquals(true, msg.cars["A3"]?.canJoin)
        assertEquals(true, msg.cars["A3"]?.aiDriven)
        assertEquals(1, msg.leaderboard.first().rank)
        assertEquals(2, msg.protocolVersion)
        assertEquals(1, msg.cars["A1"]?.foamCount)
        assertEquals(1, msg.cars["A1"]?.bottleCapCount)
        assertEquals(1, msg.cars["A1"]?.fishingNetCount)
        assertEquals(2.2f, msg.cars["A1"]?.penaltyRemainingS)
        assertEquals(1, msg.leaderboard.first().foam)
        assertEquals(1, msg.leaderboard.first().bottleCap)
        assertEquals(1, msg.leaderboard.first().fishingNet)
    }
}
