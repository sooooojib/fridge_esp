// ================= 2.8" TOUCH DISPLAY UI: "instrument panel" (dark) =================
// ILI9341 320x240 (landscape) + XPT2046 touch. Wiring (ESP32-S3):
//   SCK + T_CLK -> 39   SDI(MOSI) + T_DIN -> 38   SDO(MISO) + T_DO -> 47
//   CS -> 2   DC -> 19   RESET -> 20   T_CS -> 45   LED -> 3V3   VCC -> 5V   GND -> GND
// Touch calibration is made with esp_code/display_test and stored in flash (Preferences "touchcal").
// Screens: Home (temperature gauge, air rows, food counters, eat-first ticker), Eat first list (tap the
// ticker or the counters), Put food in / Take food out, status (taking photo, sending, done, failed) and the
// spoilage warning. The physical INPUT / OUTPUT buttons do the actions; touch only opens/closes screens.
// (library #includes are at the top of smart_fridge_esp32.ino; fonts are Barlow Condensed, see barlow_fonts.h)

#define TFT_SCK   39
#define TFT_MOSI  38
#define TFT_MISO  47
#define TFT_CS     2
#define TFT_DC    19
#define TFT_RST   20
#define TOUCH_CS  45

Adafruit_ILI9341 tft(&SPI, TFT_DC, TFT_CS, TFT_RST);
XPT2046_Touchscreen ts(TOUCH_CS);

#define RGB565(r, g, b) (uint16_t)((((r) & 0xF8) << 8) | (((g) & 0xFC) << 3) | ((b) >> 3))
const uint16_t C_BG     = RGB565(0x0E, 0x12, 0x10);
const uint16_t C_FG     = RGB565(0xE8, 0xED, 0xE6);
const uint16_t C_DIM    = RGB565(0x7A, 0x86, 0x7E);
const uint16_t C_TRACK  = RGB565(0x2A, 0x32, 0x2E);
const uint16_t C_GREEN  = RGB565(0x5B, 0xD3, 0x8A);
const uint16_t C_AMBER  = RGB565(0xFF, 0xB0, 0x20);
const uint16_t C_ORANGE = RGB565(0xFF, 0x96, 0x28);
const uint16_t C_YELLOW = RGB565(0xFF, 0xCD, 0x3C);
const uint16_t C_RED    = RGB565(0xFF, 0x5A, 0x4F);
const uint16_t C_TICKER = RGB565(0x28, 0x20, 0x0A);   // dark amber strip
const uint16_t C_GSTRIP = RGB565(0x0C, 0x28, 0x1A);   // dark green strip
const uint16_t C_RSTRIP = RGB565(0x30, 0x0C, 0x0C);   // dark red background

// uiScreen values
#define SCR_NONE    0
#define SCR_HOME    1
#define SCR_READY   2
#define SCR_STATUS  3
#define SCR_WARNING 4
#define SCR_EATLIST 5
#define SCR_AIWAIT  6   // waiting for the AI result (ui_review.ino)
#define SCR_REVIEW  7   // AI result: edit / take out
#define SCR_PENDING 8   // photos waiting for confirmation
#define SCR_ALLFOOD 9   // everything in the fridge (tap TRACKED)
int allPage = 0;
uint8_t  uiScreen = SCR_NONE;
bool     uiReady = false;
uint32_t warnSnoozeUntil = 0;
const uint32_t WARN_SNOOZE_MS = 10UL * 60UL * 1000UL;   // "OK, I'll check" hides the warning for 10 min
uint32_t eatListShownAt = 0, readyShownAt = 0;
char     shownTime[40] = "", shownGauge[24] = "", shownRows[64] = "", shownCount[24] = "", shownTicker[96] = "";
int      topTitleEnd = 120;
int      pendPage = 0;   // page shown in the pending list (ui_review.ino)

struct TouchCal { float a, b, c, d, e, f; } touchCal;
bool touchCalOk = false;

// ---------- small drawing helpers ----------
int textWidth(const char* s, const GFXfont* f) {
  tft.setFont(f);
  int16_t bx, by; uint16_t bw, bh;
  tft.getTextBounds(s, 0, 0, &bx, &by, &bw, &bh);
  return bw + bx;
}

void textAt(const char* s, int x, int y, const GFXfont* f, uint16_t col) {
  tft.setFont(f); tft.setTextColor(col); tft.setCursor(x, y); tft.print(s);
}
void textCenter(const char* s, int cx, int y, const GFXfont* f, uint16_t col) { textAt(s, cx - textWidth(s, f) / 2, y, f, col); }
void textRight(const char* s, int rx, int y, const GFXfont* f, uint16_t col)  { textAt(s, rx - textWidth(s, f), y, f, col); }

