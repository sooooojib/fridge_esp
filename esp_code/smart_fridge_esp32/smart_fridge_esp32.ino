#include <Wire.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <WebServer.h>
#include <time.h>
#include "esp_camera.h"
#include "esp_task_wdt.h"
#include "secrets.h"
#include <SPI.h>
#include <Preferences.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ILI9341.h>
#include <XPT2046_Touchscreen.h>
#include <ArduinoJson.h>
#include <vector>
#include "barlow_fonts.h"   // screen fonts (Barlow, open font licence)

// 1 = SENSOR ONLY: display shows just the fridge air sensor (temp, humidity, gas).
//     Camera, buttons, Wi-Fi and uploads are switched off.   0 = normal smart fridge.
// The 2.8" touch display code is in tft_ui.ino.
#define SENSOR_ONLY_MODE 0

// ================= USER CONFIGURATION =================
const char* WIFI_SSID       = SECRET_WIFI_SSID;
const char* WIFI_PASS       = SECRET_WIFI_PASS;

const char* SUPABASE_URL    = SECRET_SUPABASE_URL;
const char* SUPABASE_KEY    = SECRET_SUPABASE_KEY;
const char* STORAGE_BUCKET  = "Photos";

WebServer server(80);

// ================= PIN DEFINITIONS =================
#define I2C_SDA_PIN         1
#define I2C_SCL_PIN         40

#define INPUT_BUTTON_PIN    21  // Input Camera Button
#define OUTPUT_BUTTON_PIN   14  // Output Camera Button

#define ILLUM_LED_PIN       41  // White Straw-Hat LED (via 2N2222 Base)
#define RGB_FLASH_PIN       48  // Onboard WS2812 Smart RGB LED (kept OFF during capture)
#define WIFI_LED_PIN        42  // old Wi-Fi LED: not used any more (kept off); the screen shows Wi-Fi
#define BUZZER_PIN          3   // Passive Piezo Buzzer on GPIO 3

// OV3660 Hardware Pinout
#define PWDN_GPIO_NUM       -1
#define RESET_GPIO_NUM      -1
#define XCLK_GPIO_NUM       15
#define SIOD_GPIO_NUM        4
#define SIOC_GPIO_NUM        5
#define Y9_GPIO_NUM         16
#define Y8_GPIO_NUM         17
#define Y7_GPIO_NUM         18
#define Y6_GPIO_NUM         12
#define Y5_GPIO_NUM         10
#define Y4_GPIO_NUM          8
#define Y3_GPIO_NUM          9
#define Y2_GPIO_NUM         11
#define VSYNC_GPIO_NUM       6
#define HREF_GPIO_NUM        7
#define PCLK_GPIO_NUM       13

// ================= CAPTURE TUNING & GLOBAL STATE =================
const uint32_t AEC_SETTLE_MS     = 500;
const int      MIN_WARMUP_FRAMES = 6;
const uint32_t WARMUP_TIMEOUT_MS = 1100;

enum SystemState {
  STATE_IDLE_FRIDGE,
  STATE_INPUT_READY,
  STATE_OUTPUT_READY
};

SystemState currentState = STATE_IDLE_FRIDGE;
bool isCameraInitialized = false;
bool isCapturing         = false;

uint32_t lastActivityTime = 0;
const uint32_t READY_TIMEOUT_MS = 30000;   // "Put food in" screen goes back home after 30 s

uint8_t* lastPhotoBuffer = nullptr;
size_t lastPhotoLen      = 0;

int lastInputReading = HIGH;
int inputBtnState    = HIGH;
uint32_t lastInputDebounceTime = 0;

int lastOutputReading = HIGH;
int outputBtnState    = HIGH;
uint32_t lastOutputDebounceTime = 0;
const uint32_t debounceDelay = 50;

uint32_t lastWiFiPollTime = 0;

// ================= SOUND ROUTINES =================
void soundButtonClick() { tone(BUZZER_PIN, 2400, 40); }
void soundCaptureBuzz() { tone(BUZZER_PIN, 2200, 90); }
void soundPositiveUpload() {
  tone(BUZZER_PIN, 1800, 70); delay(90); tone(BUZZER_PIN, 2600, 140);
}
void soundNegativeUpload() {
  tone(BUZZER_PIN, 600, 140); delay(160); tone(BUZZER_PIN, 400, 240);
}

