#include "tank_remote_client.h"

#include "application.h"
#include "assets/lang_config.h"
#include "board.h"
#include "display.h"
#include "settings.h"
#include "system_info.h"

#include <arpa/inet.h>
#include <cJSON.h>
#include <cerrno>
#include <cstring>
#include <esp_app_desc.h>
#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_netif.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <esp_wifi.h>
#include <lwip/sockets.h>
#include <network_interface.h>
#include <ssid_manager.h>
#include <web_socket.h>
#include <wifi_manager.h>

namespace {

constexpr const char* TAG = "TankRemote";
constexpr int kDiscoverPort = 8766;
constexpr int kDiscoverTimeoutMs = 1500;
constexpr int kDefaultWsPort = 8765;
constexpr const char* kDefaultMasterHost = "192.168.1.221";
constexpr const char* kDiscoverPayload = "SPARKBOT_DISCOVER";
constexpr EventBits_t kEventDisconnectedBit = BIT0;
constexpr EventBits_t kEventRebootBit = BIT1;

} // namespace

TankRemoteClient& TankRemoteClient::GetInstance() {
    static TankRemoteClient instance;
    return instance;
}

TankRemoteClient::TankRemoteClient() {
    event_group_ = xEventGroupCreate();
}

TankRemoteClient::~TankRemoteClient() {
    if (event_group_ != nullptr) {
        vEventGroupDelete(event_group_);
        event_group_ = nullptr;
    }
}

void TankRemoteClient::Start() {
    bool expected = false;
    if (!started_.compare_exchange_strong(expected, true)) {
        return;
    }

    BaseType_t rc = xTaskCreate([](void* arg) {
        static_cast<TankRemoteClient*>(arg)->TaskLoop();
        vTaskDelete(nullptr);
    }, "tank_remote", 6144, this, 4, &task_handle_);

    if (rc != pdPASS) {
        ESP_LOGE(TAG, "Failed to create tank_remote task");
        started_.store(false);
        task_handle_ = nullptr;
    }
}

void TankRemoteClient::TaskLoop() {
    ESP_LOGI(TAG, "TankRemoteClient task started");
    int backoff_ms = 2000;

    while (true) {
        if (reboot_requested_.load()) {
            Board::GetInstance().ControlChassisMotion(0.0f, 0.0f);
            vTaskDelay(pdMS_TO_TICKS(500));
            esp_restart();
        }

        auto& wifi = WifiManager::GetInstance();
        if (!wifi.IsConnected()) {
            backoff_ms = 2000;
            vTaskDelay(pdMS_TO_TICKS(500));
            continue;
        }

        std::string server_host = kDefaultMasterHost;
        int server_port = kDefaultWsPort;
        {
            Settings settings("tank_ctrl", false);
            std::string saved_host = settings.GetString("server_host", kDefaultMasterHost);
            if (!saved_host.empty()) {
                server_host = saved_host;
            }
            int saved_port = settings.GetInt("server_port", kDefaultWsPort);
            if (saved_port > 0 && saved_port <= 65535) {
                server_port = saved_port;
            }
            car_id_ = settings.GetString("car_id", "");
        }

        bool session_ran = false;

        if (server_host != "auto") {
            ESP_LOGI(TAG, "Connecting to configured host %s:%d", server_host.c_str(), server_port);
            session_ran = RunWebSocketSession(server_host, server_port);
        }

        if (!session_ran && !reboot_requested_.load() && wifi.IsConnected()) {
            std::string discovered_host;
            int discovered_port = server_port;
            if (DiscoverViaUdp(kDiscoverPort, discovered_host, discovered_port)) {
                ESP_LOGI(TAG, "Discovered server %s:%d via UDP", discovered_host.c_str(), discovered_port);
                session_ran = RunWebSocketSession(discovered_host, discovered_port);
            } else {
                std::string gw_ip;
                if (GetGatewayIp(gw_ip)) {
                    ESP_LOGI(TAG, "No UDP discover reply, trying gateway %s:%d", gw_ip.c_str(), server_port);
                    session_ran = RunWebSocketSession(gw_ip, server_port);
                }
            }
        }

        if (reboot_requested_.load()) {
            Board::GetInstance().ControlChassisMotion(0.0f, 0.0f);
            vTaskDelay(pdMS_TO_TICKS(500));
            esp_restart();
        }

        if (session_ran) {
            backoff_ms = 2000;
        }

        xEventGroupWaitBits(event_group_, kEventRebootBit, pdTRUE, pdFALSE, pdMS_TO_TICKS(backoff_ms));
        backoff_ms = 5000;
    }
}

