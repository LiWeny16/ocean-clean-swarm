#ifndef TANK_REMOTE_CLIENT_H
#define TANK_REMOTE_CLIENT_H

#include <atomic>
#include <cstddef>
#include <memory>
#include <mutex>
#include <string>

#include <freertos/FreeRTOS.h>
#include <freertos/event_groups.h>
#include <freertos/task.h>

class WebSocket;

class TankRemoteClient {
public:
    static TankRemoteClient& GetInstance();

    void Start();
    bool IsConnected() const { return connected_.load(); }

private:
    TankRemoteClient();
    ~TankRemoteClient();

    TankRemoteClient(const TankRemoteClient&) = delete;
    TankRemoteClient& operator=(const TankRemoteClient&) = delete;

    void TaskLoop();
    bool DiscoverViaUdp(int discover_port, std::string& out_host, int& out_ws_port);
    bool GetGatewayIp(std::string& out_gw_ip);
    bool RunWebSocketSession(const std::string& host, int port);

    void HandleIncomingText(const char* data, size_t len);
    void ApplyDisplayFeedback(const std::string& emotion, const std::string& status,
                              const std::string& message, const std::string& notify,
                              const std::string& sound);
    bool SendJsonString(const std::string& json_str);
    void SendTelemetry();

    TaskHandle_t task_handle_ = nullptr;
    EventGroupHandle_t event_group_ = nullptr;
    std::unique_ptr<WebSocket> ws_;
    std::mutex ws_send_mutex_;
    std::atomic<bool> started_{false};
    std::atomic<bool> connected_{false};
    std::atomic<bool> reboot_requested_{false};
    std::string car_id_;
};

#endif // TANK_REMOTE_CLIENT_H