// Letter-spaced label (instrument style). Returns the end x.
int spacedText(const char* s, int x, int y, const GFXfont* f, uint16_t col, int sp) {
  tft.setFont(f); tft.setTextColor(col);
  for (int i = 0; s[i]; i++) { tft.setCursor(x, y); tft.print(s[i]); x = tft.getCursorX() + sp; }
  return x - sp;
}

void upperCopy(char* dst, const char* src, size_t n) {
  size_t i = 0;
  for (; src[i] && i < n - 1; i++) dst[i] = toupper((unsigned char)src[i]);
  dst[i] = 0;
}

// Shortens s (adds "...") until it fits in maxW pixels.
void fitText(char* s, int maxW, const GFXfont* f) {
  if (textWidth(s, f) <= maxW) return;
  int n = strlen(s);
  while (n > 1) {
    s[--n] = 0;
    char tmp[48];
    snprintf(tmp, sizeof(tmp), "%s...", s);
    if (textWidth(tmp, f) <= maxW) { strcpy(s, tmp); return; }
  }
}

void dottedLine(int x0, int x1, int y, uint16_t col) { for (int x = x0; x <= x1; x += 4) tft.drawPixel(x, y, col); }

void thickLine(int x0, int y0, int x1, int y1, uint16_t col) {
  for (int d = -1; d <= 1; d++) { tft.drawLine(x0 + d, y0, x1 + d, y1, col); tft.drawLine(x0, y0 + d, x1, y1 + d, col); }
}

// 270 degree ring gauge (starts bottom-left, ends bottom-right), frac 0..1 filled with col
void drawGauge(int cx, int cy, int r, int w, float frac, uint16_t col) {
  float rin = r - w / 2.0f, rout = r + w / 2.0f;
  int R = (int)rout + 1;
  tft.startWrite();
  for (int dy = -R; dy <= R; dy++)
    for (int dx = -R; dx <= R; dx++) {
      float d = sqrtf((float)(dx * dx + dy * dy));
      if (d < rin || d > rout) continue;
      float a = atan2f((float)dy, (float)dx) * 57.2958f;   // 0 = right, clockwise
      if (a < 0) a += 360;
      float rel = a - 135; if (rel < 0) rel += 360;
      if (rel > 270) continue;
      tft.writePixel(cx + dx, cy + dy, rel <= 270 * frac ? col : C_TRACK);
    }
  tft.endWrite();
}

void gaugeTicks(int cx, int cy, int r) {
  for (int i = 0; i <= 6; i++) {
    float a = (135 + 45 * i) / 57.2958f;
    int x0 = cx + (r + 4) * cosf(a), y0 = cy + (r + 4) * sinf(a);
    int x1 = cx + (r + 9) * cosf(a), y1 = cy + (r + 9) * sinf(a);
    tft.drawLine(x0, y0, x1, y1, C_DIM);
    tft.drawLine(x0 + 1, y0, x1 + 1, y1, C_DIM);
  }
}

// Phone-style Wi-Fi icon: dot + 2 arcs. bars = 0..3 (0 = offline: grey with a red slash)
void drawWifiIcon(int cx, int by, int bars) {
  const float bands[3][2] = {{0, 2.6f}, {5.0f, 7.4f}, {9.8f, 12.2f}};
  for (int dy = -13; dy <= 0; dy++)
    for (int dx = -10; dx <= 10; dx++) {
      if (abs(dx) > -dy + 1) continue;
      float d = sqrtf((float)(dx * dx + dy * dy));
      for (int b = 0; b < 3; b++)
        if (d >= bands[b][0] && d <= bands[b][1]) tft.drawPixel(cx + dx, by + dy, (bars > b) ? C_FG : C_TRACK);
    }
  if (bars == 0) thickLine(cx - 7, by - 12, cx + 6, by, C_RED);
}

int wifiBars() {
  if (WiFi.status() != WL_CONNECTED) return 0;
  int rssi = WiFi.RSSI();
  return rssi > -62 ? 3 : (rssi > -75 ? 2 : 1);
}

// ---------- food helpers ----------
uint16_t dueColor(int days) {
  if (days <= 0) return C_RED;
  if (days == 1) return C_ORANGE;
  if (days <= 3) return C_YELLOW;
  return C_GREEN;
}

void dueWord(int days, char* out, size_t n) {
  if (days >= 99)      snprintf(out, n, "-");
  else if (days < 0)   snprintf(out, n, "EXPIRED");
  else if (days == 0)  snprintf(out, n, "TODAY");
  else if (days == 1)  snprintf(out, n, "TOMORROW");
  else                 snprintf(out, n, "%d DAYS", days);
}

