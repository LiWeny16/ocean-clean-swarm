package com.digua.sparkbotrc.ui

import androidx.activity.ComponentActivity
import android.content.pm.ActivityInfo
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.digua.sparkbotrc.server.TankProtocol
import org.junit.Assert.*
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class PlayerControlScreenTest {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()
    private val input = mutableStateOf(0f to 0f)
    private val connected = mutableStateOf(true)
    private val snapshot = mutableStateOf(TankProtocol.ArenaCarSnapshot(online = true, score = 12,
        foamCount = 1, bottleCapCount = 1, fishingNetCount = 1))
    private val sent = mutableListOf<Pair<Float, Float>>()

    @Before fun landscape() {
        compose.activityRule.scenario.onActivity { it.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE }
        compose.waitForIdle()
    }

    private fun render() {
        compose.setContent {
            MaterialTheme {
                PlayerControlScreen("A1", "running", 90f, snapshot.value, connected.value, input.value,
                    onThrottle = { input.value = input.value.first to it; sent += input.value },
                    onSteer = { input.value = it to input.value.second; sent += input.value },
                    onStop = { input.value = 0f to 0f; sent += input.value },
                    onBack = {}, onSettings = {}, onAdmin = {})
            }
        }
        compose.waitForIdle()
    }

    private fun center(tag: String) = compose.onNodeWithTag(tag).fetchSemanticsNode().boundsInRoot.center
    private fun startThrottle() {
        val origin = center("throttle-control")
        compose.onRoot().performTouchInput {
            down(0, origin)
            moveTo(0, origin + Offset(0f, -80f))
        }
        compose.runOnIdle { assertTrue("Up must be forward", input.value.second > 0f) }
    }

    @Test fun twoPointers_releaseSteeringKeepsThrottle_releaseThrottleStopsBoth() {
        render()
        startThrottle()
        val right = center("steering-control")
        compose.onRoot().performTouchInput { down(1, right); moveTo(1, right + Offset(100f, 0f)) }
        compose.runOnIdle { assertTrue(input.value.first > 0f && input.value.second > 0f) }
        compose.onRoot().performTouchInput { up(1) }
        compose.runOnIdle { assertEquals(0f, input.value.first); assertTrue(input.value.second > 0f) }
        compose.onRoot().performTouchInput { down(1, right); moveTo(1, right - Offset(100f, 0f)) }
        compose.runOnIdle { assertTrue(input.value.first < 0f) }
        compose.onRoot().performTouchInput { up(0) }
        compose.runOnIdle { assertEquals(0f to 0f, input.value) }
        // The still-held steering finger cannot restart the car after the throttle was released.
        compose.onRoot().performTouchInput { moveTo(1, right + Offset(150f, 0f)) }
        compose.runOnIdle { assertEquals(0f to 0f, input.value) }
        compose.onRoot().performTouchInput { up(1) }
        compose.onNodeWithTag("throttle-control").assert(SemanticsMatcher.expectValue(androidx.compose.ui.semantics.SemanticsProperties.StateDescription, "已回中"))
    }

    @Test fun startButtonFollowsTheFirstBoardedCaptain() {
        val lobby = mutableStateOf(TankProtocol.PlayerLobby(2, 4, "A2"))
        var starts = 0
        compose.setContent {
            MaterialTheme {
                PlayerControlScreen("A1", "idle", 100f, snapshot.value, true, input.value,
                    onThrottle = {}, onSteer = {}, onStop = {}, onBack = {}, onSettings = {},
                    onAdmin = {}, lobby = lobby.value, onStart = { starts++ })
            }
        }
        compose.onNodeWithText("已登船 2/4 人").assertIsDisplayed()
        compose.onNodeWithText("等待 A2 船长开赛").assertIsDisplayed()
        compose.onNodeWithTag("player-start").assertDoesNotExist()
        compose.runOnIdle { lobby.value = TankProtocol.PlayerLobby(1, 4, "A1") }
        compose.onNodeWithText("已登船 1/4 人").assertIsDisplayed()
        compose.onNodeWithTag("player-start").assertIsEnabled().performClick()
        compose.runOnIdle { assertEquals(1, starts) }
    }

    @Test fun reverseAndCancelReturnToNeutral() {
        render()
        val origin = center("throttle-control")
        compose.onRoot().performTouchInput { down(0, origin); moveTo(0, origin + Offset(0f, 100f)) }
        compose.runOnIdle { assertTrue(input.value.second < 0f) }
        compose.onRoot().performTouchInput { cancel() }
        compose.runOnIdle { assertEquals(0f to 0f, input.value) }
    }

    @Test fun penaltyCancelsGestureAndDoesNotResumeHeldInput() {
        render()
        startThrottle()
        compose.runOnIdle { snapshot.value = snapshot.value.copy(penaltyState = "PENALTY", locked = true, penaltyRemainingS = 3f) }
        compose.onNodeWithTag("throttle-control").assertIsNotEnabled()
        compose.onNodeWithText("第 1 次警告 · 罚停 3 秒").assertIsDisplayed()
        compose.runOnIdle { assertEquals(0f to 0f, input.value) }
        compose.runOnIdle { snapshot.value = snapshot.value.copy(penaltyState = "RECOVERY", locked = false) }
        compose.onNodeWithTag("throttle-control").assertIsEnabled()
        compose.onRoot().performTouchInput { moveBy(0, Offset(0f, -10f)); up(0) }
        compose.runOnIdle { assertEquals(0f to 0f, input.value) }
        compose.onNodeWithText("请驶离危险区域 · 半速行驶 · 暂不可得分").assertIsDisplayed()
    }

    @Test fun disconnectionLocksBothControlsAndClearsMotion() {
        render()
        startThrottle()
        compose.runOnIdle { connected.value = false }
        compose.onNodeWithTag("throttle-control").assertIsNotEnabled()
        compose.onNodeWithTag("steering-control").assertIsNotEnabled()
        compose.runOnIdle { assertEquals(0f to 0f, input.value) }
        compose.onRoot().performTouchInput { up(0) }
    }

    @Test fun backgroundStopsAndResumingDoesNotRestart() {
        render()
        startThrottle()
        compose.activityRule.scenario.moveToState(Lifecycle.State.CREATED)
        assertEquals(0f to 0f, input.value)
        compose.activityRule.scenario.moveToState(Lifecycle.State.RESUMED)
        compose.waitForIdle()
        compose.runOnIdle { assertEquals(0f to 0f, input.value) }
        compose.onRoot().performTouchInput { cancel() }
    }

    @Test fun railEndTapDoesNotStartAndPlayerHudHasNoAdminControls() {
        render()
        compose.onNodeWithTag("steering-control").performTouchInput { click(Offset(width - 2f, height / 2f)) }
        compose.runOnIdle { assertTrue(sent.none { it.first != 0f || it.second != 0f }) }
        compose.onNodeWithText("蓝色循环 · A1").assertIsDisplayed()
        compose.onNodeWithText("12 分").assertIsDisplayed()
        compose.onNodeWithText("泡沫 1   ·   瓶盖 1   ·   鱼网 1").assertIsDisplayed()
        compose.onNodeWithText("90 秒").assertIsDisplayed()
        compose.onNodeWithTag("control-hint").assertHeightIsAtLeast(18.dp)
        listOf("急停", "复位", "排行榜", "管理入口 · PIN 验证").forEach { compose.onNodeWithText(it).assertDoesNotExist() }
    }

    @Test fun openingMenuStopsHeldMotion() {
        render()
        startThrottle()
        compose.onNodeWithContentDescription("菜单")
            .performSemanticsAction(androidx.compose.ui.semantics.SemanticsActions.OnClick) { it() }
        compose.runOnIdle { assertEquals(0f to 0f, input.value) }
        compose.onNodeWithText("连接设置").assertIsDisplayed()
        compose.onNodeWithTag("player-screen").performTouchInput { cancel() }
    }
}