bool TankRemoteClient::DiscoverViaUdp(int discover_port, std::string& out_host, int& out_ws_port) {
    int sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (sock < 0) {
        ESP_LOGE(TAG, "Failed to create UDP discovery socket: errno=%d", errno);
        return false;
    }

    int broadcast_enable = 1;
    setsockopt(sock, SOL_SOCKET, SO_BROADCAST, &broadcast_enable, sizeof(broadcast_enable));

    struct sockaddr_in local_addr{};
    local_addr.sin_family = AF_INET;
    local_addr.sin_port = htons(0);
    local_addr.sin_addr.s_addr = htonl(INADDR_ANY);
    if (bind(sock, reinterpret_cast<struct sockaddr*>(&local_addr), sizeof(local_addr)) < 0) {
        ESP_LOGW(TAG, "UDP bind failed: errno=%d", errno);
    }

    struct sockaddr_in bcast_addr{};
    bcast_addr.sin_family = AF_INET;
    bcast_addr.sin_port = htons(discover_port);
    bcast_addr.sin_addr.s_addr = htonl(INADDR_BROADCAST);
    sendto(sock, kDiscoverPayload, strlen(kDiscoverPayload), 0,
           reinterpret_cast<struct sockaddr*>(&bcast_addr), sizeof(bcast_addr));

    // Also send to subnet broadcast if STA netif IP info is available
    esp_netif_t* netif = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
    esp_netif_ip_info_t ip_info{};
    if (netif != nullptr && esp_netif_get_ip_info(netif, &ip_info) == ESP_OK) {
        if (ip_info.ip.addr != 0 && ip_info.netmask.addr != 0) {
            uint32_t subnet_bcast = (ip_info.ip.addr & ip_info.netmask.addr) | (~ip_info.netmask.addr);
            if (subnet_bcast != 0xFFFFFFFF && subnet_bcast != 0) {
                struct sockaddr_in subnet_addr{};
                subnet_addr.sin_family = AF_INET;
                subnet_addr.sin_port = htons(discover_port);
                subnet_addr.sin_addr.s_addr = subnet_bcast;
                sendto(sock, kDiscoverPayload, strlen(kDiscoverPayload), 0,
                       reinterpret_cast<struct sockaddr*>(&subnet_addr), sizeof(subnet_addr));
            }
        }
    }

    int64_t deadline_us = esp_timer_get_time() + static_cast<int64_t>(kDiscoverTimeoutMs) * 1000LL;
    while (true) {
        int64_t remaining_us = deadline_us - esp_timer_get_time();
        if (remaining_us <= 0) {
            break;
        }

        struct timeval tv{};
        tv.tv_sec = static_cast<time_t>(remaining_us / 1000000LL);
        tv.tv_usec = static_cast<suseconds_t>(remaining_us % 1000000LL);
        setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));

        char buf[256];
        struct sockaddr_in src_addr{};
        socklen_t src_len = sizeof(src_addr);
        int len = recvfrom(sock, buf, sizeof(buf) - 1, 0,
                           reinterpret_cast<struct sockaddr*>(&src_addr), &src_len);
        if (len <= 0) {
            break;
        }

        buf[len] = '\0';
        cJSON* root = cJSON_Parse(buf);
        if (root == nullptr) {
            continue;
        }

        auto type_item = cJSON_GetObjectItem(root, "type");
        if (cJSON_IsString(type_item) && type_item->valuestring != nullptr &&
            strcmp(type_item->valuestring, "discover_ack") == 0) {
            char ip_buf[INET_ADDRSTRLEN] = {};
            if (inet_ntop(AF_INET, &src_addr.sin_addr, ip_buf, sizeof(ip_buf)) != nullptr && ip_buf[0] != '\0') {
                out_host = ip_buf;
                auto port_item = cJSON_GetObjectItem(root, "ws_port");
                if (cJSON_IsNumber(port_item) && port_item->valueint > 0 && port_item->valueint <= 65535) {
                    out_ws_port = port_item->valueint;
                }
                cJSON_Delete(root);
                close(sock);
                return true;
            }
        }
        cJSON_Delete(root);
    }

    close(sock);
    return false;
}