// ================= DISPLAY & POWER ROUTINES =================
void setCameraStandby(bool standby) {
  if (!isCameraInitialized) return;
  sensor_t *s = esp_camera_sensor_get();
  if (s != nullptr) {
    // OV3660 register 0x3008 bit 6 (0x40) = Software Power Down (keeps DMA intact without GDMA reinit lockups)
    s->set_reg(s, 0x3008, 0x40, standby ? 0x40 : 0x00);
    if (!standby) delay(30);
  }
}

void enterIdlePowerMode() {
  setCameraStandby(true);
  WiFi.setSleep(true);
}

void enterActivePowerMode() {
  WiFi.setSleep(false);
  setCameraStandby(false);
}

// ================= FRIDGE AIR SENSOR (ENS160 gas + AHT21 temp/humidity) =================
// I2C wires: VIN->3V3, GND->GND, SDA->GPIO1, SCL->GPIO40 (ADD/CS/INT unconnected).
// Small built-in driver, no extra libraries needed.
#define AHT21_ADDR 0x38
uint8_t  ens160Addr  = 0;          // 0x53 or 0x52 once found
bool     aht21Found  = false;
float    fridgeTempC = NAN, fridgeHumidity = NAN;
uint8_t  airAqi = 0, airValidity = 3;   // AQI 1 (excellent) .. 5 (very bad); validity 0 = normal
uint16_t airTvocPpb = 0, airEco2Ppm = 0;
uint32_t lastSensorRead = 0, ahtTriggerTime = 0;
bool     ahtMeasuring = false;
const uint32_t SENSOR_PERIOD_MS = 5000;
// Heater cycling: the ENS160 gas heater warms the board, so the AHT21 reads several degrees too high.
// Cycle: heater OFF 2 min (board cools, temperature is read at the end) -> heater ON 8 min (3 min gas
// warm-up, then valid gas readings). The display always shows the last good temperature and gas values.
#define HEATER_CYCLING 1
const uint32_t HEATER_OFF_MS  = 120000;   // heater off
const uint32_t HEATER_COOL_MS = 90000;    // trust temperature only after this long with heater off
const uint32_t HEATER_ON_MS   = 480000;   // heater on (gas sensing)
bool     heaterOn = true, gasEverValid = false, firstTempPending = true;
uint8_t  lastRawStatus = 0;
uint32_t ahtBadReads = 0, ahtGoodReads = 0;
uint32_t heaterPhaseStart = 0;
float    rawTempC = NAN, rawHumidity = NAN;   // latest AHT21 reading (may include heater warmth)

void setGasHeater(bool on, uint32_t now) {
  uint8_t mode = on ? 0x02 : 0x01;   // 0x02 standard (heater on), 0x01 idle (heater off)
  if (ens160Addr) { Wire.beginTransmission(ens160Addr); Wire.write(0x10); Wire.write(mode); Wire.endTransmission(); }
  heaterOn = on;
  heaterPhaseStart = now;
  Serial.printf("[SENSOR] gas heater %s\n", on ? "ON (gas sensing)" : "OFF (cooling for temperature)");
}

static bool i2cWriteReg(uint8_t addr, uint8_t reg, const uint8_t* data, uint8_t n) {
  Wire.beginTransmission(addr);
  Wire.write(reg);
  for (uint8_t i = 0; i < n; i++) Wire.write(data[i]);
  return Wire.endTransmission() == 0;
}

static bool i2cReadReg(uint8_t addr, uint8_t reg, uint8_t* out, uint8_t n) {
  Wire.beginTransmission(addr);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(addr, n) != n) return false;
  for (uint8_t i = 0; i < n; i++) out[i] = Wire.read();
  return true;
}

