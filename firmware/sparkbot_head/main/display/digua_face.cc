#include "digua_face.h"

#include <esp_timer.h>

#include <algorithm>
#include <cmath>
#include <iterator>

namespace {

using namespace digua_face;

uint64_t NowMs() {
    return esp_timer_get_time() / 1000;
}

float Ease(float progress) {
    constexpr auto steps = std::size(kEase) - 1;
    const float index = std::clamp(progress, 0.0f, 1.0f) * steps;
    const size_t lower = std::min(static_cast<size_t>(index), steps - 1);
    return std::lerp(float(kEase[lower]), float(kEase[lower + 1]), index - lower) / kEase[steps];
}

const Expression* FindExpression(const char* emotion) {
    if (emotion != nullptr) {
        for (const auto& expression : kExpressions) {
            if (expression.name == emotion) return &expression;
        }
    }
    return &kExpressions[0];
}

}  // namespace

DiguaFace::DiguaFace(lv_obj_t* parent, int viewport_pixels)
    : parent_(parent), drawing_(lv_obj_create(parent)),
      scale_(static_cast<float>(viewport_pixels) / kViewport), started_ms_(NowMs()) {
    lv_obj_remove_style_all(drawing_);
    lv_obj_remove_flag(drawing_, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_remove_flag(drawing_, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_size(drawing_, Scale(kPaintBounds[2] - kPaintBounds[0]),
                    Scale(kPaintBounds[3] - kPaintBounds[1]));
    lv_obj_align(drawing_, LV_ALIGN_CENTER,
                 Scale((kPaintBounds[0] + kPaintBounds[2] - kViewport) / 2.0f),
                 Scale((kPaintBounds[1] + kPaintBounds[3] - kViewport) / 2.0f));
    lv_obj_add_event_cb(drawing_, OnDraw, LV_EVENT_DRAW_MAIN, this);

    std::copy(expression_->frames[0].pose.begin(), expression_->frames[0].pose.end(), displayed_.begin());
    from_ = displayed_;
    timer_ = lv_timer_create(OnFrame, LV_DEF_REFR_PERIOD, this);
}

DiguaFace::~DiguaFace() {
    if (timer_ != nullptr) lv_timer_delete(timer_);
    lv_obj_delete(drawing_);
}

void DiguaFace::SetEmotion(const char* emotion) {
    const auto* next = FindExpression(emotion);
    // Repeated messages keep the phase and do not interrupt a blink.
    if (expression_ == next) return;

    expression_ = next;
    started_ms_ = NowMs();
    from_ = displayed_;
    from_color_ = displayed_color_;
    if (timer_ == nullptr) Render(started_ms_ + kTransitionMs);
}

void DiguaFace::SetVisible(bool visible) {
    const bool currently_visible = !lv_obj_has_flag(drawing_, LV_OBJ_FLAG_HIDDEN);
    if (visible == currently_visible) return;

    if (visible) {
        from_ = displayed_;
        from_color_ = displayed_color_;
        started_ms_ = NowMs();
        lv_obj_remove_flag(drawing_, LV_OBJ_FLAG_HIDDEN);
        if (timer_ != nullptr) lv_timer_resume(timer_);
    } else {
        lv_obj_add_flag(drawing_, LV_OBJ_FLAG_HIDDEN);
        if (timer_ != nullptr) lv_timer_pause(timer_);
    }
}

int DiguaFace::Scale(float value) const {
    return static_cast<int>(std::lround(value * scale_));
}

void DiguaFace::Render(uint64_t now_ms) {
    const uint64_t elapsed = now_ms - started_ms_;
    const auto* frames = expression_->frames;
    const auto time = elapsed % frames[expression_->count - 1].time_ms;
    size_t next = 1;
    while (frames[next].time_ms <= time) ++next;
    const auto& first = frames[next - 1];
    const auto& last = frames[next];
    const float progress = Ease(static_cast<float>(time - first.time_ms) / (last.time_ms - first.time_ms));
    const float blend = elapsed < kTransitionMs ? Ease(static_cast<float>(elapsed) / kTransitionMs) : 1.0f;

    bool changed = false;
    for (size_t i = 0; i < displayed_.size(); ++i) {
        const float target = std::lerp(float(first.pose[i]), float(last.pose[i]), progress);
        const float value = std::lerp(from_[i], target, blend);
        if (i < 12) {
            const int origin = kPaintBounds[i % 2];
            changed |= Scale(value - origin) != Scale(displayed_[i] - origin);
        } else {
            changed |= std::lround(2.55f * value) != std::lround(2.55f * displayed_[i]);
        }
        displayed_[i] = value;
    }
    if (changed) lv_obj_invalidate(drawing_);

    const auto color = lv_color_mix(lv_color_hex(expression_->color), from_color_, std::lround(255 * blend));
    if (!lv_color_eq(displayed_color_, color)) {
        displayed_color_ = color;
        lv_obj_set_style_bg_color(parent_, color, 0);
    }
}

void DiguaFace::Draw(lv_layer_t* layer) const {
    lv_area_t area;
    lv_obj_get_coords(drawing_, &area);
    const auto stroke = [&](const auto* points, size_t count, int width, lv_opa_t opacity) {
        if (opacity == LV_OPA_TRANSP) return;

        lv_draw_line_dsc_t line;
        lv_draw_line_dsc_init(&line);
        line.width = Scale(width);
        line.color = lv_color_white();
        line.opa = opacity;
        line.round_start = true;
        line.round_end = true;
        for (size_t i = 0; i + 1 < count; ++i) {
            const size_t p = i * 2;
            line.p1 = {area.x1 + Scale(points[p] - kPaintBounds[0]),
                       area.y1 + Scale(points[p + 1] - kPaintBounds[1])};
            line.p2 = {area.x1 + Scale(points[p + 2] - kPaintBounds[0]),
                       area.y1 + Scale(points[p + 3] - kPaintBounds[1])};
            lv_draw_line(layer, &line);
        }
    };

    stroke(displayed_.data(), 3, kEyeStroke, LV_OPA_COVER);
    stroke(displayed_.data() + 6, 3, kEyeStroke, LV_OPA_COVER);
    for (size_t i = 0; i < std::size(kAccents); ++i) {
        const auto& accent = kAccents[i];
        stroke(accent.points, accent.count, accent.stroke, std::lround(displayed_[12 + i] * 2.55f));
    }
}

void DiguaFace::OnDraw(lv_event_t* event) {
    const auto* face = static_cast<DiguaFace*>(lv_event_get_user_data(event));
    face->Draw(lv_event_get_layer(event));
}

void DiguaFace::OnFrame(lv_timer_t* timer) {
    auto* face = static_cast<DiguaFace*>(lv_timer_get_user_data(timer));
    face->Render(NowMs());
}
