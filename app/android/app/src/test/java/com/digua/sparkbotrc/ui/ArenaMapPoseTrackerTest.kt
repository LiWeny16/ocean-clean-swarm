package com.digua.sparkbotrc.ui

import com.digua.sparkbotrc.server.ArenaMapFrame
import com.digua.sparkbotrc.server.TankProtocol.ArenaCarPose
import com.digua.sparkbotrc.server.TankProtocol.ArenaCarSnapshot
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs

class ArenaMapPoseTrackerTest {
    @Test
    fun shortLossHoldsLastPositionIncludingTheLongGapMeasuredOnA4() {
        val tracker = ArenaMapPoseTracker()
        tracker.update(frame(100, pose(1.09f, 0.47f, 81f)))
        tracker.update(frame(260, ArenaCarPose()))
        tracker.update(frame(455, ArenaCarPose()))

        val holding = tracker.marker("A4", 632)!!
        assertEquals(1.09f, holding.pose.x, 0.0001f)
        assertEquals(0.47f, holding.pose.y, 0.0001f)
        assertEquals(81f, holding.pose.yawDeg, 0.0001f)
        assertEquals(1f, holding.opacity, 0f)
        assertFalse(holding.stale)
        assertNull(tracker.marker("A3", 632))

        tracker.update(frame(633, pose(1.091f, 0.471f, 82f)))
        assertEquals(holding.pose, tracker.marker("A4", 640)!!.pose)
    }

    @Test
    fun aLongLossFadesWhereTheCarWasSeenAndReacquiresAtTheMeasuredPosition() {
        val tracker = ArenaMapPoseTracker()
        tracker.update(frame(100, pose(0.5f, 0.5f, -30f)))
        tracker.update(frame(800, ArenaCarPose()))
        val fading = tracker.marker("A4", 1000)!!
        assertTrue(fading.stale)
        assertTrue(fading.opacity > 0f && fading.opacity < 1f)
        assertEquals(0.5f, fading.pose.x, 0f)
        assertNull(tracker.marker("A4", 1250))

        tracker.update(frame(1400, pose(1.2f, 0.2f, 30f)))
        val reacquired = tracker.marker("A4", 1560)!!
        assertEquals(1.2f, reacquired.pose.x, 0f)
        assertEquals(0.2f, reacquired.pose.y, 0f)
        assertEquals(1f, reacquired.opacity, 0f)
        assertFalse(reacquired.stale)
    }

    @Test
    fun movingCarInterpolatesAndHeadingTakesShortestPathAcrossWraparound() {
        val tracker = ArenaMapPoseTracker()
        tracker.update(frame(100, pose(0.4f, 0.35f, 176f)))
        tracker.update(frame(250, pose(0.46f, 0.35f, -176f)))
        val midway = tracker.marker("A4", 310)!!.pose
        assertTrue(midway.x > 0.4f && midway.x < 0.46f)
        assertTrue(abs(midway.yawDeg) > 176f)
        assertEquals(0.46f, tracker.marker("A4", 860)!!.pose.x, 0.001f)
    }

    @Test
    fun oneLargeOutlierCannotMoveTheMarkerAndRepeatedStationaryFixKeepsItFresh() {
        val tracker = ArenaMapPoseTracker()
        val parked = pose(0.4f, 0.35f, 15f)
        tracker.update(frame(100, parked))
        tracker.update(frame(240, pose(1.5f, 0.7f, 50f)))
        assertEquals(parked, tracker.marker("A4", 300)!!.pose)
        tracker.update(frame(360, parked))
        tracker.update(frame(530, parked))
        tracker.update(frame(510, pose(0.52f, 0.35f, 15f)))
        val last = tracker.marker("A4", 1100)
        assertNotNull(last)
        assertEquals(parked, last!!.pose)
        assertEquals(1f, last.opacity, 0f)
    }

    private fun pose(x: Float, y: Float, yaw: Float) = ArenaCarPose(x, y, yaw, visible = true)

    private fun frame(at: Long, pose: ArenaCarPose) = ArenaMapFrame(
        mapOf("A4" to ArenaCarSnapshot(online = true, pose = pose)),
        at
    )
}