void initAirSensor() {
  // AHT21: calibrate if needed
  Wire.beginTransmission(AHT21_ADDR);
  if (Wire.endTransmission() == 0) {
    aht21Found = true;
    Wire.requestFrom((uint8_t)AHT21_ADDR, (uint8_t)1);
    uint8_t st = Wire.available() ? Wire.read() : 0;
    if ((st & 0x08) == 0) {
      Wire.beginTransmission(AHT21_ADDR);
      Wire.write(0xBE); Wire.write(0x08); Wire.write(0x00);
      Wire.endTransmission();
      delay(15);
    }
  }
  // ENS160: check PART_ID (0x0160), then STANDARD mode
  const uint8_t candidates[] = {0x53, 0x52};
  for (uint8_t a : candidates) {
    uint8_t id[2];
    if (i2cReadReg(a, 0x00, id, 2) && (id[0] | (id[1] << 8)) == 0x0160) { ens160Addr = a; break; }
  }
  if (ens160Addr) {
    // Full init, same sequence as the ESPHome reference driver:
    // reset -> idle -> clear command/GPR -> read firmware version -> standard (gas sensing)
    uint8_t b;
    b = 0xF0; i2cWriteReg(ens160Addr, 0x10, &b, 1); delay(20);    // OPMODE reset
    b = 0x01; i2cWriteReg(ens160Addr, 0x10, &b, 1); delay(20);    // OPMODE idle
    b = 0x00; i2cWriteReg(ens160Addr, 0x12, &b, 1); delay(11);    // COMMAND nop
    b = 0xCC; i2cWriteReg(ens160Addr, 0x12, &b, 1); delay(11);    // COMMAND clear GPR
    b = 0x0E; i2cWriteReg(ens160Addr, 0x12, &b, 1); delay(11);    // COMMAND get firmware version
    uint8_t ver[3] = {0, 0, 0};
    i2cReadReg(ens160Addr, 0x4C, ver, 3);
    b = 0x02; i2cWriteReg(ens160Addr, 0x10, &b, 1); delay(20);    // OPMODE standard
    uint8_t mode = 0, st = 0;
    i2cReadReg(ens160Addr, 0x10, &mode, 1);
    i2cReadReg(ens160Addr, 0x20, &st, 1);
    Serial.printf("[SENSOR] ENS160 firmware %u.%u.%u, opmode=0x%02X (want 0x02), status=0x%02X validity=%u\n",
                  ver[0], ver[1], ver[2], mode, st, (st >> 2) & 3);
  }
  Serial.printf("[SENSOR] AHT21 %s, ENS160 %s (0x%02X)\n", aht21Found ? "found" : "NOT found",
                ens160Addr ? "found" : "NOT found", ens160Addr);
}

