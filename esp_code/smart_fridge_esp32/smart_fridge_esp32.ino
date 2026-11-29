#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <WebServer.h>
#include <time.h>
#include "esp_camera.h"
#include "secrets.h"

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
#define WIFI_LED_PIN        42  // Green Wi-Fi Status LED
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

LiquidCrystal_I2C* lcd = nullptr;
byte lcdAddress        = 0x27;
bool lcdFound          = false;
bool lcdBacklightOn    = true;
uint32_t lastActivityTime = 0;
const uint32_t LCD_TIMEOUT_MS = 30000;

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
void deinitCamera();

void enterIdlePowerMode() {
  deinitCamera();
  WiFi.setSleep(true);
}

void enterActivePowerMode() {
  WiFi.setSleep(false);
}

static void pcfSendNibble(uint8_t nibble, uint8_t bl) {
  Wire.beginTransmission(lcdAddress);
  Wire.write(nibble | bl);         // Data setup with En LOW
  Wire.endTransmission();
  delayMicroseconds(2);
  Wire.beginTransmission(lcdAddress);
  Wire.write(nibble | bl | 0x04);  // En HIGH
  Wire.endTransmission();
  delayMicroseconds(2);
  Wire.beginTransmission(lcdAddress);
  Wire.write(nibble | bl);         // En LOW (latch nibble)
  Wire.endTransmission();
  delayMicroseconds(60);
}

void resyncLcd() {
  if (!lcdFound || !lcd) return;
  uint8_t bl = lcdBacklightOn ? 0x08 : 0x00;
  // Fast 5 ms HD44780 4-bit nibble re-sync without calling Wire.begin()
  pcfSendNibble(0x30, bl);
  delay(5);
  pcfSendNibble(0x30, bl);
  delayMicroseconds(200);
  pcfSendNibble(0x30, bl);
  delayMicroseconds(200);
  pcfSendNibble(0x20, bl);
  lcd->command(0x28);  // 4-bit, 2-line, 5x8
  lcd->command(0x0C);  // Display ON, cursor OFF
  lcd->command(0x06);  // Entry mode: left-to-right
}

void wakeDisplay() {
  lastActivityTime = millis();
  if (!lcdBacklightOn && lcdFound && lcd) {
    lcd->backlight();
    lcdBacklightOn = true;
  }
}

void lcdPrint(const char* line1, const char* line2) {
  Serial.printf("[LCD] %s | %s\n", line1, line2);
  if (!lcdFound || !lcd) return;
  wakeDisplay();
  char buf1[17], buf2[17];
  snprintf(buf1, sizeof(buf1), "%-16s", line1);
  snprintf(buf2, sizeof(buf2), "%-16s", line2);
  lcd->setCursor(0, 0); lcd->print(buf1);
  lcd->setCursor(0, 1); lcd->print(buf2);
}

