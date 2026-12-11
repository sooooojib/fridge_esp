// ================= SCREENS FOR THE AI REVIEW + PENDING LIST (instrument-panel style) =================
// Logic and saving are in review.ino. Colours, fonts and helpers come from tft_ui.ino.

bool unitListOpen = false;
uint32_t lastWaitSec = 0xFFFFFFFF, lastTickSec = 0xFFFFFFFF;

bool uiUnitListOpen() { return unitListOpen; }

void btnBox(int x, int y, int w, int h, const char* txt, const GFXfont* f, uint16_t col, bool filled, uint16_t outline) {
  if (filled) tft.fillRect(x, y, w, h, col);
  else { tft.fillRect(x, y, w, h, C_BG); tft.drawRect(x, y, w, h, outline); tft.drawRect(x + 1, y + 1, w - 2, h - 2, outline); }
  int16_t bx, by; uint16_t bw, bh;
  tft.setFont(f); tft.getTextBounds(txt, 0, 0, &bx, &by, &bw, &bh);
  textAt(txt, x + (w - bw) / 2 - bx, y + (h - bh) / 2 - by, f, filled ? C_BG : col);
}

// ---------- waiting for the AI ----------
void uiShowAiWait(bool input) {
  if (!uiReady) return;
  uiScreen = SCR_AIWAIT;
  lastWaitSec = 0xFFFFFFFF;
  tft.fillScreen(C_BG);
  drawTopBar(input ? "PUT FOOD IN" : "TAKE FOOD OUT", input ? C_GREEN : C_AMBER);
  drawGauge(160, 80, 30, 6, 0.35f, C_GREEN);
  for (int i = -1; i <= 1; i++) tft.fillCircle(160 + i * 10, 80, 3, C_FG);
  textCenter("AI IS CHECKING YOUR FOOD", 160, 146, &BC_B32, C_FG);
  // steps: photo sent (done) -> AI checking (now) -> save (next)
  const char* steps[3] = {"PHOTO SENT", "AI CHECKING", input ? "SAVE" : "REMOVE"};
  uint16_t cols[3] = {C_GREEN, C_AMBER, C_DIM};
  int total = 0;
  for (int i = 0; i < 3; i++) total += 16 + textWidth(steps[i], &BC_SB16) + (i < 2 ? 22 : 0);
  int x = 160 - total / 2;
  for (int i = 0; i < 3; i++) {
    if (i == 0) tft.fillCircle(x + 5, 172, 5, cols[i]);
    else { tft.drawCircle(x + 5, 172, 5, cols[i]); tft.drawCircle(x + 5, 172, 4, cols[i]); if (i == 1) tft.fillCircle(x + 5, 172, 2, cols[i]); }
    textAt(steps[i], x + 16, 178, &BC_SB16, cols[i]);
    x += 16 + textWidth(steps[i], &BC_SB16) + 22;
  }
}

void uiAiWaitTick(uint32_t secs) {
  if (!uiReady || uiScreen != SCR_AIWAIT || secs == lastWaitSec) return;
  lastWaitSec = secs;
  tft.fillRect(0, 200, 320, 30, C_BG);
  char s[48];
  snprintf(s, sizeof(s), "Waiting %lu s  (usually 5 to 10 s)", (unsigned long)secs);
  textCenter(s, 160, 220, &BC_M16, C_DIM);
}

// ---------- shared top bar with the auto-save countdown ----------
void uiReviewTick() {
  if (!uiReady || uiScreen != SCR_REVIEW || unitListOpen) return;
  uint32_t left = reviewSecondsLeft();
  uint32_t key = rv.autoSave ? left : 999;
  if (key == lastTickSec) return;
  lastTickSec = key;
  tft.fillRect(topTitleEnd + 4, 0, 288 - topTitleEnd - 4, 24, C_BG);
  char s[24];
  if (rv.autoSave) snprintf(s, sizeof(s), "SAVES IN %lu S", (unsigned long)left);
  else strcpy(s, rv.isInput ? "TAP SAVE" : "PICK ONE");
  textRight(s, 288, 17, &BC_M16, C_AMBER);
  int w = rv.autoSave ? (int)(320L * left / (AUTOSAVE_MS / 1000)) : 0;
  tft.fillRect(0, 25, w, 3, C_AMBER);
  tft.fillRect(w, 25, 320 - w, 3, C_TRACK);
}