// Non-blocking: trigger the AHT21, read everything ~100 ms later.
void updateAirSensor(uint32_t now) {
  if (!aht21Found && !ens160Addr) return;
  if (!ahtMeasuring && now - lastSensorRead >= SENSOR_PERIOD_MS) {
    lastSensorRead = now;
    if (aht21Found) {
      Wire.beginTransmission(AHT21_ADDR);
      Wire.write(0xAC); Wire.write(0x33); Wire.write(0x00);
      Wire.endTransmission();
    }
    ahtTriggerTime = now;
    ahtMeasuring = true;
    return;
  }
  if (!ahtMeasuring || now - ahtTriggerTime < 100) return;
  ahtMeasuring = false;

  if (aht21Found && Wire.requestFrom((uint8_t)AHT21_ADDR, (uint8_t)7) == 7) {
    uint8_t b[7];
    for (int i = 0; i < 7; i++) b[i] = Wire.read();
    uint8_t crc = 0xFF;   // AHT21 CRC-8 (poly 0x31) over the 6 data bytes: drops readings corrupted on the wires
    for (int i = 0; i < 6; i++) {
      crc ^= b[i];
      for (int k = 0; k < 8; k++) crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ 0x31) : (uint8_t)(crc << 1);
    }
    if ((b[0] & 0x80) == 0 && crc == b[6]) ahtGoodReads++; else ahtBadReads++;
    if ((b[0] & 0x80) == 0 && crc == b[6]) {   // not busy and not corrupted
      uint32_t rawH = ((uint32_t)b[1] << 12) | ((uint32_t)b[2] << 4) | (b[3] >> 4);
      uint32_t rawT = ((uint32_t)(b[3] & 0x0F) << 16) | ((uint32_t)b[4] << 8) | b[5];
      rawHumidity = rawH * 100.0f / 1048576.0f;
      rawTempC    = rawT * 200.0f / 1048576.0f - 50.0f;
      // Trust it only when the board is cool: right after power-on, or after the heater was off long enough
      bool cool = !HEATER_CYCLING || firstTempPending || !ens160Addr ||
                  (!heaterOn && now - heaterPhaseStart >= HEATER_COOL_MS);
      if (rawTempC < -40 || rawTempC > 85 || rawHumidity > 100) cool = false;   // impossible value
      if (cool) { fridgeTempC = rawTempC; fridgeHumidity = rawHumidity; firstTempPending = false; }
    }
  }
  if (ens160Addr) {
    if (!isnan(fridgeTempC)) {   // give the gas sensor the real temperature/humidity
      uint16_t t = (uint16_t)((fridgeTempC + 273.15f) * 64.0f);
      uint16_t h = (uint16_t)(fridgeHumidity * 512.0f);
      uint8_t comp[4] = {(uint8_t)(t & 0xFF), (uint8_t)(t >> 8), (uint8_t)(h & 0xFF), (uint8_t)(h >> 8)};
      i2cWriteReg(ens160Addr, 0x13, comp, 4);
    }
    uint8_t st, d[5];
    if (heaterOn && i2cReadReg(ens160Addr, 0x20, &st, 1) && i2cReadReg(ens160Addr, 0x21, d, 5)) {
      airValidity = (st >> 2) & 0x03;
      lastRawStatus = st;
      // Use readings in normal mode (0) and in 'first start' (2): this board keeps flag 2 on for a long time
      // but still measures. Skip only the 3-min warm-up (1) and invalid output (3).
      if (airValidity == 0 || airValidity == 2) {
        airAqi      = d[0] & 0x07;
        airTvocPpb  = d[1] | (d[2] << 8);
        airEco2Ppm  = d[3] | (d[4] << 8);
        gasEverValid = true;
      }
    }
    if (HEATER_CYCLING && gasEverValid) {   // keep the heater on until the first-start phase is finished
      if (heaterOn && now - heaterPhaseStart >= HEATER_ON_MS)        setGasHeater(false, now);
      else if (!heaterOn && now - heaterPhaseStart >= HEATER_OFF_MS) setGasHeater(true, now);
    }
  }
  const char* v[] = {"ok", "warming up", "first start (~1 h)", "invalid"};
  Serial.printf("[SENSOR] temp=%.1fC humidity=%.0f%% (raw now %.1fC) AQI=%u TVOC=%uppb eCO2=%uppm heater=%s gas=%s status=0x%02X up=%lumin aht ok/bad=%lu/%lu\n",
                fridgeTempC, fridgeHumidity, rawTempC, airAqi, airTvocPpb, airEco2Ppm,
                heaterOn ? "on" : "off", heaterOn ? v[airValidity & 3] : "paused", lastRawStatus, (unsigned long)(now / 60000), (unsigned long)ahtGoodReads, (unsigned long)ahtBadReads);
  uiHomeUpdate();
}

void showFridgePrompt() {
  currentState = STATE_IDLE_FRIDGE;
  digitalWrite(ILLUM_LED_PIN, LOW);
  neopixelWrite(RGB_FLASH_PIN, 0, 0, 0);
  enterIdlePowerMode();
  uiShowHome();
}