void showFridgePrompt() {
  currentState = STATE_IDLE_FRIDGE;
  digitalWrite(ILLUM_LED_PIN, LOW);
  neopixelWrite(RGB_FLASH_PIN, 0, 0, 0);
  enterIdlePowerMode();
  resyncLcd();

  if (WiFi.status() == WL_CONNECTED) {
    lcdPrint("     FRIDGE     ", "SELECT IN / OUT ");
  } else {
    lcdPrint(" FRIDGE (NO WF) ", "SELECT IN / OUT ");
  }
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
    lcdPrint("CAMERA FAILED!", "CHECK SENSOR");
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

void deinitCamera() {
  if (!isCameraInitialized) return;
  esp_camera_deinit();
  isCameraInitialized = false;
}

// ================= CLOUD UPLOADER =================
bool uploadToSupabase(uint8_t* imageBuffer, size_t imageLen, const char* actionType) {
  struct tm timeinfo;
  char filename[64];

  if (getLocalTime(&timeinfo, 100)) {
    snprintf(filename, sizeof(filename), "%s_%04d%02d%02d_%02d%02d%02d_%04x.jpg",
             actionType,
             timeinfo.tm_year + 1900, timeinfo.tm_mon + 1, timeinfo.tm_mday,
             timeinfo.tm_hour, timeinfo.tm_min, timeinfo.tm_sec,
             (unsigned int)(esp_random() & 0xFFFF));
  } else {
    snprintf(filename, sizeof(filename), "%s_%lu_%04x.jpg",
             actionType, (unsigned long)millis(), (unsigned int)(esp_random() & 0xFFFF));
  }

  char url[320];
  snprintf(url, sizeof(url), "%s/storage/v1/object/%s/%s",
           SUPABASE_URL, STORAGE_BUCKET, filename);

  Serial.printf("[CLOUD] Uploading %s (%u bytes)...\n", filename, (unsigned int)imageLen);

  for (int attempt = 1; attempt <= 3; attempt++) {
    if (WiFi.status() != WL_CONNECTED) {
      Serial.printf("[CLOUD] Reconnecting Wi-Fi (attempt %d)...\n", attempt);
      WiFi.disconnect();
      WiFi.reconnect();
      uint32_t tStart = millis();
      while (WiFi.status() != WL_CONNECTED && (millis() - tStart < 4000)) delay(100);
      if (WiFi.status() != WL_CONNECTED) {
        delay(300);
        continue;
      }
    }

    WiFiClientSecure client;
    client.setInsecure();
    client.setHandshakeTimeout(10);

    HTTPClient http;
    http.setConnectTimeout(8000);
    http.setTimeout(15000);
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

// ================= LOCAL WEB PREVIEW =================
void handleRoot() {
  wakeDisplay();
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
  lcdPrint("CAPTURING...", "HOLD STILL");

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
    lcdPrint("CAPTURE FAILED!", "PLEASE TRY AGAIN");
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

  lcdPrint("UPLOADING...", "SENDING CLOUD");
  bool uploaded = cached
    ? uploadToSupabase(lastPhotoBuffer, lastPhotoLen, actionType)
    : uploadToSupabase(fb->buf, fb->len, actionType);

  if (fb != nullptr) esp_camera_fb_return(fb);

  if (uploaded) {
    soundPositiveUpload();
    lcdPrint("UPLOAD COMPLETE!", "SAVED TO CLOUD  ");
    delay(1500);
  } else {
    soundNegativeUpload();
    if (WiFi.status() == WL_CONNECTED) {
      lcdPrint(" UPLOAD FAILED! ", "PLEASE TRY AGAIN");
    } else {
      lcdPrint("NO WI-FI ACCESS!", "PLEASE TRY AGAIN");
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
  delay(50);
  const byte lcdCandidates[] = {0x27, 0x3F};
  lcdAddress = 0x27;
  for (byte addr : lcdCandidates) {
    Wire.beginTransmission(addr);
    if (Wire.endTransmission() == 0) {
      lcdAddress = addr;
      lcdFound = true;
      Serial.printf("[LCD] Found at 0x%02X\n", addr);
      break;
    }
  }
  if (!lcdFound) {
    Serial.println("[LCD] Not found at 0x27 or 0x3F! Scanning bus...");
    for (byte a = 1; a < 127; a++) {
      Wire.beginTransmission(a);
      if (Wire.endTransmission() == 0) {
        Serial.printf("[I2C] Device responded at 0x%02X\n", a);
      }
    }
  }

  if (lcdFound) {
    lcd = new LiquidCrystal_I2C(lcdAddress, 16, 2);
    lcd->init();
    Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN, 40000);
    lcdBacklightOn = true;
    resyncLcd();
    lcd->backlight();
    lcd->clear();
    lastActivityTime = millis();
    lcdPrint("SMART FRIDGE", "CONNECTING WF...");
    Serial.println("[LCD] Init complete.");
  }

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
    digitalWrite(WIFI_LED_PIN, HIGH);
    configTime(6 * 3600, 0, "pool.ntp.org", "time.google.com");
    lcdPrint("WIFI CONNECTED! ", WiFi.localIP().toString().c_str());
    tone(BUZZER_PIN, 2400, 100);
    delay(1500);
  } else {
    digitalWrite(WIFI_LED_PIN, LOW);
    lcdPrint("WIFI FAILED!    ", "OFFLINE MODE    ");
    tone(BUZZER_PIN, 500, 300);
    for (int i = 0; i < 5; i++) {
      digitalWrite(WIFI_LED_PIN, HIGH); delay(120);
      digitalWrite(WIFI_LED_PIN, LOW);  delay(120);
    }
  }

  server.on("/", handleRoot);
  server.on("/photo.jpg", handlePhotoJpg);
  server.begin();

  showFridgePrompt();
}

void handleButton(int pin, int& lastReading, int& btnState, uint32_t& lastDebounce,
                  SystemState readyState, const char* readyLine1, const char* actionType,
                  uint32_t now) {
  int reading = digitalRead(pin);
  if (reading != lastReading) lastDebounce = now;
  if ((now - lastDebounce) > debounceDelay) {
    if (reading != btnState) {
      btnState = reading;
      if (btnState == LOW && !isCapturing) {
        wakeDisplay();
        soundButtonClick();
        if (currentState != readyState) {
          currentState = readyState;
          enterActivePowerMode();
          lcdPrint(readyLine1, "CLICK TO CAPTURE");
          initCamera();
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
  server.handleClient();
  uint32_t now = millis();

  if (lcdBacklightOn && (now - lastActivityTime > LCD_TIMEOUT_MS)) {
    if (lcdFound && lcd) {
      lcd->noBacklight();
      lcdBacklightOn = false;
    }
    if (currentState != STATE_IDLE_FRIDGE) showFridgePrompt();
  }

  if (now - lastWiFiPollTime > 3000) {
    lastWiFiPollTime = now;
    digitalWrite(WIFI_LED_PIN, (WiFi.status() == WL_CONNECTED) ? HIGH : LOW);
  }

  handleButton(INPUT_BUTTON_PIN, lastInputReading, inputBtnState, lastInputDebounceTime,
               STATE_INPUT_READY, "INPUT CAM READY", "input", now);
  handleButton(OUTPUT_BUTTON_PIN, lastOutputReading, outputBtnState, lastOutputDebounceTime,
               STATE_OUTPUT_READY, "OUTPUT CAM READY", "output", now);

  delay(!lcdBacklightOn ? 40 : 15);
}