void addedWord(int i, char* out, size_t n) {
  static const char* DAYS[7] = {"SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"};
  static const char* MON[12] = {"JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"};
  int32_t day = foodList[i].firstDay, today = todayLocalDay();
  if (today == INT32_MIN || day == INT32_MIN) { snprintf(out, n, "-"); return; }
  if (today - day == 0) { snprintf(out, n, "TODAY"); return; }
  if (today - day >= 0 && today - day < 7) { snprintf(out, n, "%s", DAYS[((day % 7) + 11) % 7]); return; }   // 1970-01-01 was a Thursday
  time_t t = (time_t)day * 86400; struct tm tmv; gmtime_r(&t, &tmv);
  snprintf(out, n, "%d %s", tmv.tm_mday, MON[tmv.tm_mon]);
}

// ---------- top bar ----------
void drawTopBarRight(bool force) {
  static const char* DAYS[7] = {"SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"};
  static const char* MON[12] = {"JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"};
  char txt[32];
  struct tm t;
  bool haveTime = getLocalTime(&t, 0);
  if (haveTime) {
    int h12 = t.tm_hour % 12; if (h12 == 0) h12 = 12;
    snprintf(txt, sizeof(txt), "%d:%02d %s  %s %d %s", h12, t.tm_min, t.tm_hour < 12 ? "AM" : "PM", DAYS[t.tm_wday], t.tm_mday, MON[t.tm_mon]);
  } else {
    strcpy(txt, "--:--");
  }
  int bars = wifiBars();
  char key[40];
  snprintf(key, sizeof(key), "%s%d", txt, bars);
  if (!force && strcmp(key, shownTime) == 0) return;
  strcpy(shownTime, key);
  tft.fillRect(topTitleEnd + 4, 0, 320 - topTitleEnd - 4, 24, C_BG);
  if (haveTime && 288 - textWidth(txt, &BC_M16) < topTitleEnd + 8) {   // long title: time only
    int h12 = t.tm_hour % 12; if (h12 == 0) h12 = 12;
    snprintf(txt, sizeof(txt), "%d:%02d %s", h12, t.tm_min, t.tm_hour < 12 ? "AM" : "PM");
  }
  textRight(txt, 288, 17, &BC_M16, C_DIM);
  drawWifiIcon(305, 18, bars);
}

void drawTopBar(const char* title, uint16_t col) {
  tft.fillRect(0, 0, 320, 24, C_BG);
  topTitleEnd = spacedText(title, 8, 17, &BC_SB16, col, 2);
  tft.drawFastHLine(0, 24, 320, C_TRACK);
  drawTopBarRight(true);
}

// ---------- home screen ----------
const int G_CX = 80, G_CY = 102, G_R = 54;
const int TICKER_Y = 196;
const int PEND_X = 216;            // "29 TO CONFIRM" box (bottom-right)
const int TICKER_R = PEND_X - 10;  // right edge of the eat-first text

void drawPendingBox() {
  tft.fillRect(PEND_X, TICKER_Y, 320 - PEND_X, 240 - TICKER_Y, C_GSTRIP);
  tft.drawFastVLine(PEND_X - 1, TICKER_Y, 240 - TICKER_Y, C_BG);
  tft.drawFastVLine(PEND_X - 2, TICKER_Y, 240 - TICKER_Y, C_BG);
  char c[8];
  if (foodLoaded) snprintf(c, sizeof(c), "%d", pendTotal); else strcpy(c, "-");
  uint16_t col = (foodLoaded && pendTotal > 0) ? C_GREEN : C_DIM;
  textAt(c, PEND_X + 8, TICKER_Y + 35, &BC_B32, col);
  int x = PEND_X + 8 + textWidth(c, &BC_B32) + 6;
  textAt("TO", x, TICKER_Y + 18, &BC_SB16, col);
  textAt("CONFIRM", x, TICKER_Y + 35, &BC_SB16, col);
}

