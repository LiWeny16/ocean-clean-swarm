package com.digua.sparkbotrc.server

/** Receipt time distinguishes fresh stationary fixes from a paused or interrupted stream. */
data class ArenaMapFrame(
    val cars: Map<String, TankProtocol.ArenaCarSnapshot>,
    val receivedAtMs: Long
)
