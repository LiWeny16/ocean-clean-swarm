package com.digua.sparkbotrc.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.hypot

class VirtualJoystickMathTest {

    @Test
    fun `center and inside deadzone map to zero`() {
        val center = VirtualJoystickMath.computeVector(0f, 0f, 100f, 0.15f)
        assertEquals(0f, center.x, 0.0001f)
        assertEquals(0f, center.y, 0.0001f)

        val inside = VirtualJoystickMath.computeVector(10f, -5f, 100f, 0.15f)
        assertEquals(0f, inside.x, 0.0001f)
        assertEquals(0f, inside.y, 0.0001f)
    }

    @Test
    fun `dragging up emits positive forward y and dragging right emits positive x`() {
        val forward = VirtualJoystickMath.computeVector(0f, -100f, 100f, 0.12f)
        assertEquals(0f, forward.x, 0.0001f)
        assertEquals(1.0f, forward.y, 0.0001f)

        val right = VirtualJoystickMath.computeVector(100f, 0f, 100f, 0.12f)
        assertEquals(1.0f, right.x, 0.0001f)
        assertEquals(0f, right.y, 0.0001f)

        val backwardLeft = VirtualJoystickMath.computeVector(-100f, 0f, 100f, 0.12f)
        assertEquals(-1.0f, backwardLeft.x, 0.0001f)
    }

    @Test
    fun `diagonal drag beyond outer circle clamps magnitude to 1`() {
        val vec = VirtualJoystickMath.computeVector(300f, -300f, 100f, 0.12f)
        val mag = hypot(vec.x.toDouble(), vec.y.toDouble())
        assertTrue("Magnitude $mag should be <= 1.02", mag <= 1.02)
        assertTrue(vec.x > 0.65f && vec.y > 0.65f)
        assertTrue(hypot(vec.thumbOffsetX.toDouble(), vec.thumbOffsetY.toDouble()) <= 100.01)
    }

    @Test
    fun `zero maxRadius returns zero safely`() {
        val vec = VirtualJoystickMath.computeVector(50f, 50f, 0f)
        assertEquals(0f, vec.x, 0.0001f)
        assertEquals(0f, vec.y, 0.0001f)
    }

    @Test
    fun `NaN and infinite inputs return zero vector safely`() {
        val nanVec = VirtualJoystickMath.computeVector(Float.NaN, Float.NEGATIVE_INFINITY, 100f)
        assertEquals(0f, nanVec.x, 0.0001f)
        assertEquals(0f, nanVec.y, 0.0001f)
        assertEquals(0f, nanVec.thumbOffsetX, 0.0001f)
        assertEquals(0f, nanVec.thumbOffsetY, 0.0001f)
    }

    @Test
    fun `axis locked modes isolate vertical throttle and horizontal steering`() {
        val throttle = VirtualJoystickMath.computeVector(80f, -100f, 100f, 0.12f, JoystickAxisMode.VERTICAL_ONLY)
        assertEquals(0f, throttle.x, 0.0001f)
        assertEquals(1.0f, throttle.y, 0.0001f)
        assertEquals(0f, throttle.thumbOffsetX, 0.0001f)

        val steer = VirtualJoystickMath.computeVector(100f, -80f, 100f, 0.12f, JoystickAxisMode.HORIZONTAL_ONLY)
        assertEquals(1.0f, steer.x, 0.0001f)
        assertEquals(0f, steer.y, 0.0001f)
        assertEquals(0f, steer.thumbOffsetY, 0.0001f)
    }

    @Test
    fun `differential mixer normalizes forward plus steering cleanly`() {
        assertEquals(100 to 100, VirtualJoystickMath.computeDifferentialTracks(0f, 1f, 1.0f))
        assertEquals(-100 to 100, VirtualJoystickMath.computeDifferentialTracks(-1f, 0f, 1.0f))
        assertEquals(100 to -100, VirtualJoystickMath.computeDifferentialTracks(1f, 0f, 1.0f))
        assertEquals(75 to 0, VirtualJoystickMath.computeDifferentialTracks(1f, 1f, 0.75f))
    }
}