void drawGaugeArea(bool force) {
  const char* word; uint16_t col; float frac = 0;
  if (isnan(fridgeTempC))      { word = "READING"; col = C_DIM; }
  else if (fridgeTempC <= 5.0) { word = "COLD";    col = C_GREEN; }
  else if (fridgeTempC <= 8.0) { word = "COOL";    col = C_AMBER; }
  else                         { word = "WARM";    col = C_RED; }
  if (!isnan(fridgeTempC)) { frac = fridgeTempC / 12.0f; if (frac < 0.02f) frac = 0.02f; if (frac > 1) frac = 1; }
  char key[24];
  snprintf(key, sizeof(key), "%.1f|%s", fridgeTempC, word);
  if (!force && strcmp(key, shownGauge) == 0) return;
  strcpy(shownGauge, key);
  drawGauge(G_CX, G_CY, G_R, 9, frac, col);
  if (force) gaugeTicks(G_CX, G_CY, G_R);
  tft.fillRect(G_CX - 38, G_CY - 28, 76, 56, C_BG);   // inside the ring only
  char v[12];
  if (isnan(fridgeTempC)) strcpy(v, "--"); else snprintf(v, sizeof(v), "%.1f", fridgeTempC);
  textCenter(v, G_CX, G_CY + 12, &BC_B46, C_FG);
  textCenter("\xB0" "C  FRIDGE", G_CX, G_CY + 29, &BC_M13, C_DIM);
  tft.fillRect(G_CX - 40, G_CY + 58, 80, 22, C_BG);
  textCenter(word, G_CX, G_CY + 76, &BC_SB20, col);
}

void dataRow(int y, const char* label, const char* value, uint16_t vcol) {
  tft.fillRect(156, y - 20, 164, 24, C_BG);
  textAt(label, 160, y, &BC_M16, C_DIM);
  int lw = textWidth(label, &BC_M16), vw = textWidth(value, &BC_SB20);
  dottedLine(160 + lw + 6, 312 - vw - 8, y - 2, C_DIM);
  textRight(value, 312, y, &BC_SB20, vcol);
}

void drawRows(bool force) {
  char hum[12], voc[16];
  if (isnan(fridgeHumidity)) strcpy(hum, "--"); else snprintf(hum, sizeof(hum), "%.0f%%", fridgeHumidity);
  const char* air; uint16_t acol;
  if (!ens160Addr)        { air = "NO SENSOR";  acol = C_DIM; strcpy(voc, "--"); }
  else if (!gasEverValid) { air = "WARMING UP"; acol = C_DIM; strcpy(voc, "--"); }
  else {
    static const char* names[6] = {"FRESH", "FRESH", "GOOD", "FAIR", "POOR", "BAD"};
    uint8_t a = airAqi > 5 ? 5 : airAqi;
    air = names[a]; acol = a <= 2 ? C_GREEN : (a == 3 ? C_AMBER : C_RED);
    snprintf(voc, sizeof(voc), "%u ppb", airTvocPpb);
  }
  char key[64];
  snprintf(key, sizeof(key), "%s|%s|%s", hum, voc, air);
  if (!force && strcmp(key, shownRows) == 0) return;
  strcpy(shownRows, key);
  dataRow(50, "HUMIDITY", hum, C_FG);
  dataRow(76, "VOC GAS", voc, C_FG);
  dataRow(102, "AIR QUALITY", air, acol);
}

void counter(int cx, int value, const char* label, uint16_t col) {
  char v[8];
  if (foodLoaded) snprintf(v, sizeof(v), "%d", value); else strcpy(v, "-");
  textCenter(v, cx, 148, &BC_B32, col);
  textCenter(label, cx, 166, &BC_M13, C_DIM);
}

void drawCounters(bool force) {
  int tracked = foodCount, expiring = countExpiring(), expired = countExpired();
  char key[24];
  snprintf(key, sizeof(key), "%d|%d|%d|%d", foodLoaded, tracked, expiring, expired);
  if (!force && strcmp(key, shownCount) == 0) return;
  strcpy(shownCount, key);
  tft.fillRect(156, 112, 164, 66, C_BG);
  dottedLine(160, 312, 114, C_TRACK);
  tft.drawFastVLine(210, 124, 44, C_TRACK);
  tft.drawFastVLine(262, 124, 44, C_TRACK);
  counter(185, tracked, "TRACKED", C_FG);
  counter(236, expiring, "EXPIRING", expiring > 0 ? C_AMBER : C_FG);
  counter(288, expired, "EXPIRED", expired > 0 ? C_RED : C_FG);
}

bool foodUrgent() { return foodLoaded && foodCount > 0 && foodDaysLeft(0) <= 0; }

void tickerLed(bool on) {
  uint16_t col = !foodLoaded ? C_DIM : (foodUrgent() ? C_RED : (countExpiring() > 0 ? C_AMBER : C_GREEN));
  tft.fillCircle(14, TICKER_Y + 11, 4, on ? col : C_TICKER);
}