// ---------- put food in: edit ----------
void drawEditHeader() {
  tft.fillRect(0, 30, 320, 72, C_BG);
  char cat[24], conf[24], nm[48];
  upperCopy(cat, rv.category, sizeof(cat));
  char catA[24]; copyAscii(catA, sizeof(catA), cat);
  textRight(catA, 312, 50, &BC_M16, C_DIM);
  int rightW = textWidth(catA, &BC_M16);
  if (rv.confidence >= 0) {
    snprintf(conf, sizeof(conf), "AI %d%% SURE", rv.confidence);
    textRight(conf, 312, 66, &BC_M13, C_DIM);
    rightW = max(rightW, textWidth(conf, &BC_M13));
  }
  char up[56]; upperCopy(up, rv.name, sizeof(up));
  copyAscii(nm, sizeof(nm), up);
  if (!nm[0]) strcpy(nm, "FOOD");
  fitText(nm, 304 - rightW - 12, &BC_B32);
  textAt(nm, 8, 62, &BC_B32, C_FG);
  if (rv.freshness >= 0) {
    textAt("FRESHNESS", 8, 94, &BC_M13, C_DIM);
    uint16_t col = rv.freshness >= 60 ? C_GREEN : (rv.freshness >= 30 ? C_AMBER : C_RED);
    tft.fillRect(70, 86, 200, 8, C_TRACK);
    tft.fillRect(70, 86, 200 * constrain(rv.freshness, 0, 100) / 100, 8, col);
    char p[8]; snprintf(p, sizeof(p), "%d%%", rv.freshness);
    textRight(p, 312, 95, &BC_SB16, col);
  }
}

void drawExpRow() {
  static const char* DAYS[7] = {"SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"};
  static const char* MON[12] = {"JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"};
  tft.fillRect(0, 104, 320, 42, C_BG);
  textAt("EXPIRES", 8, 130, &BC_M16, C_DIM);
  int left = (int)(rv.expDay - todayLocalDay());
  char d[20];
  if (left < 0) snprintf(d, sizeof(d), left == -1 ? "1 DAY AGO" : "%d DAYS AGO", -left);
  else if (left == 0) strcpy(d, "TODAY");
  else if (left == 1) strcpy(d, "TOMORROW");
  else snprintf(d, sizeof(d), "IN %d DAYS", left);
  textAt(d, 8, 145, &BC_M13, dueColor(left));
  btnBox(96, 112, 30, 26, "-", &BC_SB24, C_FG, false, C_FG);
  btnBox(282, 112, 30, 26, "+", &BC_SB24, C_FG, false, C_FG);
  time_t t = (time_t)rv.expDay * 86400; struct tm tmv; gmtime_r(&t, &tmv);
  char ds[20]; snprintf(ds, sizeof(ds), "%s %d %s", DAYS[tmv.tm_wday], tmv.tm_mday, MON[tmv.tm_mon]);
  textCenter(ds, 204, 132, &BC_SB20, C_FG);
}

void drawPlaceRow() {
  static const char* SEG[3] = {"FRIDGE", "FREEZER", "DEEP"};
  tft.fillRect(0, 147, 96, 28, C_BG);
  textAt("PLACE", 8, 166, &BC_M16, C_DIM);
  for (int i = 0; i < 3; i++) {
    bool sel = rv.place == i;
    btnBox(96 + i * 72, 146, 70, 26, SEG[i], &BC_SB16, sel ? C_GREEN : C_DIM, sel, C_TRACK);
  }
}

void qtyText(char* out, size_t n, float q) {
  if (fabsf(q - roundf(q)) < 0.01f) snprintf(out, n, "%d", (int)roundf(q));
  else snprintf(out, n, "%.1f", q);
}

void drawQtyRow() {
  tft.fillRect(0, 176, 320, 34, C_BG);
  textAt("QUANTITY", 8, 200, &BC_M16, C_DIM);
  btnBox(96, 180, 30, 26, "-", &BC_SB24, C_FG, false, C_FG);
  char q[12]; qtyText(q, sizeof(q), rv.qty);
  textCenter(q, 150, 201, &BC_SB20, C_FG);
  btnBox(174, 180, 30, 26, "+", &BC_SB24, C_FG, false, C_FG);
  tft.drawRect(212, 180, 100, 26, C_GREEN); tft.drawRect(213, 181, 98, 24, C_GREEN);
  char u[12]; upperCopy(u, UNIT_NAMES[rv.unit], sizeof(u));
  textAt(u, 222, 200, &BC_SB20, C_FG);
  tft.fillTriangle(290, 189, 302, 189, 296, 197, C_GREEN);
}