// ================= CAMERA SETUP & CALIBRATION =================
bool initCamera() {
  if (isCameraInitialized) return true;

  camera_config_t config = {0};
  config.ledc_channel = LEDC_CHANNEL_4;
  config.ledc_timer   = LEDC_TIMER_2;
  config.pin_d0       = Y2_GPIO_NUM;
  config.pin_d1       = Y3_GPIO_NUM;
  config.pin_d2       = Y4_GPIO_NUM;
  config.pin_d3       = Y5_GPIO_NUM;
  config.pin_d4       = Y6_GPIO_NUM;
  config.pin_d5       = Y7_GPIO_NUM;
  config.pin_d6       = Y8_GPIO_NUM;
  config.pin_d7       = Y9_GPIO_NUM;
  config.pin_xclk     = XCLK_GPIO_NUM;
  config.pin_pclk     = PCLK_GPIO_NUM;
  config.pin_vsync    = VSYNC_GPIO_NUM;
  config.pin_href     = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn     = PWDN_GPIO_NUM;
  config.pin_reset    = RESET_GPIO_NUM;

  config.xclk_freq_hz = 16000000;
  config.pixel_format = PIXFORMAT_JPEG;
  config.frame_size   = FRAMESIZE_HD;
  config.jpeg_quality = 10;
  config.fb_count     = 2;
  config.fb_location  = CAMERA_FB_IN_PSRAM;
  config.grab_mode    = CAMERA_GRAB_LATEST;

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("[CAMERA] Init error: 0x%x\n", err);
    uiShowStatus(2, "Camera problem", "Check the camera cable");
    return false;
  }

  sensor_t *s = esp_camera_sensor_get();
  if (s != nullptr) {
    s->set_vflip(s, 1);
    s->set_hmirror(s, 0);
    s->set_exposure_ctrl(s, 1);
    s->set_aec2(s, 1);
    s->set_ae_level(s, 2);
    s->set_gain_ctrl(s, 1);
    s->set_gainceiling(s, GAINCEILING_8X);
    s->set_denoise(s, 4);
    s->set_brightness(s, 1);
    s->set_contrast(s, 1);
    s->set_sharpness(s, 2);
    s->set_saturation(s, 1);
    s->set_whitebal(s, 1);
    s->set_awb_gain(s, 1);
    s->set_wb_mode(s, 0);
    s->set_bpc(s, 1);
    s->set_wpc(s, 1);
    s->set_dcw(s, 1);
    s->set_raw_gma(s, 1);
    s->set_lenc(s, 1);
  }

  isCameraInitialized = true;
  return true;
}

// ================= CLOUD UPLOADER =================
// Photo file name, e.g. input_20261209_134012_9bf4.jpg (the AI result row gets the same name)
void makePhotoName(const char* actionType, char* filename, size_t n) {
  struct tm timeinfo;
  if (getLocalTime(&timeinfo, 100)) {
    snprintf(filename, n, "%s_%04d%02d%02d_%02d%02d%02d_%04x.jpg",
             actionType,
             timeinfo.tm_year + 1900, timeinfo.tm_mon + 1, timeinfo.tm_mday,
             timeinfo.tm_hour, timeinfo.tm_min, timeinfo.tm_sec,
             (unsigned int)(esp_random() & 0xFFFF));
  } else {
    snprintf(filename, n, "%s_%lu_%04x.jpg",
             actionType, (unsigned long)millis(), (unsigned int)(esp_random() & 0xFFFF));
  }
}

bool uploadToSupabase(uint8_t* imageBuffer, size_t imageLen, const char* filename) {

  char url[320];
  snprintf(url, sizeof(url), "%s/storage/v1/object/%s/%s",
           SUPABASE_URL, STORAGE_BUCKET, filename);

  Serial.printf("[CLOUD] Uploading %s (%u bytes)...\n", filename, (unsigned int)imageLen);

  for (int attempt = 1; attempt <= 2; attempt++) {
    esp_task_wdt_reset();
    if (WiFi.status() != WL_CONNECTED) {
      Serial.printf("[CLOUD] Reconnecting Wi-Fi (attempt %d)...\n", attempt);
      WiFi.reconnect();
      uint32_t tStart = millis();
      while (WiFi.status() != WL_CONNECTED && (millis() - tStart < 2500)) {
        delay(100);
        esp_task_wdt_reset();
      }
      if (WiFi.status() != WL_CONNECTED) {
        delay(200);
        continue;
      }
    }

    WiFiClientSecure client;
    client.setInsecure();
    client.setHandshakeTimeout(5);

    HTTPClient http;
    http.setConnectTimeout(4000);
    http.setTimeout(8000);
    http.setReuse(false);

    if (!http.begin(client, url)) {
      delay(200);
      continue;
    }

    http.addHeader("apikey", SUPABASE_KEY);
    http.addHeader("Authorization", String("Bearer ") + SUPABASE_KEY);
    http.addHeader("Content-Type", "image/jpeg");
    http.addHeader("x-upsert", "true");

    int httpCode = http.POST(imageBuffer, imageLen);
    Serial.printf("[CLOUD] Attempt %d: HTTP %d\n", attempt, httpCode);

    bool success = (httpCode == 200 || httpCode == 201);
    http.end();
    client.stop();

    if (success) return true;
    if (httpCode == 401 || httpCode == 403 || httpCode == 404) break;
    delay(300);
  }
  return false;
}