void drawTicker(bool force) {
  char key[96];
  int n = snprintf(key, sizeof(key), "%d|%d|%d|%d", foodLoaded, foodCount, WiFi.status() == WL_CONNECTED, pendTotal);
  for (int i = 0; i < foodCount && i < 2 && n < (int)sizeof(key); i++)
    n += snprintf(key + n, sizeof(key) - n, "|%s%d", foodList[i].name, foodDaysLeft(i));
  if (!force && strcmp(key, shownTicker) == 0) return;
  strcpy(shownTicker, key);

  tft.fillRect(0, TICKER_Y, 320, 240 - TICKER_Y, C_TICKER);
  drawPendingBox();
  tickerLed(true);
  spacedText("EAT FIRST", 24, TICKER_Y + 17, &BC_SB16, C_AMBER, 2);
  textRight("ALL >", TICKER_R, TICKER_Y + 17, &BC_SB16, C_AMBER);
  const int y = TICKER_Y + 38;
  if (!foodLoaded) {
    textAt(WiFi.status() == WL_CONNECTED ? "LOADING..." : "NO WI-FI", 10, y, &BC_SB20, C_DIM);
    return;
  }
  if (foodCount == 0) { textAt("FRIDGE IS EMPTY", 10, y, &BC_SB20, C_DIM); return; }
  if (foodDaysLeft(0) > 3) {   // nothing due: say so, and show the next one
    int x = spacedText("ALL GOOD", 10, y, &BC_SB20, C_GREEN, 1);
    char nx[40], nm[28], dw[16];
    upperCopy(nm, foodList[0].name, sizeof(nm));
    dueWord(foodDaysLeft(0), dw, sizeof(dw));
    snprintf(nx, sizeof(nx), "  NEXT: %s IN %s", nm, dw);
    fitText(nx, TICKER_R - x, &BC_SB20);
    textAt(nx, x, y, &BC_SB20, C_DIM);
    return;
  }
  // "ILISH TODAY  .  MILK TOMORROW"
  int x = 10;
  for (int i = 0; i < foodCount && i < 2; i++) {
    int days = foodDaysLeft(i);
    if (days > 3) break;
    char nm[28], dw[16];
    upperCopy(nm, foodList[i].name, sizeof(nm));
    dueWord(days, dw, sizeof(dw));
    int need = textWidth(nm, &BC_SB20) + 6 + textWidth(dw, &BC_SB20);
    if (i > 0) {
      if (x + 18 + need > TICKER_R) break;
      textAt("\xB7", x + 6, y, &BC_SB20, C_DIM);
      x += 18;
    } else if (x + need > TICKER_R) {
      fitText(nm, TICKER_R - x - 6 - textWidth(dw, &BC_SB20), &BC_SB20);
    }
    textAt(nm, x, y, &BC_SB20, C_FG);
    x = tft.getCursorX() + 6;
    textAt(dw, x, y, &BC_SB20, dueColor(days));
    x = tft.getCursorX();
  }
}

void uiShowHome() {
  if (!uiReady) return;
  uiScreen = SCR_HOME;
  tft.fillScreen(C_BG);
  drawTopBar("FRIDGEWISE", C_GREEN);
  drawGaugeArea(true);
  drawRows(true);
  drawCounters(true);
  drawTicker(true);
}

// called after every sensor reading: redraws only what changed
void uiHomeUpdate() {
  if (!uiReady || uiScreen != SCR_HOME) return;
  drawGaugeArea(false);
  drawRows(false);
  drawCounters(false);
  drawTicker(false);
}

// ---------- "Eat first" list ----------
const int BACK_X = 8, BACK_Y = 204, BACK_W = 92, BACK_H = 30;