// bottom buttons, put in:   SKIP | DISCARD | SAVE TO ...
const int EB_SKIP_X = 8,  EB_SKIP_W = 58;
const int EB_DISC_X = 72, EB_DISC_W = 76;
const int EB_SAVE_X = 154, EB_SAVE_W = 158;
// bottom buttons, take out: QTY -/+ | SKIP | DISCARD | REMOVE
const int TB_SKIP_X = 134, TB_SKIP_W = 46;
const int TB_DISC_X = 184, TB_DISC_W = 64;
const int TB_REM_X  = 252, TB_REM_W  = 60;

void drawDiscardBtn(int x, int w) {
  if (rv.discardArmed) btnBox(x, 212, w, 24, "SURE?", &BC_SB16, C_RED, true, C_RED);
  else btnBox(x, 212, w, 24, "DISCARD", &BC_SB16, C_RED, false, C_RED);
}

void drawEditButtons() {
  static const char* SAVE[3] = {"SAVE TO FRIDGE", "SAVE TO FREEZER", "SAVE TO DEEP"};
  btnBox(EB_SKIP_X, 212, EB_SKIP_W, 24, "SKIP", &BC_SB16, C_DIM, false, C_TRACK);
  drawDiscardBtn(EB_DISC_X, EB_DISC_W);
  btnBox(EB_SAVE_X, 212, EB_SAVE_W, 24, SAVE[rv.place], &BC_SB16, C_GREEN, true, C_GREEN);
}

void drawUnitList() {
  const int x0 = 212, y0 = 30, w = 100, rh = 24;
  tft.fillRect(x0 - 2, y0 - 2, w + 4, rh * 7 + 4, C_BG);
  tft.drawRect(x0 - 2, y0 - 2, w + 4, rh * 7 + 4, C_GREEN);
  tft.drawRect(x0 - 1, y0 - 1, w + 2, rh * 7 + 2, C_GREEN);
  for (int i = 0; i < 7; i++) {
    int y = y0 + i * rh;
    bool sel = rv.unit == i;
    if (sel) tft.fillRect(x0, y, w, rh - 1, C_GSTRIP);
    if (i) tft.drawFastHLine(x0 + 6, y, w - 12, C_TRACK);
    char u[12]; upperCopy(u, UNIT_NAMES[i], sizeof(u));
    textAt(u, x0 + 10, y + 18, &BC_SB20, sel ? C_GREEN : C_FG);
    if (sel) textRight("OK", x0 + w - 8, y + 17, &BC_M13, C_GREEN);
  }
}

// ---------- take food out ----------
void drawOption(int i) {
  int y = 74 + i * 32;
  bool sel = rv.sel == i;
  const FoodEntry& f = foodList[rv.opt[i]];
  tft.fillRect(8, y, 305, 27, C_BG);
  tft.drawRect(8, y, 305, 27, sel ? C_AMBER : C_TRACK);
  tft.drawRect(9, y + 1, 303, 25, sel ? C_AMBER : C_TRACK);
  tft.drawCircle(21, y + 13, 5, sel ? C_AMBER : C_DIM);
  tft.drawCircle(21, y + 13, 4, sel ? C_AMBER : C_DIM);
  if (sel) tft.fillCircle(21, y + 13, 2, C_AMBER);
  char sub[28], q[12];
  qtyText(q, sizeof(q), f.qty);
  snprintf(sub, sizeof(sub), sel ? "%s IN FRIDGE" : "%s", q);
  textRight(sub, 304, y + 19, &BC_M13, C_DIM);
  char nm[40]; upperCopy(nm, f.name, sizeof(nm));
  fitText(nm, 304 - 34 - textWidth(sub, &BC_M13) - 10, &BC_SB20);
  textAt(nm, 34, y + 20, &BC_SB20, sel ? C_FG : C_DIM);
}

