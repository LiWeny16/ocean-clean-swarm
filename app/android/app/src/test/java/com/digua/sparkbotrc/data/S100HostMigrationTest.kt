package com.digua.sparkbotrc.data

import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.mutablePreferencesOf
import androidx.datastore.preferences.core.stringPreferencesKey
import com.digua.sparkbotrc.server.TankProtocol
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class S100HostMigrationTest {
    private val hubHost = stringPreferencesKey("hub_host")
    private val targetHost = stringPreferencesKey("target_server_host")
    private val hubPort = intPreferencesKey("hub_port")
    private val migration = SettingsRepository.S100HostMigration

    @Test
    fun movesBothSavedS100HostsOnce() = runBlocking {
        val previous = mutablePreferencesOf(
            hubHost to " 192.168.1.221 ",
            targetHost to "192.168.1.221",
            hubPort to 8765
        )

        assertTrue(migration.shouldMigrate(previous))
        val updated = migration.migrate(previous)
        assertEquals(TankProtocol.DEFAULT_RDK_HUB_HOST, updated[hubHost])
        assertEquals(TankProtocol.DEFAULT_RDK_HUB_HOST, updated[targetHost])
        assertEquals(8765, updated[hubPort])
        assertFalse(migration.shouldMigrate(updated))
    }

    @Test
    fun preservesCustomServerAndPort() = runBlocking {
        val previous = mutablePreferencesOf(
            hubHost to "rdk-test.local",
            targetHost to "192.168.1.50",
            hubPort to 18765
        )

        val updated = migration.migrate(previous)
        assertEquals(previous[hubHost], updated[hubHost])
        assertEquals(previous[targetHost], updated[targetHost])
        assertEquals(previous[hubPort], updated[hubPort])
    }
}