// ================= USB UPLOAD (laptop bridge: esp_code/usb_bridge.py) =================
// If the laptop bridge answers over the USB cable, the photo is sent through it
// (the laptop uploads to Supabase). Otherwise the normal Wi-Fi upload is used.
#define USB_UPLOAD_ENABLED 1

// 1 = got a line starting with okPrefix, 0 = got "@@ERR", -1 = timeout
int waitForBridgeLine(const char* okPrefix, uint32_t timeoutMs) {
  char line[48];
  size_t n = 0;
  uint32_t t0 = millis();
  while (millis() - t0 < timeoutMs) {
    esp_task_wdt_reset();
    while (Serial.available()) {
      char c = (char)Serial.read();
      if (c == '\n' || c == '\r') {
        line[n] = 0;
        if (n > 0) {
          if (strncmp(line, okPrefix, strlen(okPrefix)) == 0) return 1;
          if (strncmp(line, "@@ERR", 5) == 0) return 0;
        }
        n = 0;
      } else if (n < sizeof(line) - 1) {
        line[n++] = c;
      }
    }
    delay(5);
  }
  return -1;
}

bool uploadViaUsb(uint8_t* imageBuffer, size_t imageLen, const char* actionType, const char* filename) {
  while (Serial.available()) Serial.read();
  Serial.print("\n@@HELLO\n");
  if (waitForBridgeLine("@@READY", 1500) != 1) {
    Serial.println("[USB] No laptop bridge, using Wi-Fi");
    return false;
  }
  Serial.printf("\n@@IMG %s %u %s\n", actionType, (unsigned int)imageLen, filename);
  size_t sent = 0;
  while (sent < imageLen) {
    size_t chunk = imageLen - sent;
    if (chunk > 1024) chunk = 1024;
    Serial.write(imageBuffer + sent, chunk);
    sent += chunk;
    esp_task_wdt_reset();
  }
  Serial.flush();
  Serial.print("\n@@END\n");
  int r = waitForBridgeLine("@@OK", 20000);
  Serial.printf("[USB] Upload %s\n", r == 1 ? "OK" : "FAILED");
  return r == 1;
}

// ================= LOCAL WEB PREVIEW =================
void handleRoot() {
  lastActivityTime = millis();
  if (lastPhotoLen == 0 || lastPhotoBuffer == nullptr) {
    server.send(200, "text/html",
      "<!DOCTYPE html><html><body style='font-family:sans-serif;text-align:center;padding:40px;background:#141414;color:#eee;'>"
      "<h2>Smart Fridge Camera</h2><p>No photo captured yet. Press Input or Output to take a shot.</p></body></html>");
    return;
  }

  String html = "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width, initial-scale=1.0'>";
  html += "<style>body{font-family:sans-serif;text-align:center;background:#141414;color:#eee;padding:20px;}";
  html += "img{max-width:92%;height:auto;border-radius:10px;margin-top:16px;}";
  html += "</style></head><body>";
  html += "<h2>Latest Fridge Capture (720p HD)</h2><img src='/photo.jpg' /><br></body></html>";

  server.send(200, "text/html", html);
}

void handlePhotoJpg() {
  if (lastPhotoLen == 0 || lastPhotoBuffer == nullptr) {
    server.send(404, "text/plain", "No image stored");
    return;
  }

  server.setContentLength(lastPhotoLen);
  server.send(200, "image/jpeg", "");

  WiFiClient client = server.client();
  size_t bytesLeft = lastPhotoLen;
  size_t offset = 0;
  const size_t chunkSize = 2048;

  while (bytesLeft > 0 && client.connected()) {
    size_t currentChunk = (bytesLeft > chunkSize) ? chunkSize : bytesLeft;
    client.write(lastPhotoBuffer + offset, currentChunk);
    offset += currentChunk;
    bytesLeft -= currentChunk;
  }
}

