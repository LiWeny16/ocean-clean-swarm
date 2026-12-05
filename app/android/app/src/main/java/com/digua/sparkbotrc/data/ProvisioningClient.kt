package com.digua.sparkbotrc.data

import com.digua.sparkbotrc.server.TankProtocol
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets

sealed interface ProvisioningResult {
    data class Success(val message: String) : ProvisioningResult
    data class Failure(val error: String) : ProvisioningResult
}

/**
 * Submits Wi-Fi credentials directly to the ESP32-S3 softAP captive portal
 * at http://192.168.4.1/submit (esp-wifi-connect standard endpoint).
 */
class ProvisioningClient(
    private val portalUrl: String = DEFAULT_PORTAL_URL
) {
    @Serializable
    private data class SubmitPayload(
        val ssid: String,
        val password: String
    )

    suspend fun submitWifiCredentials(
        ssid: String,
        password: String
    ): ProvisioningResult = withContext(Dispatchers.IO) {
        if (ssid.isBlank()) {
            return@withContext ProvisioningResult.Failure("Wi-Fi SSID 不能为空")
        }
        if (ssid.toByteArray(StandardCharsets.UTF_8).size > 32) {
            return@withContext ProvisioningResult.Failure("Wi-Fi SSID 长度不能超过 32 字节")
        }

        var conn: HttpURLConnection? = null
        try {
            val url = URL(portalUrl)
            conn = (url.openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = 5000
                readTimeout = 25000
                doOutput = true
                setRequestProperty("Content-Type", "application/json; charset=UTF-8")
                setRequestProperty("Connection", "close")
            }

            val body = TankProtocol.json.encodeToString(SubmitPayload(ssid = ssid, password = password))
            OutputStreamWriter(conn.outputStream, StandardCharsets.UTF_8).use { writer ->
                writer.write(body)
                writer.flush()
            }

            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val responseText = stream?.bufferedReader(StandardCharsets.UTF_8)?.use { it.readText() }.orEmpty()

            if (code !in 200..299) {
                return@withContext ProvisioningResult.Failure(
                    "HTTP $code: ${responseText.ifBlank { "门户请求失败" }}"
                )
            }

            val parsed = runCatching { TankProtocol.json.parseToJsonElement(responseText).jsonObject }.getOrNull()
            val ok = parsed?.get("success")?.jsonPrimitive?.booleanOrNull
            val err = parsed?.get("error")?.jsonPrimitive?.content
            when (ok) {
                true -> {
                    triggerPortalExit()
                    ProvisioningResult.Success("配网门户已接收 Wi-Fi ($ssid)，已通知小车退出配网并连接…")
                }
                false -> ProvisioningResult.Failure(err ?: "门户返回配网失败")
                null -> ProvisioningResult.Success("请求已提交至 192.168.4.1")
            }
        } catch (e: Exception) {
            ProvisioningResult.Failure("无法连接 192.168.4.1（请确认手机已连接 Xiaozhi-xxxx 热点）: ${e.message ?: "连接失败"}")
        } finally {
            conn?.disconnect()
        }
    }

    private fun triggerPortalExit() {
        var exitConn: HttpURLConnection? = null
        runCatching {
            val exitUrl = URL(URL(portalUrl), "/exit")
            exitConn = (exitUrl.openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = 5000
                readTimeout = 5000
                doOutput = true
                setRequestProperty("Content-Type", "application/json; charset=UTF-8")
                setRequestProperty("Connection", "close")
            }
            OutputStreamWriter(exitConn!!.outputStream, StandardCharsets.UTF_8).use { writer ->
                writer.write("{}")
                writer.flush()
            }
            runCatching { exitConn!!.responseCode }
        }
        runCatching { exitConn?.disconnect() }
    }

    companion object {
        const val DEFAULT_PORTAL_URL = "http://192.168.4.1/submit"
    }
}
