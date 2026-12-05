#pragma once

#include <lvgl.h>

#include "digua_face_timelines.h"

class DiguaFace {
public:
    DiguaFace(lv_obj_t* parent, int viewport_pixels);
    ~DiguaFace();

    void SetEmotion(const char* emotion);
    void SetVisible(bool visible);

private:
    using Pose = std::array<float, digua_face::kPoseSize>;

    static void OnDraw(lv_event_t* event);
    static void OnFrame(lv_timer_t* timer);
    void Draw(lv_layer_t* layer) const;
    void Render(uint64_t now_ms);
    int Scale(float value) const;

    lv_obj_t* parent_;
    lv_obj_t* drawing_;
    lv_timer_t* timer_;
    float scale_;
    const digua_face::Expression* expression_ = &digua_face::kExpressions[0];
    uint64_t started_ms_;
    Pose displayed_{};
    Pose from_{};
    lv_color_t displayed_color_ = lv_color_hex(digua_face::kRed);
    lv_color_t from_color_ = displayed_color_;
};