bool TankRemoteClient::GetGatewayIp(std::string& out_gw_ip) {
    esp_netif_t* netif = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
    if (netif == nullptr) {
        return false;
    }

    esp_netif_ip_info_t ip_info{};
    if (esp_netif_get_ip_info(netif, &ip_info) != ESP_OK || ip_info.gw.addr == 0) {
        return false;
    }

    char gw_str[INET_ADDRSTRLEN] = {};
    esp_ip4addr_ntoa(&ip_info.gw, gw_str, sizeof(gw_str));
    if (gw_str[0] == '\0') {
        return false;
    }

    out_gw_ip = gw_str;
    return true;
}

bool TankRemoteClient::RunWebSocketSession(const std::string& host, int port) {
    auto network = Board::GetInstance().GetNetwork();
    if (network == nullptr) {
        ESP_LOGE(TAG, "NetworkInterface is null");
        return false;
    }

    {
        std::lock_guard<std::mutex> lock(ws_send_mutex_);
        ws_ = network->CreateWebSocket(1);
        connected_.store(false);
    }

    if (!ws_) {
        ESP_LOGE(TAG, "CreateWebSocket failed");
        return false;
    }

    xEventGroupClearBits(event_group_, kEventDisconnectedBit);

    ws_->OnConnected([this]() {
        connected_.store(true);
    });

    ws_->OnData([this](const char* data, size_t len, bool binary) {
        if (!binary && data != nullptr && len > 0) {
            HandleIncomingText(data, len);
        }
    });

    ws_->OnDisconnected([this]() {
        ESP_LOGW(TAG, "WebSocket disconnected");
        connected_.store(false);
        Board::GetInstance().ControlChassisMotion(0.0f, 0.0f);
        if (event_group_ != nullptr) {
            xEventGroupSetBits(event_group_, kEventDisconnectedBit);
        }
    });

    ws_->OnError([this](const NetworkError& error) {
        ESP_LOGW(TAG, "WebSocket error: %s", error.ToString().c_str());
        connected_.store(false);
        Board::GetInstance().ControlChassisMotion(0.0f, 0.0f);
        if (event_group_ != nullptr) {
            xEventGroupSetBits(event_group_, kEventDisconnectedBit);
        }
    });

    std::string uri = "ws://" + host + ":" + std::to_string(port) + "/ws";
    ESP_LOGI(TAG, "Connecting to %s", uri.c_str());
    auto connect_res = ws_->Connect(uri.c_str());
    if (!connect_res) {
        ESP_LOGW(TAG, "Failed to connect to %s: %s", uri.c_str(), connect_res.error().ToString().c_str());
        connected_.store(false);
        Board::GetInstance().ControlChassisMotion(0.0f, 0.0f);
        std::unique_ptr<WebSocket> old_ws;
        {
            std::lock_guard<std::mutex> lock(ws_send_mutex_);
            old_ws = std::move(ws_);
        }
        old_ws.reset();
        return false;
    }

    connected_.store(true);
    // Disable Wi-Fi modem power-save sleep during active RC control so UDP/TCP packets do not stall on DTIM beacons.
    esp_wifi_set_ps(WIFI_PS_NONE);
    ESP_LOGI(TAG, "Connected to %s (WIFI_PS_NONE enabled)", uri.c_str());
    ApplyDisplayFeedback(
        "cool",
        car_id_.empty() ? "HUB ONLINE" : (car_id_ + " · READY"),
        car_id_.empty() ? "Connected to RDK Hub" : ("Car " + car_id_ + " Ready"),
        "",
        ""
    );
    SendTelemetry();

    while (connected_.load() && !reboot_requested_.load() && WifiManager::GetInstance().IsConnected()) {
        EventBits_t bits = xEventGroupWaitBits(
            event_group_,
            kEventDisconnectedBit | kEventRebootBit,
            pdTRUE,
            pdFALSE,
            pdMS_TO_TICKS(1000)
        );
        if (bits & kEventRebootBit) {
            break;
        }
        if (bits & kEventDisconnectedBit) {
            break;
        }
        if (!connected_.load() || !ws_->IsConnected() || !WifiManager::GetInstance().IsConnected()) {
            break;
        }
        SendTelemetry();
    }

    connected_.store(false);
    esp_wifi_set_ps(WIFI_PS_MIN_MODEM);
    Board::GetInstance().ControlChassisMotion(0.0f, 0.0f);
    ApplyDisplayFeedback("sleepy", "HUB OFFLINE", "Reconnecting...", "", "");

    if (ws_) {
        ws_->Close();
    }

    std::unique_ptr<WebSocket> old_ws;
    {
        std::lock_guard<std::mutex> lock(ws_send_mutex_);
        old_ws = std::move(ws_);
    }
    old_ws.reset();
    return true;
}