void uiShowEatList() {
  if (!uiReady) return;
  uiScreen = SCR_EATLIST;
  eatListShownAt = millis();
  tft.fillScreen(C_BG);
  int soon[MAX_FOOD], n = 0;
  for (int i = 0; i < foodCount; i++) if (foodDaysLeft(i) <= 3) soon[n++] = i;

  spacedText("EAT FIRST", 8, 23, &BC_SB24, C_AMBER, 2);
  char hd[24];
  snprintf(hd, sizeof(hd), "%d DUE // 3 DAYS", n);
  textRight(hd, 312, 22, &BC_M16, C_DIM);
  tft.drawFastHLine(0, 30, 320, C_TRACK);

  if (n == 0) {
    textCenter(foodLoaded ? "ALL GOOD" : "NO FOOD DATA YET", 160, 100, &BC_B32, foodLoaded ? C_GREEN : C_DIM);
    textCenter(foodLoaded ? "NOTHING EXPIRES IN THE NEXT 3 DAYS" : "CONNECT WI-FI AND OPEN THE APP", 160, 126, &BC_M16, C_DIM);
    if (foodLoaded && foodCount > 0) {
      char nx[48], nm[28], dw[16];
      upperCopy(nm, foodList[0].name, sizeof(nm));
      dueWord(foodDaysLeft(0), dw, sizeof(dw));
      snprintf(nx, sizeof(nx), "NEXT: %s IN %s", nm, dw);
      fitText(nx, 300, &BC_SB20);
      textCenter(nx, 160, 162, &BC_SB20, C_FG);
    }
  } else {
    textAt("ITEM", 26, 50, &BC_M13, C_DIM);
    textAt("DUE", 200, 50, &BC_M13, C_DIM);
    textRight("ADDED", 312, 50, &BC_M13, C_DIM);
    const int maxRows = 3;
    int rows = n < maxRows ? n : maxRows;
    for (int r = 0; r < rows; r++) {
      int i = soon[r], y = 80 + r * 38, days = foodDaysLeft(i);
      char nm[32], dw[16], ad[12];
      upperCopy(nm, foodList[i].name, sizeof(nm));
      fitText(nm, 168, &BC_SB24);
      dueWord(days, dw, sizeof(dw));
      addedWord(i, ad, sizeof(ad));
      uint16_t col = dueColor(days);
      tft.fillCircle(12, y - 8, 4, col);
      textAt(nm, 26, y, &BC_SB24, C_FG);
      textAt(dw, 200, y, &BC_SB20, col);
      textRight(ad, 312, y, &BC_M16, C_DIM);
      dottedLine(8, 312, y + 12, C_TRACK);
    }
    if (n > maxRows) {
      char more[24]; snprintf(more, sizeof(more), "+%d MORE IN APP", n - maxRows);
      textRight(more, 312, BACK_Y + 21, &BC_M16, C_DIM);
    }
  }
  tft.drawRect(BACK_X, BACK_Y, BACK_W, BACK_H, C_FG);
  tft.drawRect(BACK_X + 1, BACK_Y + 1, BACK_W - 2, BACK_H - 2, C_FG);
  textCenter("< BACK", BACK_X + BACK_W / 2, BACK_Y + 22, &BC_SB20, C_FG);
}

// new food data downloaded
void uiFoodUpdated() {
  if (!uiReady) return;
  if (uiScreen == SCR_HOME) { drawCounters(false); drawTicker(false); }
  else if (uiScreen == SCR_EATLIST) uiShowEatList();
  else if (uiScreen == SCR_PENDING) uiShowPending(pendPage);
  else if (uiScreen == SCR_ALLFOOD) uiShowAllFood(allPage);
}

// ---------- put food in / take food out ----------
bool readyIsInput = true;

void drawCameraOutline(int cx, int cy, uint16_t col) {
  for (int k = 0; k < 2; k++) {
    tft.drawRoundRect(cx - 26 + k, cy - 15 + k, 52 - 2 * k, 34 - 2 * k, 6, col);
    tft.drawCircle(cx, cy + 2, 11 - k, col);
  }
  tft.fillRect(cx - 9, cy - 21, 18, 6, col);
  tft.fillCircle(cx, cy + 2, 4, col);
  tft.fillCircle(cx + 18, cy - 8, 2, col);
}

void drawReadyBar() {   // shrinking bar: time left before it goes home
  uint32_t el = millis() - readyShownAt;
  int w = el >= 30000 ? 0 : (int)(320L * (30000 - el) / 30000);
  tft.fillRect(0, 236, w, 4, readyIsInput ? C_GREEN : C_AMBER);
  tft.fillRect(w, 236, 320 - w, 4, C_TRACK);
}

void uiShowReady(bool input) {
  if (!uiReady) return;
  uiScreen = SCR_READY;
  readyIsInput = input;
  readyShownAt = millis();
  uint16_t col = input ? C_GREEN : C_AMBER;
  tft.fillScreen(C_BG);
  drawTopBar(input ? "PUT FOOD IN" : "TAKE FOOD OUT", col);
  drawCameraOutline(160, 66, col);
  if (input) {
    textCenter("HOLD THE FOOD", 160, 124, &BC_SB24, C_FG);
    textCenter("IN FRONT OF THE CAMERA", 160, 150, &BC_SB24, C_FG);
  } else {
    textCenter("SHOW THE FOOD YOU TOOK", 160, 124, &BC_SB24, C_FG);
    textCenter("OUT TO THE CAMERA", 160, 150, &BC_SB24, C_FG);
  }
  textCenter("Keep it still and close", 160, 174, &BC_M16, C_DIM);
  tft.fillRect(0, 190, 320, 46, input ? C_GSTRIP : C_TICKER);
  textCenter(input ? "PRESS INPUT AGAIN TO TAKE THE PHOTO" : "PRESS OUTPUT AGAIN TO TAKE THE PHOTO", 160, 219, &BC_SB20, col);
  drawReadyBar();
}

