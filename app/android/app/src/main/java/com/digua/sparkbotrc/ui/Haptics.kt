package com.digua.sparkbotrc.ui

import android.content.Context
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager

/**
 * Tactile game feedback helper for Digua Boat selection, helm engagement, and whirlpool penalties.
 */
object GameHaptics {

    @Suppress("DEPRECATION")
    private fun vibrator(context: Context): Vibrator? {
        return runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val mgr = context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager
                mgr?.defaultVibrator
            } else {
                context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
            }
        }.getOrNull()
    }

    @Suppress("DEPRECATION")
    private fun playWaveform(context: Context, timings: LongArray, amplitudes: IntArray) {
        val vib = vibrator(context) ?: return
        if (!vib.hasVibrator()) return
        runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                vib.vibrate(VibrationEffect.createWaveform(timings, amplitudes, -1))
            } else {
                vib.vibrate(timings, -1)
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun playOneShot(context: Context, ms: Long, amplitude: Int) {
        val vib = vibrator(context) ?: return
        if (!vib.hasVibrator()) return
        runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                vib.vibrate(VibrationEffect.createOneShot(ms, amplitude.coerceIn(1, 255)))
            } else {
                vib.vibrate(ms)
            }
        }
    }

    /** Crisp pulse when tapping/previewing a Digua Boat in the island dock (paired with physical shake). */
    fun tapShipCard(context: Context) {
        playWaveform(context, longArrayOf(0, 28, 36, 32), intArrayOf(0, 175, 0, 220))
    }

    /** Engine-ignition double-thump when boarding a boat into the Helm Cockpit. */
    fun boardShip(context: Context) {
        playWaveform(context, longArrayOf(0, 42, 48, 75), intArrayOf(0, 200, 0, 255))
    }

    /** Soft tick when engaging throttle or switching speed gears. */
    fun helmTick(context: Context) {
        playOneShot(context, 16L, 95)
    }

    /** Tactile bounce when triggering boat shake, dance, or dog reaction. */
    fun actionPulse(context: Context) {
        playOneShot(context, 38L, 195)
    }

    /** Strong warning double-buzz on E-STOP anchor drop or whirlpool penalty hit. */
    fun penaltyAlert(context: Context) {
        playWaveform(context, longArrayOf(0, 110, 65, 140), intArrayOf(0, 255, 0, 255))
    }

    fun recycleSuccess(context: Context) {
        playWaveform(context, longArrayOf(0, 30, 45, 65), intArrayOf(0, 140, 0, 215))
    }
}