void TankRemoteClient::HandleIncomingText(const char* data, size_t len) {
    std::string payload(data, len);
    cJSON* root = cJSON_Parse(payload.c_str());
    if (root == nullptr) {
        ESP_LOGW(TAG, "Failed to parse JSON frame");
        return;
    }

    auto type_item = cJSON_GetObjectItem(root, "type");
    if (!cJSON_IsString(type_item) || type_item->valuestring == nullptr) {
        cJSON_Delete(root);
        return;
    }

    const char* type = type_item->valuestring;
    auto& board = Board::GetInstance();

    if (strcmp(type, "move") == 0) {
        auto x_item = cJSON_GetObjectItem(root, "x");
        auto y_item = cJSON_GetObjectItem(root, "y");
        float x = cJSON_IsNumber(x_item) ? static_cast<float>(x_item->valuedouble) : 0.0f;
        float y = cJSON_IsNumber(y_item) ? static_cast<float>(y_item->valuedouble) : 0.0f;
        board.ControlChassisMotion(x, y);
    } else if (strcmp(type, "dance") == 0) {
        board.ControlChassisDance();
    } else if (strcmp(type, "shake") == 0) {
        board.ControlChassisShake();
        auto emo_item = cJSON_GetObjectItem(root, "emotion");
        auto status_item = cJSON_GetObjectItem(root, "status");
        auto msg_item = cJSON_GetObjectItem(root, "message");
        auto notify_item = cJSON_GetObjectItem(root, "notify");
        auto sound_item = cJSON_GetObjectItem(root, "sound");
        std::string emo = (cJSON_IsString(emo_item) && emo_item->valuestring) ? emo_item->valuestring : "loving";
        std::string st = (cJSON_IsString(status_item) && status_item->valuestring)
            ? status_item->valuestring
            : (car_id_.empty() ? "SELECTED" : (car_id_ + " · SELECTED"));
        std::string msg = (cJSON_IsString(msg_item) && msg_item->valuestring) ? msg_item->valuestring : "";
        std::string ntf = (cJSON_IsString(notify_item) && notify_item->valuestring) ? notify_item->valuestring : "";
        std::string snd = (cJSON_IsString(sound_item) && sound_item->valuestring) ? sound_item->valuestring : "popup";
        ApplyDisplayFeedback(emo, st, msg, ntf, snd);
    } else if (strcmp(type, "emotion") == 0) {
        auto emo_item = cJSON_GetObjectItem(root, "emotion");
        auto status_item = cJSON_GetObjectItem(root, "status");
        auto msg_item = cJSON_GetObjectItem(root, "message");
        auto notify_item = cJSON_GetObjectItem(root, "notify");
        auto sound_item = cJSON_GetObjectItem(root, "sound");
        std::string emo = (cJSON_IsString(emo_item) && emo_item->valuestring) ? emo_item->valuestring : "";
        std::string st = (cJSON_IsString(status_item) && status_item->valuestring) ? status_item->valuestring : "";
        std::string msg = (cJSON_IsString(msg_item) && msg_item->valuestring) ? msg_item->valuestring : "";
        std::string ntf = (cJSON_IsString(notify_item) && notify_item->valuestring) ? notify_item->valuestring : "";
        std::string snd = (cJSON_IsString(sound_item) && sound_item->valuestring) ? sound_item->valuestring : "";
        ApplyDisplayFeedback(emo, st, msg, ntf, snd);
    } else if (strcmp(type, "light") == 0) {
        auto mode_item = cJSON_GetObjectItem(root, "mode");
        if (cJSON_IsNumber(mode_item)) {
            board.ControlChassisLight(mode_item->valueint);
        }
    } else if (strcmp(type, "speed") == 0) {
        auto coeff_item = cJSON_GetObjectItem(root, "coeff");
        if (cJSON_IsNumber(coeff_item)) {
            board.ControlChassisSpeed(static_cast<float>(coeff_item->valuedouble));
        }
    } else if (strcmp(type, "motor_config") == 0) {
        auto left_item = cJSON_GetObjectItem(root, "left_invert");
        auto right_item = cJSON_GetObjectItem(root, "right_invert");
        auto swap_item = cJSON_GetObjectItem(root, "swap_lr");
        bool left_invert = cJSON_IsBool(left_item) && cJSON_IsTrue(left_item);
        bool right_invert = cJSON_IsBool(right_item) ? cJSON_IsTrue(right_item) : true;
        bool swap_lr = cJSON_IsBool(swap_item) && cJSON_IsTrue(swap_item);
        board.ControlChassisMotorConfig(left_invert, right_invert, swap_lr);

        cJSON* ack = cJSON_CreateObject();
        cJSON_AddStringToObject(ack, "type", "config_ack");
        cJSON_AddBoolToObject(ack, "ok", true);
        char msg_buf[32];
        snprintf(msg_buf, sizeof(msg_buf), "motor_cfg=%d", board.GetChassisMotorConfigMask());
        cJSON_AddStringToObject(ack, "message", msg_buf);
        char* ack_str = cJSON_PrintUnformatted(ack);
        if (ack_str != nullptr) {
            SendJsonString(ack_str);
            cJSON_free(ack_str);
        }
        cJSON_Delete(ack);
        SendTelemetry();
    } else if (strcmp(type, "ping") == 0) {
        cJSON* pong = cJSON_CreateObject();
        cJSON_AddStringToObject(pong, "type", "pong");
        auto ts_item = cJSON_GetObjectItem(root, "ts");
        if (cJSON_IsNumber(ts_item)) {
            cJSON_AddNumberToObject(pong, "ts", ts_item->valuedouble);
        } else if (cJSON_IsString(ts_item) && ts_item->valuestring != nullptr) {
            cJSON_AddStringToObject(pong, "ts", ts_item->valuestring);
        }
        char* pong_str = cJSON_PrintUnformatted(pong);
        if (pong_str != nullptr) {
            SendJsonString(pong_str);
            cJSON_free(pong_str);
        }
        cJSON_Delete(pong);
    } else if (strcmp(type, "set_car_id") == 0) {
        auto id_item = cJSON_GetObjectItem(root, "car_id");
        if (cJSON_IsString(id_item) && id_item->valuestring != nullptr && id_item->valuestring[0] != '\0') {
            car_id_ = id_item->valuestring;
            Settings settings("tank_ctrl", true);
            settings.SetString("car_id", car_id_);
            ESP_LOGI(TAG, "Saved car_id: %s", car_id_.c_str());
            ApplyDisplayFeedback("happy", car_id_ + " · READY", "Assigned " + car_id_, "", "");

            cJSON* ack = cJSON_CreateObject();
            cJSON_AddStringToObject(ack, "type", "config_ack");
            cJSON_AddBoolToObject(ack, "ok", true);
            cJSON_AddStringToObject(ack, "message", car_id_.c_str());
            char* ack_str = cJSON_PrintUnformatted(ack);
            if (ack_str != nullptr) {
                SendJsonString(ack_str);
                cJSON_free(ack_str);
            }
            cJSON_Delete(ack);
            SendTelemetry();
        }
    } else if (strcmp(type, "set_wifi") == 0) {
        auto ssid_item = cJSON_GetObjectItem(root, "ssid");
        auto pass_item = cJSON_GetObjectItem(root, "password");
        auto host_item = cJSON_GetObjectItem(root, "server_host");
        auto port_item = cJSON_GetObjectItem(root, "server_port");
        auto car_id_item = cJSON_GetObjectItem(root, "car_id");
        auto reboot_item = cJSON_GetObjectItem(root, "reboot");

        if (cJSON_IsString(ssid_item) && ssid_item->valuestring != nullptr && ssid_item->valuestring[0] != '\0') {
            std::string ssid = ssid_item->valuestring;
            std::string password = (cJSON_IsString(pass_item) && pass_item->valuestring != nullptr)
                ? pass_item->valuestring : "";
            auto& ssid_mgr = SsidManager::GetInstance();
            ssid_mgr.AddSsid(ssid, password);
            const auto& list = ssid_mgr.GetSsidList();
            for (size_t i = 0; i < list.size(); ++i) {
                if (list[i].ssid == ssid) {
                    if (i > 0) {
                        ssid_mgr.SetDefaultSsid(static_cast<int>(i));
                    }
                    break;
                }
            }
            ESP_LOGI(TAG, "Saved Wi-Fi SSID: %s", ssid.c_str());
        }

        bool has_host = cJSON_IsString(host_item) && host_item->valuestring != nullptr && host_item->valuestring[0] != '\0';
        bool has_port = cJSON_IsNumber(port_item) && port_item->valueint > 0 && port_item->valueint <= 65535;
        bool has_car_id = cJSON_IsString(car_id_item) && car_id_item->valuestring != nullptr && car_id_item->valuestring[0] != '\0';
        if (has_host || has_port || has_car_id) {
            Settings settings("tank_ctrl", true);
            if (has_host) {
                settings.SetString("server_host", host_item->valuestring);
            }
            if (has_port) {
                settings.SetInt("server_port", port_item->valueint);
            }
            if (has_car_id) {
                car_id_ = car_id_item->valuestring;
                settings.SetString("car_id", car_id_);
            }
            ESP_LOGI(TAG, "Saved tank_ctrl server config");
        }

        cJSON* ack = cJSON_CreateObject();
        cJSON_AddStringToObject(ack, "type", "config_ack");
        cJSON_AddBoolToObject(ack, "ok", true);
        cJSON_AddStringToObject(ack, "message", "saved");
        char* ack_str = cJSON_PrintUnformatted(ack);
        if (ack_str != nullptr) {
            SendJsonString(ack_str);
            cJSON_free(ack_str);
        }
        cJSON_Delete(ack);

        if (cJSON_IsBool(reboot_item) && cJSON_IsTrue(reboot_item)) {
            ESP_LOGI(TAG, "Reboot requested via set_wifi");
            reboot_requested_.store(true);
            if (event_group_ != nullptr) {
                xEventGroupSetBits(event_group_, kEventRebootBit);
            }
        }
    } else {
        ESP_LOGD(TAG, "Ignored message type: %s", type);
    }

    cJSON_Delete(root);
}

