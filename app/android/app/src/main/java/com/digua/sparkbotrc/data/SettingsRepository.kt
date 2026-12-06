package com.digua.sparkbotrc.data

import android.content.Context
import androidx.datastore.core.DataMigration
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.digua.sparkbotrc.server.TankProtocol
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

private val Context.dataStore: DataStore<Preferences> by preferencesDataStore(
    name = "sparkbot_rc_settings",
    produceMigrations = { listOf(SettingsRepository.S100HostMigration) }
)

data class AppSettings(
    val hubMode: Boolean = true,
    val hubHost: String = TankProtocol.DEFAULT_RDK_HUB_HOST,
    val hubPort: Int = TankProtocol.DEFAULT_WS_PORT,
    val selectedCarId: String = "A1",
    val listenPort: Int = TankProtocol.DEFAULT_WS_PORT,
    val serverAutoStart: Boolean = false,
    val targetServerHost: String = TankProtocol.DEFAULT_RDK_HUB_HOST,
    val targetServerPort: Int = TankProtocol.DEFAULT_WS_PORT,
    val savedSsid: String = "OpenNet-2.4G",
    val savedPassword: String = "454888395",
    val leftMotorInvert: Boolean = false,
    val rightMotorInvert: Boolean = true,
    val swapLeftRight: Boolean = false
)

class SettingsRepository(private val context: Context) {
    private object Keys {
        val HUB_MODE = booleanPreferencesKey("hub_mode")
        val HUB_HOST = stringPreferencesKey("hub_host")
        val HUB_PORT = intPreferencesKey("hub_port")
        val SELECTED_CAR_ID = stringPreferencesKey("selected_car_id")
        val LISTEN_PORT = intPreferencesKey("listen_port")
        val SERVER_AUTO_START = booleanPreferencesKey("server_auto_start")
        val TARGET_SERVER_HOST = stringPreferencesKey("target_server_host")
        val TARGET_SERVER_PORT = intPreferencesKey("target_server_port")
        val S100_HOST_MIGRATED = booleanPreferencesKey("s100_host_migrated")
        val SAVED_SSID = stringPreferencesKey("saved_ssid")
        val SAVED_PASSWORD = stringPreferencesKey("saved_password")
        val LEFT_MOTOR_INVERT = booleanPreferencesKey("left_motor_invert")
        val RIGHT_MOTOR_INVERT = booleanPreferencesKey("right_motor_invert")
        val SWAP_LEFT_RIGHT = booleanPreferencesKey("swap_left_right")
    }

    internal object S100HostMigration : DataMigration<Preferences> {
        private const val OLD_S100_HOST = "192.168.1.221"

        override suspend fun shouldMigrate(currentData: Preferences): Boolean =
            currentData[Keys.S100_HOST_MIGRATED] != true

        override suspend fun migrate(currentData: Preferences): Preferences =
            currentData.toMutablePreferences().apply {
                for (key in listOf(Keys.HUB_HOST, Keys.TARGET_SERVER_HOST)) {
                    if (this[key]?.trim() == OLD_S100_HOST) {
                        this[key] = TankProtocol.DEFAULT_RDK_HUB_HOST
                    }
                }
                this[Keys.S100_HOST_MIGRATED] = true
            }

        override suspend fun cleanUp() = Unit
    }

    val settingsFlow: Flow<AppSettings> = context.dataStore.data.map { prefs ->
        AppSettings(
            hubMode = prefs[Keys.HUB_MODE] ?: true,
            hubHost = prefs[Keys.HUB_HOST] ?: TankProtocol.DEFAULT_RDK_HUB_HOST,
            hubPort = prefs[Keys.HUB_PORT] ?: TankProtocol.DEFAULT_WS_PORT,
            selectedCarId = prefs[Keys.SELECTED_CAR_ID] ?: "A1",
            listenPort = prefs[Keys.LISTEN_PORT] ?: TankProtocol.DEFAULT_WS_PORT,
            serverAutoStart = prefs[Keys.SERVER_AUTO_START] ?: false,
            targetServerHost = prefs[Keys.TARGET_SERVER_HOST] ?: TankProtocol.DEFAULT_RDK_HUB_HOST,
            targetServerPort = prefs[Keys.TARGET_SERVER_PORT] ?: TankProtocol.DEFAULT_WS_PORT,
            savedSsid = prefs[Keys.SAVED_SSID] ?: "OpenNet-2.4G",
            savedPassword = prefs[Keys.SAVED_PASSWORD] ?: "454888395",
            leftMotorInvert = prefs[Keys.LEFT_MOTOR_INVERT] ?: false,
            rightMotorInvert = prefs[Keys.RIGHT_MOTOR_INVERT] ?: true,
            swapLeftRight = prefs[Keys.SWAP_LEFT_RIGHT] ?: false
        )
    }

    suspend fun updateHubSettings(hubMode: Boolean, hubHost: String, hubPort: Int, selectedCarId: String) {
        context.dataStore.edit { prefs ->
            prefs[Keys.HUB_MODE] = hubMode
            prefs[Keys.HUB_HOST] = hubHost.trim().ifEmpty { TankProtocol.DEFAULT_RDK_HUB_HOST }
            prefs[Keys.HUB_PORT] = hubPort.coerceIn(1, 65535)
            prefs[Keys.SELECTED_CAR_ID] = selectedCarId.trim().uppercase().ifEmpty { "A1" }
        }
    }

    suspend fun updateSelectedCarId(carId: String) {
        context.dataStore.edit { prefs ->
            prefs[Keys.SELECTED_CAR_ID] = carId.trim().uppercase().ifEmpty { "A1" }
        }
    }

    suspend fun updateServerSettings(listenPort: Int, serverAutoStart: Boolean) {
        val normalizedPort = listenPort.coerceIn(1024, 65535)
        context.dataStore.edit { prefs ->
            prefs[Keys.LISTEN_PORT] = normalizedPort
            prefs[Keys.SERVER_AUTO_START] = serverAutoStart
        }
    }

    suspend fun updateTargetAndWifi(
        targetServerHost: String,
        targetServerPort: Int,
        savedSsid: String,
        savedPassword: String
    ) {
        context.dataStore.edit { prefs ->
            prefs[Keys.TARGET_SERVER_HOST] = targetServerHost.trim().ifEmpty { TankProtocol.DEFAULT_RDK_HUB_HOST }
            prefs[Keys.TARGET_SERVER_PORT] = targetServerPort.coerceIn(1, 65535)
            prefs[Keys.SAVED_SSID] = savedSsid
            prefs[Keys.SAVED_PASSWORD] = savedPassword
        }
    }

    suspend fun updateMotorCalibration(
        leftMotorInvert: Boolean,
        rightMotorInvert: Boolean,
        swapLeftRight: Boolean
    ) {
        context.dataStore.edit { prefs ->
            prefs[Keys.LEFT_MOTOR_INVERT] = leftMotorInvert
            prefs[Keys.RIGHT_MOTOR_INVERT] = rightMotorInvert
            prefs[Keys.SWAP_LEFT_RIGHT] = swapLeftRight
        }
    }
}