void drawTakeoutQty() {
  tft.fillRect(0, 208, 136, 32, C_BG);
  textAt("QTY", 8, 230, &BC_M16, C_DIM);
  btnBox(40, 212, 26, 24, "-", &BC_SB20, C_FG, false, C_FG);
  char q[12]; qtyText(q, sizeof(q), rv.qty);
  textCenter(q, 84, 231, &BC_SB20, C_FG);
  btnBox(102, 212, 26, 24, "+", &BC_SB20, C_FG, false, C_FG);
}

void uiShowReview() {
  if (!uiReady) return;
  uiScreen = SCR_REVIEW;
  unitListOpen = false;
  lastTickSec = 0xFFFFFFFF;
  tft.fillScreen(C_BG);
  if (rv.isInput) {
    drawTopBar("NEW FOOD", C_GREEN);
    uiReviewTick();
    drawEditHeader();
    drawExpRow();
    drawPlaceRow();
    drawQtyRow();
    drawEditButtons();
  } else {
    drawTopBar("TAKE FOOD OUT", C_AMBER);
    uiReviewTick();
    char nm[48], up[56];
    upperCopy(up, rv.name, sizeof(up)); copyAscii(nm, sizeof(nm), up);
    if (!rv.hasFood || !nm[0]) strcpy(nm, "NOTHING");
    const char* ask = rv.optCount ? "Which one did you take?" : "";
    textAt("AI SAW", 8, 58, &BC_M16, C_DIM);
    fitText(nm, 304 - 56 - textWidth(ask, &BC_M16) - 10, &BC_B32);
    textAt(nm, 56, 60, &BC_B32, C_FG);
    textRight(ask, 312, 58, &BC_M16, C_DIM);
    if (rv.optCount == 0) {
      textCenter("NOTHING IN YOUR FRIDGE TO TAKE OUT", 160, 130, &BC_SB20, C_DIM);
      textCenter("Add food first, or confirm it in the app", 160, 154, &BC_M16, C_DIM);
      btnBox(8, 212, 120, 24, "BACK", &BC_SB16, C_FG, false, C_FG);
      drawDiscardBtn(TB_DISC_X, TB_DISC_W);
      return;
    }
    for (int i = 0; i < rv.optCount; i++) drawOption(i);
    drawTakeoutQty();
    btnBox(TB_SKIP_X, 212, TB_SKIP_W, 24, "SKIP", &BC_SB16, C_DIM, false, C_TRACK);
    drawDiscardBtn(TB_DISC_X, TB_DISC_W);
    btnBox(TB_REM_X, 212, TB_REM_W, 24, "REMOVE", &BC_SB16, C_AMBER, true, C_AMBER);
  }
}

// ---------- saved ----------
void uiShowSaved() {
  if (!uiReady) return;
  uiScreen = SCR_STATUS;
  tft.fillScreen(C_BG);
  drawTopBar("FRIDGEWISE", C_GREEN);
  drawGauge(160, 80, 30, 6, 1.0f, C_GREEN);
  thickLine(148, 81, 156, 89, C_GREEN);
  thickLine(156, 89, 172, 72, C_GREEN);
  textCenter(rv.isInput ? "SAVED TO YOUR FRIDGE" : "REMOVED FROM FRIDGE", 160, 146, &BC_B32, C_FG);
  char line[96], nm[40], up[56], q[12];
  qtyText(q, sizeof(q), rv.qty);
  if (rv.isInput) {
    static const char* PL[3] = {"FRIDGE", "FREEZER", "DEEP FRIDGE"};
    static const char* MON[12] = {"JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"};
    upperCopy(up, rv.name, sizeof(up)); copyAscii(nm, sizeof(nm), up);
    time_t t = (time_t)rv.expDay * 86400; struct tm tmv; gmtime_r(&t, &tmv);
    char u[12]; upperCopy(u, UNIT_NAMES[rv.unit], sizeof(u));
    snprintf(line, sizeof(line), "%s \xB7 %s %s \xB7 %s \xB7 %d %s", nm, q, u, PL[rv.place], tmv.tm_mday, MON[tmv.tm_mon]);
  } else {
    upperCopy(nm, foodList[rv.opt[rv.sel]].name, sizeof(nm));
    snprintf(line, sizeof(line), "%s \xB7 %s", nm, q);
  }
  fitText(line, 304, &BC_SB16);
  textCenter(line, 160, 172, &BC_SB16, C_GREEN);
  tft.fillRect(0, 192, 320, 48, C_GSTRIP);
  textCenter("It is in the app now.", 160, 213, &BC_M16, C_FG);
  textCenter("Wrong? Open the app and discard it.", 160, 232, &BC_M16, C_DIM);
}