// ---------- status screens (starting, taking photo, sending, done, failed) ----------
// kind: 0 done (green tick), 1 warning (amber !), 2 failed (red X), 3 busy (green dots)
void uiShowStatus(uint8_t kind, const char* title, const char* sub) {
  Serial.printf("[SCREEN] %s | %s\n", title, sub);
  if (!uiReady) return;
  uiScreen = SCR_STATUS;
  tft.fillScreen(kind == 2 ? C_RSTRIP : C_BG);
  drawTopBar("FRIDGEWISE", C_GREEN);
  if (kind == 2) tft.fillRect(0, 25, 320, 215, C_RSTRIP);
  const int cx = 160, cy = 92;
  uint16_t col = kind == 0 ? C_GREEN : kind == 1 ? C_AMBER : kind == 2 ? C_RED : C_GREEN;
  drawGauge(cx, cy, 30, 6, kind == 3 ? 0.35f : 1.0f, col);   // ring
  if (kind == 0) {
    thickLine(cx - 12, cy + 1, cx - 4, cy + 9, col);
    thickLine(cx - 4, cy + 9, cx + 12, cy - 8, col);
  } else if (kind == 2) {
    thickLine(cx - 9, cy - 9, cx + 9, cy + 9, col);
    thickLine(cx - 9, cy + 9, cx + 9, cy - 9, col);
  } else if (kind == 1) {
    tft.fillRect(cx - 2, cy - 14, 5, 18, col);
    tft.fillRect(cx - 2, cy + 8, 5, 5, col);
  } else {
    for (int i = -1; i <= 1; i++) tft.fillCircle(cx + i * 10, cy, 3, C_FG);
  }
  char t[40];
  upperCopy(t, title, sizeof(t));
  textCenter(t, 160, 160, &BC_B32, kind == 2 ? C_RED : C_FG);
  textCenter(sub, 160, 186, &BC_M16, C_DIM);
}

// ---------- spoilage warning ----------
const int WB_X = 60, WB_Y = 192, WB_W = 200, WB_H = 38;   // "OK, I'll check" button

void uiShowWarning() {
  if (!uiReady) return;
  uiScreen = SCR_WARNING;
  Serial.printf("[SCREEN] spoilage warning: AQI %u, VOC %u ppb\n", airAqi, airTvocPpb);
  tft.fillScreen(C_RSTRIP);
  tft.drawRect(0, 0, 320, 240, C_RED);
  tft.drawRect(1, 1, 318, 238, C_RED);
  spacedText("SPOILAGE ALERT", 10, 22, &BC_SB16, C_RED, 2);
  tft.fillTriangle(160, 34, 134, 80, 186, 80, C_RED);
  tft.fillRect(158, 48, 5, 18, C_RSTRIP);
  tft.fillRect(158, 70, 5, 5, C_RSTRIP);
  textCenter("CHECK YOUR FOOD", 160, 116, &BC_B32, C_FG);
  textCenter("Spoilage gas detected in the fridge", 160, 138, &BC_M16, C_DIM);
  char v[16], a[8];
  snprintf(v, sizeof(v), "%u ppb", airTvocPpb);
  snprintf(a, sizeof(a), "%u/5", airAqi);
  textAt("VOC", 60, 170, &BC_M16, C_DIM);   textAt(v, 60 + textWidth("VOC ", &BC_M16), 170, &BC_SB20, C_RED);
  textAt("AQI", 190, 170, &BC_M16, C_DIM);  textAt(a, 190 + textWidth("AQI ", &BC_M16), 170, &BC_SB20, C_RED);
  tft.fillRect(WB_X, WB_Y, WB_W, WB_H, C_RED);
  textCenter("OK, I'LL CHECK", 160, WB_Y + 27, &BC_SB24, C_RSTRIP);
  tone(BUZZER_PIN, 1500, 120); delay(160); tone(BUZZER_PIN, 1500, 120);
}

// ---------- touch ----------
bool readTouchPoint(int& x, int& y) {
  int xs[5], ys[5];
  for (int i = 0; i < 5; i++) {
    if (!ts.touched()) return false;
    TS_Point p = ts.getPoint();
    if (p.z < 400) return false;
    xs[i] = p.x; ys[i] = p.y;
  }
  for (int i = 0; i < 4; i++) for (int j = i + 1; j < 5; j++) {
    if (xs[j] < xs[i]) { int t = xs[i]; xs[i] = xs[j]; xs[j] = t; }
    if (ys[j] < ys[i]) { int t = ys[i]; ys[i] = ys[j]; ys[j] = t; }
  }
  if (!touchCalOk) { x = 60; y = 215; return true; }   // not calibrated: any tap counts as a tap at the bottom-left
  x = (int)lroundf(touchCal.a * xs[2] + touchCal.b * ys[2] + touchCal.c);
  y = (int)lroundf(touchCal.d * xs[2] + touchCal.e * ys[2] + touchCal.f);
  return true;
}

