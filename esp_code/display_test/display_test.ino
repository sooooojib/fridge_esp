// FridgeWise: 2.8" ILI9341 + XPT2046 touch test (separate from the main fridge firmware).
// 1) colour test  2) touch calibration: tap the 4 "+" targets  3) draw with the stylus, CLEAR button.
// Calibration is saved in flash (Preferences), so it survives restarts. Serial (115200) prints the values.
//
// Wiring (ESP32-S3):
//   SCK + T_CLK -> 39   SDI(MOSI) + T_DIN -> 38   SDO(MISO) + T_DO -> 47
//   CS -> 2   DC -> 19   RESET -> 20   T_CS -> 45   LED -> 3V3   VCC -> 5V   GND -> GND
#include <SPI.h>
#include <Preferences.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ILI9341.h>
#include <XPT2046_Touchscreen.h>
#include <Fonts/FreeSansBold12pt7b.h>
#include <Fonts/FreeSans9pt7b.h>

#define TFT_SCK   39
#define TFT_MOSI  38
#define TFT_MISO  47
#define TFT_CS     2
#define TFT_DC    19
#define TFT_RST   20
#define TOUCH_CS  45

Adafruit_ILI9341 tft(&SPI, TFT_DC, TFT_CS, TFT_RST);
XPT2046_Touchscreen ts(TOUCH_CS);
Preferences prefs;

// Calibration: affine fit from 5 taps (corners + centre), least squares.
//   screenX = a*rawX + b*rawY + c      screenY = d*rawX + e*rawY + f
// This also corrects swapped/flipped axes and a slightly rotated or skewed touch layer.
struct Cal { float a, b, c, d, e, f; } cal;
const int M = 20;   // target distance from the screen edge

const int BTN_X = 210, BTN_Y = 196, BTN_W = 100, BTN_H = 36;

void centerText(const char* s, int y, const GFXfont* f, uint16_t col) {
  tft.setFont(f); tft.setTextColor(col);
  int16_t bx, by; uint16_t bw, bh;
  tft.getTextBounds(s, 0, 0, &bx, &by, &bw, &bh);
  tft.setCursor((tft.width() - bw) / 2 - bx, y);
  tft.print(s);
}

// Reads 5 samples and returns the median of each axis (removes jitter). false if not pressed firmly.
bool readTouch(TS_Point& out) {
  int xs[5], ys[5], n = 0;
  for (int i = 0; i < 5; i++) {
    if (!ts.touched()) return false;
    TS_Point p = ts.getPoint();
    if (p.z < 400) return false;
    xs[n] = p.x; ys[n] = p.y; n++;
  }
  for (int i = 0; i < 4; i++) for (int j = i + 1; j < 5; j++) {
    if (xs[j] < xs[i]) { int t = xs[i]; xs[i] = xs[j]; xs[j] = t; }
    if (ys[j] < ys[i]) { int t = ys[i]; ys[i] = ys[j]; ys[j] = t; }
  }
  out.x = xs[2]; out.y = ys[2]; out.z = 1000;
  return true;
}

// Solves the 3x3 system (normal equations) for one output axis.
static void fit3(const float rx[], const float ry[], const float t[], int n, float& A, float& B, float& C) {
  double sxx = 0, sxy = 0, sx = 0, syy = 0, sy = 0, s1 = n, tx = 0, ty = 0, t1 = 0;
  for (int i = 0; i < n; i++) {
    sxx += rx[i] * rx[i]; sxy += rx[i] * ry[i]; sx += rx[i];
    syy += ry[i] * ry[i]; sy += ry[i];
    tx += t[i] * rx[i]; ty += t[i] * ry[i]; t1 += t[i];
  }
  double m[3][4] = {{sxx, sxy, sx, tx}, {sxy, syy, sy, ty}, {sx, sy, s1, t1}};
  for (int c = 0; c < 3; c++) {           // Gauss-Jordan elimination with pivoting
    int piv = c;
    for (int r = c + 1; r < 3; r++) if (fabs(m[r][c]) > fabs(m[piv][c])) piv = r;
    for (int k = 0; k < 4; k++) { double tmp = m[c][k]; m[c][k] = m[piv][k]; m[piv][k] = tmp; }
    for (int r = 0; r < 3; r++) if (r != c) {
      double f = m[r][c] / m[c][c];
      for (int k = 0; k < 4; k++) m[r][k] -= f * m[c][k];
    }
  }
  A = m[0][3] / m[0][0]; B = m[1][3] / m[1][1]; C = m[2][3] / m[2][2];
}

// Waits for a firm press, returns the averaged raw point, then waits for release.
TS_Point readPress() {
  long sx = 0, sy = 0; int n = 0;
  while (n < 12) {
    if (ts.touched()) {
      TS_Point p = ts.getPoint();
      if (p.z > 600) { sx += p.x; sy += p.y; n++; }
    }
    delay(10);
  }
  while (ts.touched()) delay(10);
  delay(250);
  TS_Point r; r.x = sx / n; r.y = sy / n; r.z = 0;
  return r;
}

void drawTarget(int x, int y, uint16_t col) {
  tft.drawLine(x - 10, y, x + 10, y, col);
  tft.drawLine(x, y - 10, x, y + 10, col);
  tft.drawCircle(x, y, 6, col);
}