// ---------- pending list ----------
void pendingTime(int idx, char* out, size_t n) {
  const PendingReq& p = pendList[idx];
  static const char* DAYS[7] = {"SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"};
  static const char* MON[12] = {"JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"};
  int32_t today = todayLocalDay();
  int h = p.minute / 60, m = p.minute % 60, h12 = h % 12 == 0 ? 12 : h % 12;
  char tm[12]; snprintf(tm, sizeof(tm), "%d:%02d %s", h12, m, h < 12 ? "AM" : "PM");
  if (today != INT32_MIN && p.day == today)          snprintf(out, n, "TODAY %s", tm);
  else if (today != INT32_MIN && p.day == today - 1) snprintf(out, n, "YESTERDAY %s", tm);
  else if (today != INT32_MIN && today - p.day < 7 && today - p.day > 0) snprintf(out, n, "%s %s", DAYS[((p.day % 7) + 11) % 7], tm);
  else { time_t t = (time_t)p.day * 86400; struct tm tmv; gmtime_r(&t, &tmv); snprintf(out, n, "%d %s", tmv.tm_mday, MON[tmv.tm_mon]); }
}

const int PEND_ROWS = 4;
int pendPages() { return pendCount == 0 ? 1 : (pendCount + PEND_ROWS - 1) / PEND_ROWS; }

void uiShowPending(int page) {
  if (!uiReady) return;
  uiScreen = SCR_PENDING;
  if (page < 0) page = 0;
  if (page >= pendPages()) page = pendPages() - 1;
  pendPage = page;
  tft.fillScreen(C_BG);
  spacedText("TO CONFIRM", 8, 23, &BC_SB24, C_GREEN, 2);
  char hd[24]; snprintf(hd, sizeof(hd), "%d PHOTOS", pendTotal);
  textRight(hd, 312, 22, &BC_M16, C_DIM);
  tft.drawFastHLine(0, 30, 320, C_TRACK);
  if (pendCount == 0) {
    textCenter(foodLoaded ? "ALL CONFIRMED" : "NO DATA YET", 160, 110, &BC_B32, foodLoaded ? C_GREEN : C_DIM);
    textCenter(foodLoaded ? "No photos are waiting" : "Connect Wi-Fi first", 160, 136, &BC_M16, C_DIM);
  }
  for (int r = 0; r < PEND_ROWS; r++) {
    int i = page * PEND_ROWS + r;
    if (i >= pendCount) break;
    const PendingReq& p = pendList[i];
    int y = 36 + r * 40;
    uint16_t col = p.isInput ? C_GREEN : C_AMBER;
    tft.drawRect(8, y + 6, 36, 20, col); tft.drawRect(9, y + 7, 34, 18, col);
    textCenter(p.isInput ? "IN" : "OUT", 26, y + 21, &BC_SB16, col);
    char when[24]; pendingTime(i, when, sizeof(when));
    textRight(">", 312, y + 23, &BC_SB16, C_DIM);
    textRight(when, 300, y + 22, &BC_M13, C_DIM);
    char nm[40];
    if (!p.hasFood) strcpy(nm, "NO FOOD FOUND");
    else if (!p.name[0]) strcpy(nm, "NOT SURE (AI)");
    else upperCopy(nm, p.name, sizeof(nm));
    fitText(nm, 300 - textWidth(when, &BC_M13) - 54 - 8, &BC_SB20);
    textAt(nm, 54, y + 23, &BC_SB20, (p.hasFood && p.name[0]) ? C_FG : C_DIM);
    dottedLine(8, 312, y + 34, C_TRACK);
  }
  btnBox(8, 204, 92, 30, "< BACK", &BC_SB20, C_FG, false, C_FG);
  bool prev = page > 0, next = page < pendPages() - 1;
  btnBox(216, 204, 44, 30, "<", &BC_SB20, prev ? C_FG : C_TRACK, false, prev ? C_FG : C_TRACK);
  btnBox(268, 204, 44, 30, ">", &BC_SB20, next ? C_FG : C_TRACK, false, next ? C_FG : C_TRACK);
  char pg[20]; snprintf(pg, sizeof(pg), "PAGE %d / %d", page + 1, pendPages());
  textCenter(pg, 158, 225, &BC_M16, C_DIM);
}

