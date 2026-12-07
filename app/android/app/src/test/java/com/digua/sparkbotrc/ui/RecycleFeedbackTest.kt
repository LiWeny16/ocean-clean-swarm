package com.digua.sparkbotrc.ui

import com.digua.sparkbotrc.server.TankProtocol
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class RecycleFeedbackTest {
    @Test fun confirmedAwardAppearsOnlyAfterTheBoundCarsScoreIncreases() {
        val empty = TankProtocol.ArenaCarSnapshot()
        val award = TankProtocol.RecycleAward("T4", "bottle_cap", "B_bot", 4)
        val scored = empty.copy(score = 4, recycleAwards = listOf(award))
        assertNull(recycleCaption(null, scored))
        assertNull(recycleCaption(scored, scored))
        assertNull(recycleCaption(scored, empty))
        assertEquals("瓶盖 → B 区  +4分", recycleCaption(empty, scored))
    }
}
