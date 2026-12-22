#pragma once
// A title too long for its box slides across once and back, then rests with its "…".
// Each label sits alone in a clipping box; at rest it fills the box in DOTS mode.
#include <map>
#include <string>
#include "lvgl.h"
#include "esphome/core/log.h"

static void mq_x(void *o, int32_t v) { lv_obj_set_x((lv_obj_t *) o, v); }

static void mq_settle(lv_obj_t *l) {
  lv_obj_set_x(l, 0);
  lv_obj_set_width(l, lv_pct(100));
  lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
}

static void mq_rest(lv_obj_t *l) {
  lv_anim_delete(l, mq_x);
  mq_settle(l);
}

static void mq_done(lv_anim_t *a) { mq_settle((lv_obj_t *) a->var); }

static void mq_run(lv_obj_t *l) {
  mq_rest(l);
  lv_obj_t *box = lv_obj_get_parent(l);
  lv_obj_update_layout(box);
  int32_t room = lv_obj_get_content_width(box);
  lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_CLIP);
  lv_obj_set_width(l, LV_SIZE_CONTENT);
  lv_obj_update_layout(box);
  int32_t over = lv_obj_get_width(l) - room;
  ESP_LOGD("marquee", "%d px over", (int) over);
  if (over <= 0) { mq_settle(l); return; }
  lv_anim_t a;
  lv_anim_init(&a);
  lv_anim_set_var(&a, l);
  lv_anim_set_exec_cb(&a, mq_x);
  lv_anim_set_values(&a, 0, -over);
  lv_anim_set_path_cb(&a, lv_anim_path_ease_in_out);
  lv_anim_set_duration(&a, 600 + over * 1000 / 50);         // out at about 50 px a second
  lv_anim_set_reverse_delay(&a, 1800);                      // a moment on the end
  lv_anim_set_reverse_duration(&a, 400 + over * 1000 / 120);  // and back more briskly
  lv_anim_set_completed_cb(&a, mq_done);
  lv_anim_start(&a);
}

// Set the text only when it changes, so a poll doesn't cut a slide short. Compared with
// our own copy: in DOTS mode LVGL writes the "…" into the label's text itself.
static bool mq_set(lv_obj_t *l, const char *t) {
  static std::map<lv_obj_t *, std::string> shown;
  std::string &was = shown[l];
  if (was == t) return false;
  was = t;
  mq_rest(l);
  lv_label_set_text(l, t);
  return true;
}