// ---------- touch ----------
void pendingTouch(int x, int y) {
  if (inRect(x, y, 8, 204, 92, 30, 8))  { tone(BUZZER_PIN, 2400, 30); uiShowHome(); return; }
  if (inRect(x, y, 216, 204, 44, 30, 6) && pendPage > 0) { tone(BUZZER_PIN, 2400, 30); uiShowPending(pendPage - 1); return; }
  if (inRect(x, y, 268, 204, 44, 30, 6) && pendPage < pendPages() - 1) { tone(BUZZER_PIN, 2400, 30); uiShowPending(pendPage + 1); return; }
  if (y >= 36 && y < 36 + PEND_ROWS * 40) {
    int i = pendPage * PEND_ROWS + (y - 36) / 40;
    if (i < pendCount) { tone(BUZZER_PIN, 2400, 30); openPendingRequest(pendList[i].id); }
  }
}

void reviewTouch(int x, int y) {
  reviewTouched();
  tone(BUZZER_PIN, 2400, 25);
  // DISCARD needs two taps: the first turns it into "SURE?", any other tap cancels it
  int dx = rv.isInput ? EB_DISC_X : TB_DISC_X, dw = rv.isInput ? EB_DISC_W : TB_DISC_W;
  bool onDiscard = !unitListOpen && inRect(x, y, dx, 212, dw, 24, 3);
  if (onDiscard) {
    if (rv.discardArmed) { reviewDiscard(); return; }
    rv.discardArmed = true; rv.autoSave = false; lastTickSec = 0xFFFFFFFF; uiReviewTick();
    drawDiscardBtn(dx, dw);
    return;
  }
  if (rv.discardArmed) { rv.discardArmed = false; drawDiscardBtn(dx, dw); }
  if (rv.isInput) {
    if (unitListOpen) {   // pick a unit, or tap outside to close
      if (inRect(x, y, 212, 30, 100, 24 * 7, 4)) {
        int u = constrain((y - 30) / 24, 0, 6);
        rv.unit = u;
        float st = UNIT_STEP[u];
        if (rv.qty < st) rv.qty = st;
        if (st >= 1) rv.qty = roundf(rv.qty / st) * st;
      }
      unitListOpen = false;
      uiShowReview();
      return;
    }
    if (inRect(x, y, 96, 112, 30, 26, 6))  { rv.expDay--; if (rv.expDay < todayLocalDay() - 30) rv.expDay++; drawExpRow(); return; }
    if (inRect(x, y, 282, 112, 30, 26, 6)) { if (rv.expDay < todayLocalDay() + 365) rv.expDay++; drawExpRow(); return; }
    if (y >= 142 && y <= 176 && x >= 92) { int p = constrain((x - 96) / 72, 0, 2); rv.place = p; drawPlaceRow(); drawEditButtons(); return; }
    if (inRect(x, y, 96, 180, 30, 26, 6))  { float st = UNIT_STEP[rv.unit]; if (rv.qty - st >= st - 0.001f) rv.qty -= st; drawQtyRow(); return; }
    if (inRect(x, y, 174, 180, 30, 26, 6)) { float st = UNIT_STEP[rv.unit]; if (rv.qty + st <= 9999) rv.qty += st; drawQtyRow(); return; }
    if (inRect(x, y, 212, 180, 100, 26, 6)) { unitListOpen = true; drawUnitList(); return; }
    if (inRect(x, y, EB_SKIP_X, 212, EB_SKIP_W, 24, 4)) { Serial.println("[REVIEW] skipped (stays pending)"); reviewClose(); return; }
    if (inRect(x, y, EB_SAVE_X, 212, EB_SAVE_W, 24, 4)) { reviewConfirm(); return; }
  } else {
    if (rv.optCount == 0) { if (inRect(x, y, 8, 212, 120, 24, 8)) reviewClose(); return; }
    if (y >= 72 && y < 74 + rv.optCount * 32) {
      int i = constrain((y - 74) / 32, 0, rv.optCount - 1);
      if (i != rv.sel) { int old = rv.sel; rv.sel = i; rv.qty = 1; drawOption(old); drawOption(i); drawTakeoutQty(); }
      return;
    }
    float maxQ = ceilf(foodList[rv.opt[rv.sel]].qty);
    if (inRect(x, y, 40, 212, 26, 24, 5))   { if (rv.qty > 1) rv.qty -= 1; drawTakeoutQty(); return; }
    if (inRect(x, y, 102, 212, 26, 24, 5))  { if (rv.qty < maxQ) rv.qty += 1; drawTakeoutQty(); return; }
    if (inRect(x, y, TB_SKIP_X, 212, TB_SKIP_W, 24, 3)) { Serial.println("[REVIEW] skipped (stays pending)"); reviewClose(); return; }
    if (inRect(x, y, TB_REM_X, 212, TB_REM_W, 24, 3))   { reviewConfirm(); return; }
  }
}