void TankRemoteClient::ApplyDisplayFeedback(const std::string& emotion, const std::string& status,
                                            const std::string& message, const std::string& notify,
                                            const std::string& sound) {
    Application::GetInstance().Schedule([emotion, status, message, notify, sound]() {
        auto* display = Board::GetInstance().GetDisplay();
        if (display != nullptr) {
            if (!emotion.empty()) {
                display->SetEmotion(emotion.c_str());
            }
            if (!status.empty()) {
                display->SetStatus(status.c_str());
            }
            if (!message.empty()) {
                display->SetChatMessage("system", message.c_str());
            }
            if (!notify.empty()) {
                display->ShowNotification(notify.c_str());
            }
        }
        if (sound == "popup") {
            Application::GetInstance().PlaySound(Lang::Sounds::OGG_POPUP);
        } else if (sound == "success") {
            Application::GetInstance().PlaySound(Lang::Sounds::OGG_SUCCESS);
        } else if (sound == "vibration") {
            Application::GetInstance().PlaySound(Lang::Sounds::OGG_VIBRATION);
        }
    });
}

bool TankRemoteClient::SendJsonString(const std::string& json_str) {
    std::lock_guard<std::mutex> lock(ws_send_mutex_);
    if (!connected_.load() || !ws_ || !ws_->IsConnected()) {
        return false;
    }
    return ws_->Send(json_str);
}

