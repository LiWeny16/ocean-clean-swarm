package com.digua.sparkbotrc.ui

import com.digua.sparkbotrc.server.ArenaMapFrame
import com.digua.sparkbotrc.server.TankProtocol.ArenaCarPose
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.hypot

internal const val ARENA_WIDTH_M = 1.80f
internal const val ARENA_HEIGHT_M = 0.90f

private const val HOLD_MS = 650L
private const val FADE_MS = 500L
private const val ACQUIRE_MS = 160f
private const val INTERPOLATION_TAU_MS = 85f
private const val POSITION_DEADBAND_M = 0.005f
private const val HEADING_DEADBAND_DEG = 4f
private const val OUTLIER_BASE_M = 0.055f
private const val OUTLIER_SPEED_MPS = 0.9f

internal data class ArenaMapMarker(
    val pose: ArenaCarPose,
    val opacity: Float,
    val stale: Boolean,
    val online: Boolean,
    val penaltyState: String
)

/** Smooths the map display using local receipt time. The referee consumes the original poses. */
internal class ArenaMapPoseTracker {
    private class Track(first: ArenaCarPose, at: Long) {
        var start = first
        var target = first
        var lastMeasured = first
        var measuredAt = at
        var transitionAt = at
        var pending: ArenaCarPose? = null
        var pendingAt = at
        var fadeInFrom = 1f
        var fadeInAt = at
        var online = false
        var penaltyState = "NORMAL"

        fun drawPose(at: Long): ArenaCarPose {
            val elapsed = (at - transitionAt).coerceAtLeast(0L)
            val gain = if (elapsed >= 600) 1f else 1f - exp(-elapsed / INTERPOLATION_TAU_MS)
            return target.copy(
                x = start.x + (target.x - start.x) * gain,
                y = start.y + (target.y - start.y) * gain,
                yawDeg = wrapAngle(start.yawDeg + wrapAngle(target.yawDeg - start.yawDeg) * gain)
            )
        }

        fun opacity(at: Long): Float {
            val restore = ((at - fadeInAt) / ACQUIRE_MS).coerceIn(0f, 1f)
            val loss = ((at - measuredAt - HOLD_MS).toFloat() / FADE_MS).coerceIn(0f, 1f)
            return (fadeInFrom + (1f - fadeInFrom) * restore) * (1f - loss)
        }

        fun accept(observed: ArenaCarPose, at: Long) {
            val age = at - measuredAt
            val hidden = age >= HOLD_MS + FADE_MS
            val movedFar = distance(observed, lastMeasured) > plausibleDistance(age.coerceAtMost(HOLD_MS))
            if (movedFar && !hidden) {
                val candidate = pending
                val candidateAge = at - pendingAt
                if (candidate == null || candidateAge > HOLD_MS ||
                    distance(observed, candidate) > plausibleDistance(candidateAge)
                ) {
                    // A single false detection must not move the marker across the field.
                    pending = observed
                    pendingAt = at
                    return
                }
            }
            pending = null

            if (hidden || movedFar || age > HOLD_MS) {
                fadeInFrom = if (movedFar) 0f else opacity(at)
                fadeInAt = at
            }
            if (hidden || movedFar) {
                // When a relocation is confirmed, fade in there instead of drawing a false path.
                start = observed
                target = observed
                transitionAt = at
            } else {
                val positionChanged = distance(observed, target) >= POSITION_DEADBAND_M
                val headingChanged = abs(wrapAngle(observed.yawDeg - target.yawDeg)) >= HEADING_DEADBAND_DEG
                if (positionChanged || headingChanged) {
                    start = drawPose(at)
                    target = target.copy(
                        x = if (positionChanged) observed.x else target.x,
                        y = if (positionChanged) observed.y else target.y,
                        yawDeg = if (headingChanged) observed.yawDeg else target.yawDeg
                    )
                    transitionAt = at
                }
            }
            lastMeasured = observed
            measuredAt = at
        }
    }

    private val tracks = mutableMapOf<String, Track>()
    private var lastFrameAt = -1L

    fun update(frame: ArenaMapFrame) {
        val at = frame.receivedAtMs
        if (at <= lastFrameAt) return
        lastFrameAt = at
        for ((id, car) in frame.cars) {
            val pose = car.pose
            val valid = pose.visible && pose.x.isFinite() && pose.y.isFinite() && pose.yawDeg.isFinite()
            val track = tracks[id]
            if (valid) {
                if (track == null) tracks[id] = Track(pose, at) else track.accept(pose, at)
            }
            tracks[id]?.let {
                it.online = car.online
                it.penaltyState = car.penaltyState
            }
        }
    }

    fun hasLocation(id: String): Boolean = id in tracks

    fun marker(id: String, at: Long): ArenaMapMarker? {
        val track = tracks[id] ?: return null
        val age = at - track.measuredAt
        if (age >= HOLD_MS + FADE_MS) return null
        return ArenaMapMarker(track.drawPose(at), track.opacity(at), age > HOLD_MS, track.online, track.penaltyState)
    }

    fun drawsThrough(): Long? = tracks.values.maxOfOrNull { it.measuredAt + HOLD_MS + FADE_MS }

    private companion object {
        fun distance(a: ArenaCarPose, b: ArenaCarPose): Float = hypot(a.x - b.x, a.y - b.y)

        fun wrapAngle(degrees: Float): Float = ((degrees + 180f) % 360f + 360f) % 360f - 180f

        fun plausibleDistance(age: Long): Float = OUTLIER_BASE_M + OUTLIER_SPEED_MPS * (age / 1000f)
    }
}