// ---------- everything in the fridge (tap TRACKED) ----------
const int ALL_ROWS = 4;
int allPages() { return foodCount == 0 ? 1 : (foodCount + ALL_ROWS - 1) / ALL_ROWS; }

void uiShowAllFood(int page) {
  if (!uiReady) return;
  uiScreen = SCR_ALLFOOD;
  if (page < 0) page = 0;
  if (page >= allPages()) page = allPages() - 1;
  allPage = page;
  tft.fillScreen(C_BG);
  spacedText("IN THE FRIDGE", 8, 23, &BC_SB24, C_FG, 2);
  char hd[24]; snprintf(hd, sizeof(hd), foodCount == 1 ? "%d ITEM" : "%d ITEMS", foodCount);
  textRight(hd, 312, 22, &BC_M16, C_DIM);
  tft.drawFastHLine(0, 30, 320, C_TRACK);
  if (foodCount == 0) {
    textCenter(foodLoaded ? "FRIDGE IS EMPTY" : "NO FOOD DATA YET", 160, 110, &BC_B32, C_DIM);
    textCenter(foodLoaded ? "Put food in with the IN button" : "Connect Wi-Fi first", 160, 136, &BC_M16, C_DIM);
  } else {
    textAt("ITEM", 26, 48, &BC_M13, C_DIM);
    textAt("QTY", 186, 48, &BC_M13, C_DIM);
    textRight("DUE", 312, 48, &BC_M13, C_DIM);
  }
  for (int r = 0; r < ALL_ROWS; r++) {
    int i = page * ALL_ROWS + r;
    if (i >= foodCount) break;
    int y = 76 + r * 32, days = foodDaysLeft(i);
    uint16_t col = dueColor(days);
    char nm[40], dw[16], q[12];
    upperCopy(nm, foodList[i].name, sizeof(nm));
    fitText(nm, 150, &BC_SB20);
    dueWord(days, dw, sizeof(dw));
    qtyText(q, sizeof(q), foodList[i].qty);
    tft.fillCircle(12, y - 7, 4, col);
    textAt(nm, 26, y, &BC_SB20, C_FG);
    textAt(q, 186, y, &BC_SB20, C_FG);
    textRight(dw, 312, y, &BC_SB20, col);
    dottedLine(8, 312, y + 10, C_TRACK);
  }
  btnBox(8, 204, 92, 30, "< BACK", &BC_SB20, C_FG, false, C_FG);
  if (allPages() > 1) {
    bool prev = page > 0, next = page < allPages() - 1;
    btnBox(216, 204, 44, 30, "<", &BC_SB20, prev ? C_FG : C_TRACK, false, prev ? C_FG : C_TRACK);
    btnBox(268, 204, 44, 30, ">", &BC_SB20, next ? C_FG : C_TRACK, false, next ? C_FG : C_TRACK);
    char pg[20]; snprintf(pg, sizeof(pg), "PAGE %d / %d", page + 1, allPages());
    textCenter(pg, 158, 225, &BC_M16, C_DIM);
  }
}

void allFoodTouch(int x, int y) {
  if (inRect(x, y, 8, 204, 92, 30, 8)) { tone(BUZZER_PIN, 2400, 30); uiShowHome(); return; }
  if (allPages() > 1 && inRect(x, y, 216, 204, 44, 30, 6) && allPage > 0) { tone(BUZZER_PIN, 2400, 30); uiShowAllFood(allPage - 1); return; }
  if (allPages() > 1 && inRect(x, y, 268, 204, 44, 30, 6) && allPage < allPages() - 1) { tone(BUZZER_PIN, 2400, 30); uiShowAllFood(allPage + 1); }
}