bool inRect(int x, int y, int rx, int ry, int rw, int rh, int slack) {
  return x >= rx - slack && x <= rx + rw + slack && y >= ry - slack && y <= ry + rh + slack;
}

// ---------- setup + loop ----------
void uiBegin() {
  SPI.begin(TFT_SCK, TFT_MISO, TFT_MOSI, -1);
  tft.begin(40000000);
  tft.setRotation(1);   // landscape 320x240
  ts.begin(SPI);
  ts.setRotation(0);    // raw orientation, the calibration handles direction
  Preferences prefs;
  prefs.begin("touchcal", true);
  if (prefs.getBytesLength("aff") == sizeof(touchCal)) {
    prefs.getBytes("aff", &touchCal, sizeof(touchCal));
    touchCalOk = true;
  }
  prefs.end();
  Serial.printf("[SCREEN] display ready, touch calibration %s\n", touchCalOk ? "loaded" : "missing (any tap works)");
  uiReady = true;
}

bool airIsBad() { return ens160Addr && gasEverValid && airAqi >= 4; }

void uiLoop(uint32_t now) {
  if (!uiReady || isCapturing) return;
  static uint32_t lastClock = 0, lastBlink = 0, lastBar = 0;
  static bool ledOn = true;
  if ((uiScreen == SCR_HOME || uiScreen == SCR_READY) && now - lastClock > 1000) {
    lastClock = now;
    drawTopBarRight(false);
    if (uiScreen == SCR_HOME) { drawCounters(false); drawTicker(false); }   // days change at midnight
  }
  if (uiScreen == SCR_HOME && foodUrgent() && now - lastBlink > 600) {   // blink the red LED: food to eat today
    lastBlink = now; ledOn = !ledOn; tickerLed(ledOn);
  }
  if (uiScreen == SCR_READY && now - lastBar > 250) { lastBar = now; drawReadyBar(); }
  if ((uiScreen == SCR_HOME || uiScreen == SCR_EATLIST || uiScreen == SCR_ALLFOOD) && airIsBad() && (int32_t)(now - warnSnoozeUntil) >= 0) { uiShowWarning(); return; }
  if (uiScreen == SCR_WARNING && !airIsBad()) { uiShowHome(); return; }   // air is fine again

  // touch: act once per tap (wait for the finger to lift before the next one)
  static bool fingerDown = false;
  if (uiScreen != SCR_HOME && uiScreen != SCR_EATLIST && uiScreen != SCR_WARNING &&
      uiScreen != SCR_REVIEW && uiScreen != SCR_PENDING && uiScreen != SCR_ALLFOOD) { fingerDown = false; return; }
  if (!ts.touched()) { fingerDown = false; return; }
  if (fingerDown) return;
  int x, y;
  if (!readTouchPoint(x, y)) return;
  fingerDown = true;
  if (uiScreen == SCR_REVIEW)  { reviewTouch(x, y); return; }
  if (uiScreen == SCR_PENDING) { pendingTouch(x, y); return; }
  if (uiScreen == SCR_ALLFOOD) { allFoodTouch(x, y); return; }
  if (uiScreen == SCR_HOME && y >= TICKER_Y - 8 && x >= PEND_X - 4) {   // "TO CONFIRM" box
    tone(BUZZER_PIN, 2400, 30);
    uiShowPending(0);
  } else if (uiScreen == SCR_HOME && x >= 150 && x < 210 && y >= 108 && y < TICKER_Y - 8) {   // TRACKED: all food
    tone(BUZZER_PIN, 2400, 30);
    uiShowAllFood(0);
  } else if (uiScreen == SCR_HOME && (y >= TICKER_Y - 8 || (x >= 210 && y >= 108))) {   // ticker, EXPIRING, EXPIRED
    tone(BUZZER_PIN, 2400, 30);
    uiShowEatList();
  } else if (uiScreen == SCR_EATLIST && inRect(x, y, BACK_X, BACK_Y, BACK_W, BACK_H, 20)) {
    tone(BUZZER_PIN, 2400, 30);
    uiShowHome();
  } else if (uiScreen == SCR_WARNING && inRect(x, y, WB_X, WB_Y, WB_W, WB_H, 15)) {
    tone(BUZZER_PIN, 2400, 40);
    warnSnoozeUntil = now + WARN_SNOOZE_MS;
    Serial.println("[SCREEN] warning dismissed for 10 min");
    uiShowHome();
  }
}