void calibrate() {
  const int sx[5] = {M, 319 - M, 319 - M, M, 160};
  const int sy[5] = {M, M, 239 - M, 239 - M, 120};
  const char* names[5] = {"top-left", "top-right", "bottom-right", "bottom-left", "centre"};
  float rx[5], ry[5], tx[5], ty[5];
  for (int i = 0; i < 5; i++) {
    tft.fillScreen(ILI9341_BLACK);
    centerText("Touch calibration", i == 4 ? 60 : 100, &FreeSansBold12pt7b, ILI9341_YELLOW);
    char msg[48]; snprintf(msg, sizeof(msg), "Tap the + exactly (%s) %d/5", names[i], i + 1);
    centerText(msg, i == 4 ? 90 : 135, &FreeSans9pt7b, ILI9341_WHITE);
    drawTarget(sx[i], sy[i], ILI9341_RED);
    TS_Point r = readPress();
    rx[i] = r.x; ry[i] = r.y; tx[i] = sx[i]; ty[i] = sy[i];
    Serial.printf("[CAL] %s: raw x=%d y=%d\n", names[i], r.x, r.y);
  }
  fit3(rx, ry, tx, 5, cal.a, cal.b, cal.c);
  fit3(rx, ry, ty, 5, cal.d, cal.e, cal.f);
  prefs.putBytes("aff", &cal, sizeof(cal));
  float err = 0;
  for (int i = 0; i < 5; i++) {
    float ex = cal.a * rx[i] + cal.b * ry[i] + cal.c - tx[i], ey = cal.d * rx[i] + cal.e * ry[i] + cal.f - ty[i];
    err = max(err, sqrtf(ex * ex + ey * ey));
  }
  Serial.printf("[CAL] saved affine fit, worst error on the 5 targets: %.1f px\n", err);
}

bool toScreen(const TS_Point& p, int& x, int& y) {
  x = (int)lroundf(cal.a * p.x + cal.b * p.y + cal.c);
  y = (int)lroundf(cal.d * p.x + cal.e * p.y + cal.f);
  return x >= 0 && x < 320 && y >= 0 && y < 240;
}

void drawTouchPage() {
  tft.fillScreen(ILI9341_BLACK);
  tft.setFont(&FreeSansBold12pt7b); tft.setTextColor(ILI9341_YELLOW);
  tft.setCursor(10, 28); tft.print("Draw with the stylus");
  tft.fillRoundRect(BTN_X, BTN_Y, BTN_W, BTN_H, 8, ILI9341_RED);
  tft.setFont(&FreeSansBold12pt7b); tft.setTextColor(ILI9341_WHITE);
  tft.setCursor(BTN_X + 14, BTN_Y + 26); tft.print("CLEAR");
  tft.setFont(&FreeSans9pt7b); tft.setTextColor(ILI9341_DARKGREY);
  tft.setCursor(10, 228); tft.print("Hold top-left 3 s = recalibrate");
}

void setup() {
  Serial.begin(115200);
  delay(300);
  Serial.println("\n[TEST] Display test starting");

  SPI.begin(TFT_SCK, TFT_MISO, TFT_MOSI, -1);
  tft.begin(40000000);
  tft.setRotation(1);   // landscape 320x240
  ts.begin(SPI);
  ts.setRotation(0);    // raw orientation; calibration handles direction/swap
  prefs.begin("touchcal", false);

  // colour test
  uint16_t cols[] = {ILI9341_RED, ILI9341_GREEN, ILI9341_BLUE, ILI9341_BLACK};
  for (uint16_t c : cols) { tft.fillScreen(c); delay(300); }

  // nicer text test
  tft.fillScreen(ILI9341_BLACK);
  const uint16_t bars[] = {ILI9341_RED, ILI9341_ORANGE, ILI9341_YELLOW, ILI9341_GREEN, ILI9341_CYAN, ILI9341_BLUE, ILI9341_MAGENTA, ILI9341_WHITE};
  for (int i = 0; i < 8; i++) tft.fillRect(i * 40, 0, 40, 30, bars[i]);
  centerText("FridgeWise", 80, &FreeSansBold12pt7b, ILI9341_GREEN);
  centerText("Display OK", 115, &FreeSans9pt7b, ILI9341_WHITE);
  centerText("27.5 C    61 %    AQI 1", 150, &FreeSans9pt7b, ILI9341_CYAN);
  delay(2500);

  if (prefs.getBytesLength("aff") == sizeof(cal)) {
    prefs.getBytes("aff", &cal, sizeof(cal));
    Serial.println("[CAL] loaded saved calibration");
  } else {
    calibrate();
  }
  drawTouchPage();
}

uint32_t holdStart = 0;
int lastX = -1, lastY = -1;

void loop() {
  TS_Point p;
  if (readTouch(p)) {
    int x, y;
    if (!toScreen(p, x, y)) { delay(5); return; }
    if (x >= BTN_X && x < BTN_X + BTN_W && y >= BTN_Y && y < BTN_Y + BTN_H) {   // CLEAR
      drawTouchPage();
      while (ts.touched()) delay(10);
      lastX = -1;
      return;
    }
    if (x < 40 && y < 40) {   // hold top-left 3 s -> recalibrate
      if (!holdStart) holdStart = millis();
      if (millis() - holdStart > 3000) { holdStart = 0; while (ts.touched()) delay(10); calibrate(); drawTouchPage(); lastX = -1; return; }
    } else holdStart = 0;
    if (lastX >= 0 && abs(x - lastX) < 40 && abs(y - lastY) < 40) {   // smooth line between samples
      for (int o = -1; o <= 1; o++) { tft.drawLine(lastX + o, lastY, x + o, y, ILI9341_CYAN); tft.drawLine(lastX, lastY + o, x, y + o, ILI9341_CYAN); }
    } else {
      tft.fillCircle(x, y, 2, ILI9341_CYAN);
    }
    lastX = x; lastY = y;
  } else {
    holdStart = 0;
    lastX = -1;
  }
  delay(4);
}