// ================= FLASH CAPTURE ROUTINE =================
void capturePhoto(const char* actionType) {
  if (isCapturing) return;

  if (!isCameraInitialized && !initCamera()) {
    soundNegativeUpload();
    delay(1500);
    showFridgePrompt();
    return;
  }

  isCapturing = true;
  setCameraStandby(false);
  uiShowStatus(3, "Taking the photo", "Hold still");

  // External white straw-hat LED only
  digitalWrite(ILLUM_LED_PIN, HIGH);

  // Flush the 2 stale dark pre-flash buffers queued in PSRAM
  for (int i = 0; i < 2; i++) {
    camera_fb_t* stale_fb = esp_camera_fb_get();
    if (stale_fb) esp_camera_fb_return(stale_fb);
  }

  // Drain lit warm-up frames until AEC/AWB settle under the flash
  uint32_t warmStart = millis();
  int warmFrames = 0;
  while (warmFrames < MIN_WARMUP_FRAMES || (millis() - warmStart) < AEC_SETTLE_MS) {
    esp_task_wdt_reset();
    camera_fb_t* warmup_fb = esp_camera_fb_get();
    if (warmup_fb) esp_camera_fb_return(warmup_fb);
    warmFrames++;
    delay(25);
    if (millis() - warmStart > WARMUP_TIMEOUT_MS) break;
  }

  camera_fb_t* fb = esp_camera_fb_get();
  digitalWrite(ILLUM_LED_PIN, LOW);

  if (!fb) {
    soundNegativeUpload();
    uiShowStatus(2, "Photo failed", "Please try again");
    delay(2000);
    showFridgePrompt();
    isCapturing = false;
    return;
  }

  soundCaptureBuzz();

  if (lastPhotoBuffer != nullptr) {
    free(lastPhotoBuffer);
    lastPhotoBuffer = nullptr;
    lastPhotoLen = 0;
  }
  lastPhotoBuffer = (uint8_t*)ps_malloc(fb->len);
  bool cached = (lastPhotoBuffer != nullptr);
  if (cached) {
    memcpy(lastPhotoBuffer, fb->buf, fb->len);
    lastPhotoLen = fb->len;
    esp_camera_fb_return(fb);
    fb = nullptr;
  }

  uiShowStatus(3, "Sending the photo", "The AI is checking your food");
  uint8_t* photoBuf = cached ? lastPhotoBuffer : fb->buf;
  size_t photoLen = cached ? lastPhotoLen : fb->len;
  char photoName[64];
  makePhotoName(actionType, photoName, sizeof(photoName));
  bool uploaded = USB_UPLOAD_ENABLED && uploadViaUsb(photoBuf, photoLen, actionType, photoName);
  if (!uploaded) uploaded = uploadToSupabase(photoBuf, photoLen, photoName);

  if (fb != nullptr) esp_camera_fb_return(fb);

  if (uploaded) {
    soundPositiveUpload();
    // wait for the AI result on the screen (review.ino) instead of going home
    currentState = STATE_IDLE_FRIDGE;
    digitalWrite(ILLUM_LED_PIN, LOW);
    enterIdlePowerMode();
    isCapturing = false;
    startAiWait(photoName, strcmp(actionType, "input") == 0);
    return;
  } else {
    soundNegativeUpload();
    if (WiFi.status() == WL_CONNECTED) {
      uiShowStatus(2, "Sending failed", "Please try again");
    } else {
      uiShowStatus(2, "No Wi-Fi", "Please try again");
    }
    delay(2200);
  }

  showFridgePrompt();
  isCapturing = false;
}

// ================= SETUP =================
void setup() {
  Serial.begin(115200);
  setCpuFrequencyMhz(160);

  pinMode(INPUT_BUTTON_PIN, INPUT_PULLUP);
  pinMode(OUTPUT_BUTTON_PIN, INPUT_PULLUP);

  pinMode(ILLUM_LED_PIN, OUTPUT);
  digitalWrite(ILLUM_LED_PIN, LOW);

  neopixelWrite(RGB_FLASH_PIN, 0, 0, 0);

  pinMode(WIFI_LED_PIN, OUTPUT);
  digitalWrite(WIFI_LED_PIN, LOW);

  tone(BUZZER_PIN, 2000, 100);

  Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN, 40000);
  Wire.setTimeOut(20);
  delay(50);
  uiBegin();
  lastActivityTime = millis();
  uiShowStatus(3, "Starting up", "Connecting to Wi-Fi...");

  initAirSensor();