void TankRemoteClient::SendTelemetry() {
    auto& board = Board::GetInstance();
    auto& wifi = WifiManager::GetInstance();
    const auto* app_desc = esp_app_get_description();

    int battery_pct = -1;
    bool charging = false;
    bool discharging = false;
    bool chassis_online = board.IsChassisOnline();
    if (chassis_online) {
        if (!board.GetBatteryLevel(battery_pct, charging, discharging)) {
            battery_pct = -1;
            charging = false;
        }
    }

    cJSON* root = cJSON_CreateObject();
    cJSON_AddStringToObject(root, "type", "telemetry");
    cJSON_AddStringToObject(root, "version", app_desc ? app_desc->version : "");
    cJSON_AddStringToObject(root, "board", BOARD_NAME);
    cJSON_AddStringToObject(root, "car_id", car_id_.c_str());
    cJSON_AddStringToObject(root, "mac", SystemInfo::GetMacAddress().c_str());
    cJSON_AddStringToObject(root, "ssid", wifi.GetSsid().c_str());
    cJSON_AddNumberToObject(root, "rssi", wifi.GetRssi());
    cJSON_AddStringToObject(root, "ip", wifi.GetIpAddress().c_str());
    cJSON_AddNumberToObject(root, "free_sram", static_cast<double>(heap_caps_get_free_size(MALLOC_CAP_INTERNAL)));
    cJSON_AddNumberToObject(root, "battery_pct", battery_pct);
    cJSON_AddBoolToObject(root, "charging", charging);
    cJSON_AddBoolToObject(root, "chassis_online", chassis_online);
    cJSON_AddNumberToObject(root, "light_mode", board.GetChassisLightMode());
    cJSON_AddNumberToObject(root, "motor_cfg", board.GetChassisMotorConfigMask());
    cJSON_AddNumberToObject(root, "uptime_s", static_cast<double>(esp_timer_get_time() / 1000000LL));

    char* json_str = cJSON_PrintUnformatted(root);
    if (json_str != nullptr) {
        SendJsonString(json_str);
        cJSON_free(json_str);
    }
    cJSON_Delete(root);
}
