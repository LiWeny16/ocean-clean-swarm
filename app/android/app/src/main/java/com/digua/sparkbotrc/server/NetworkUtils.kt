package com.digua.sparkbotrc.server

import java.net.Inet4Address
import java.net.NetworkInterface

enum class InterfaceKind(val label: String) {
    HOTSPOT("热点"),
    WIFI("Wi-Fi"),
    OTHER("其他")
}

data class LocalIpInfo(
    val interfaceName: String,
    val ipAddress: String,
    val kind: InterfaceKind
)

/**
 * Pure JVM network utility enumerating non-loopback IPv4 addresses for display in UI.
 */
object NetworkUtils {
    fun getLocalIpv4Addresses(): List<LocalIpInfo> {
        val result = mutableListOf<LocalIpInfo>()
        val interfaces = runCatching { NetworkInterface.getNetworkInterfaces() }.getOrNull()
            ?: return emptyList()

        while (interfaces.hasMoreElements()) {
            val nif = interfaces.nextElement()
            val up = runCatching { nif.isUp && !nif.isLoopback }.getOrDefault(false)
            if (!up) continue

            val addrs = nif.inetAddresses
            while (addrs.hasMoreElements()) {
                val addr = addrs.nextElement()
                if (addr is Inet4Address && !addr.isLoopbackAddress && !addr.isLinkLocalAddress) {
                    val hostIp = addr.hostAddress ?: continue
                    result += LocalIpInfo(
                        interfaceName = nif.name ?: "unknown",
                        ipAddress = hostIp,
                        kind = classifyInterface(nif.name.orEmpty(), hostIp)
                    )
                }
            }
        }

        return result.sortedWith(compareBy({ it.kind.ordinal }, { it.interfaceName }, { it.ipAddress }))
    }

    private fun classifyInterface(name: String, ip: String): InterfaceKind {
        val lower = name.lowercase()
        return when {
            lower.startsWith("ap") ||
                lower.contains("softap") ||
                lower.contains("swlan") ||
                lower.startsWith("rndis") ||
                lower == "wlan1" ||
                ip.startsWith("192.168.43.") ||
                ip.startsWith("192.168.137.") -> InterfaceKind.HOTSPOT

            lower.startsWith("wlan") || lower.startsWith("eth") || lower.startsWith("en") ->
                InterfaceKind.WIFI

            else -> InterfaceKind.OTHER
        }
    }
}