#if SENSOR_ONLY_MODE
  WiFi.mode(WIFI_OFF);
  if (!aht21Found && !ens160Addr) { uiShowStatus(2, "Sensor not found", "Check the wires"); delay(3000); }
  uiShowHome();
  return;   // skip camera, Wi-Fi, web server
#endif
  initCamera();

  WiFi.disconnect(true, true);
  delay(100);

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.setTxPower(WIFI_POWER_17dBm);
  WiFi.begin(WIFI_SSID, WIFI_PASS);

  int retries = 0;
  while (WiFi.status() != WL_CONNECTED && retries < 30) {
    delay(400);
    retries++;
  }

  if (WiFi.status() == WL_CONNECTED) {
    configTime(6 * 3600, 0, "pool.ntp.org", "time.google.com");
    uiShowStatus(0, "Wi-Fi connected", WiFi.localIP().toString().c_str());
    tone(BUZZER_PIN, 2400, 100);
    delay(1500);
  } else {
    uiShowStatus(1, "No Wi-Fi", "Working offline for now");
    tone(BUZZER_PIN, 500, 300);
    delay(1500);
  }

  server.on("/", handleRoot);
  server.on("/photo.jpg", handlePhotoJpg);
  server.begin();

  esp_task_wdt_config_t twdt_cfg = {
    .timeout_ms = 30000,
    .idle_core_mask = 0,
    .trigger_panic = true,
  };
  if (esp_task_wdt_reconfigure(&twdt_cfg) == ESP_ERR_INVALID_STATE) {
    esp_task_wdt_init(&twdt_cfg);
  }
  esp_task_wdt_add(NULL);

  showFridgePrompt();
}

void handleButton(int pin, int& lastReading, int& btnState, uint32_t& lastDebounce,
                  SystemState readyState, const char* actionType,
                  uint32_t now) {
  int reading = digitalRead(pin);
  if (reading != lastReading) lastDebounce = now;
  if ((now - lastDebounce) > debounceDelay) {
    if (reading != btnState) {
      btnState = reading;
      if (btnState == LOW && !isCapturing) {
        lastActivityTime = now;
        if (reviewBusy()) reviewCancel();   // a button press leaves the AI review (the photo stays pending)
        soundButtonClick();
        if (currentState != readyState) {
          currentState = readyState;
          enterActivePowerMode();
          uiShowReady(readyState == STATE_INPUT_READY);
          if (!isCameraInitialized) initCamera();
        } else {
          enterActivePowerMode();
          capturePhoto(actionType);
        }
      }
    }
  }
  lastReading = reading;
}

// ================= MAIN LOOP =================
void loop() {
#if SENSOR_ONLY_MODE
  {
    uint32_t now = millis();
    updateAirSensor(now);
    uiLoop(now);
    delay(20);
    return;
  }
#endif
  esp_task_wdt_reset();
  server.handleClient();
  uint32_t now = millis();

  if (currentState != STATE_IDLE_FRIDGE && now - lastActivityTime > READY_TIMEOUT_MS) showFridgePrompt();

  if (now - lastWiFiPollTime > 3000) {
    lastWiFiPollTime = now;
    bool wifiUp = (WiFi.status() == WL_CONNECTED);
    static bool clockStarted = false;   // Wi-Fi came up after boot: start the clock (NTP) once
    if (wifiUp && !clockStarted) { clockStarted = true; configTime(6 * 3600, 0, "pool.ntp.org", "time.google.com"); }
  }

  handleButton(INPUT_BUTTON_PIN, lastInputReading, inputBtnState, lastInputDebounceTime,
               STATE_INPUT_READY, "input", now);
  handleButton(OUTPUT_BUTTON_PIN, lastOutputReading, outputBtnState, lastOutputDebounceTime,
               STATE_OUTPUT_READY, "output", now);

  if (!isCapturing) {
    updateAirSensor(now);
    updateFridgeContents(now);
    reviewLoop(now);
    uiLoop(now);
  }

  delay(15);
}
