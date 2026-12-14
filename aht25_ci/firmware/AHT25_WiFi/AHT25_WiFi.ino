#include <Wire.h>                                      //Последний рабочий
#include <Adafruit_AHTX0.h>
#include <EEPROM.h>
#include <LovyanGFX.hpp>
#include <WiFi.h>
#include <WebServer.h>
#include <Preferences.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"

// ======================= НАСТРОЙКИ =======================
#define AVG_MODE_DEFAULT       true
#define AVG_SAMPLES_DEFAULT    10
#define CYCLE_DELAY_DEFAULT    500
#define USB_MODE_DEFAULT       1 // 0=OFF, 1=ON (timer), 2=ON DEMAND

#define MAX_CYCLE_DELAY        10000
#define CYCLE_DELAY_STEP       100

#define AVG_SAMPLES_MIN        2
#define AVG_SAMPLES_MAX        30
#define AVG_SAMPLES_STEP       1

#define LONG_PRESS_MS          600
#define DEBOUNCE_MS            8
#define REPEAT_DELAY_MS        250
#define REPEAT_RATE_MS         30

// --- Пины SPI дисплея ---
#define TFT_CS                 10
#define TFT_RST                8
#define TFT_DC                 9
#define TFT_MOSI               11
#define TFT_SCLK               13

// --- TCA9548A ---
#define TCA9548A_ADDR          0x70
#define I2C_SDA                4
#define I2C_SCL                5

// --- Кнопки ---
#define BTN_THEME              1
#define BTN_MODE               6
#define BTN_DELAY              7

// --- Геометрия ---
#define SCREEN_W               320
#define SCREEN_H               240
#define TEXT_SIZE_MENU         2
#define HEADER_H               26
#define CHANNEL_ROW_H          25
#define CHANNEL_ROW_Y0         30
#define MENU_ROW_Y0            36
#define MENU_ROW_H             34
#define MENU_ROW_BOX_H         28
#define CHAN_ROW_Y0            32
#define CHAN_ROW_H             22
#define CHAN_ROW_BOX_H         24
#define TEXT_X                 10
#define CHAN_X                 10
#define VALUE_X                75
#define HEADER_X               5
#define HEADER_Y               5
#define MENU_HEADER_Y          5

// --- Прочее ---
#define SERIAL_BAUD            115200
#define STARTUP_DELAY_MS       800
#define SENSOR_INIT_DELAY_MS   50
#define MUX_SWITCH_DELAY_MS    1
#define THRESHOLD_TEMP         0.05f
#define THRESHOLD_HUM          0.1f
#define INIT_LAST_VALUE        (-999)
#define EEPROM_SIZE            1024          // увеличено под калибровку
#define USB_TX_TIMEOUT_MS      20
#define USB_TX_MIN_FREE        64
#define I2C_CLOCK_HZ           100000
#define SETTINGS_MAGIC         0xDEADBEF2    // сменён — структура выросла

// --- Serial Command ---
#define CMD_BUFFER_SIZE        96
#define CMD_PREFIX             "/get_value["
#define CMD_PREFIX_LEN         11
#define CMD_DELIMITER          ','
#define CMD_END_CHAR           ']'
#define CMD_MUTEX_TIMEOUT_MS   100
#define CMD_READ_BUDGET_MS     5             // не дольше 5 мс на чтение за вызов

#define MAX_CALIB_POINTS       5

// --- FreeRTOS ---
#define SENSOR_TASK_STACK      8192
#define SENSOR_TASK_PRIORITY   1
#define SENSOR_TASK_CORE       0
#define SENSOR_TASK_DELAY_MS   100

// ========================================================

// =========================================================
// СТРУКТУРЫ И ENUM
// =========================================================
struct CalibPoint {
  float raw;
  float ref;
};

struct CalibData {
  uint8_t count;
  CalibPoint points[MAX_CALIB_POINTS];
  float humOffsetAH;   // одноточечная подстройка влажности (используется только для H)
};

// Предварительно рассчитанные коэффициенты участков: y = slope*x + intercept.
// Не сохраняются в EEPROM: восстанавливаются один раз при загрузке/изменении точек.
struct CalibSegment { float slope; float intercept; };
CalibSegment tempSegments[8][MAX_CALIB_POINTS - 1];
CalibSegment humSegments[8][MAX_CALIB_POINTS - 1];

struct Settings {
  uint32_t magic;
  bool avgMode;
  bool darkTheme;
  uint16_t cycleDelay;
  uint8_t avgSamples;
  bool useAllChannels;
  bool channelEnabled[8];
  uint8_t avgBufferType;
  uint8_t usbMode;
  CalibData calibTemp[8];
  CalibData calibHum[8];
};

struct Button {
  uint8_t pin;
  bool lastState;
  bool stableState;
  unsigned long lastChange;
  unsigned long pressStart;
  bool longFired;
  unsigned long lastRepeat;
};

enum MenuItem { MI_CYCLE_DELAY = 0, MI_CHANNELS, MI_AVG_SAMPLES, MI_AVG_BUFFER, MI_USB_CSV, MI_WIFI_CFG, MI_COUNT };
#define MENU_VISIBLE_ROWS 5

// =========================================================
// КОНФИГУРАЦИЯ LOVYANGFX
// =========================================================
class LGFX : public lgfx::LGFX_Device {
  lgfx::Panel_ST7789 _panel_instance;
  lgfx::Bus_SPI _bus_instance;
public:
  LGFX(void) {
    {
      auto cfg = _bus_instance.config();
      cfg.spi_host = SPI2_HOST; cfg.spi_mode = 0; cfg.freq_write = 40000000; cfg.freq_read  = 16000000;
      cfg.spi_3wire  = true; cfg.use_lock   = true; cfg.dma_channel = SPI_DMA_CH_AUTO;
      cfg.pin_sclk = TFT_SCLK; cfg.pin_mosi = TFT_MOSI; cfg.pin_miso = -1; cfg.pin_dc   = TFT_DC;
      _bus_instance.config(cfg); _panel_instance.setBus(&_bus_instance);
    }
    {
      auto cfg = _panel_instance.config();
      cfg.pin_cs = TFT_CS; cfg.pin_rst = TFT_RST; cfg.pin_busy = -1;
      cfg.panel_width = 240; cfg.panel_height = 320; cfg.offset_x = 0; cfg.offset_y = 0;
      cfg.offset_rotation = 0; cfg.readable = false; cfg.invert = true; cfg.rgb_order = false;
      cfg.dlen_16bit = false; cfg.bus_shared = false;
      _panel_instance.config(cfg);
    }
    setPanel(&_panel_instance);
  }
};

LGFX tft;
LGFX_Sprite canvas(&tft);
Adafruit_AHTX0 aht;

// =========================================================
// ГЛОБАЛЬНЫЕ ПЕРЕМЕННЫЕ
// =========================================================
float rawTemps[8];
float rawHums[8];
bool rawSensorOk[8];
float displayTemps[8];
float displayHums[8];
bool displayValid[8];
bool sensorOk[8];
bool firstDraw = true;

unsigned long lastPollTime = 0;
bool needPoll = true;
bool csvHeaderPending = true;

bool avgMode = AVG_MODE_DEFAULT;
bool darkTheme = true;
uint16_t cycleDelay = CYCLE_DELAY_DEFAULT;
uint8_t  avgSamples = AVG_SAMPLES_DEFAULT;
bool useAllChannels = true;
bool channelEnabled[8] = {true,true,true,true,true,true,true,true};
uint8_t avgBufferType = 0;
uint8_t usbMode = USB_MODE_DEFAULT;

CalibData calibTemp[8];
CalibData calibHum[8];

float sumT[8] = {0};
float sumH[8] = {0};
uint16_t count[8] = {0};
float ringT[8][AVG_SAMPLES_MAX];
float ringH[8][AVG_SAMPLES_MAX];
bool ringFilled[8][AVG_SAMPLES_MAX];
uint16_t ringPos[8] = {0};
uint16_t ringCount[8] = {0};

bool inMenu = false;
bool editingItem = false;
bool editingChannels = false;
int  menuCursor = 0;
int  menuScrollOffset = 0;
int  channelCursor = -1;
const char* menuNames[MI_COUNT] = { "Interval", "Channels", "AVG samples", "AVG buffer", "USB CSV", "WiFi CFG" };

// Wi-Fi configuration and telemetry server
WebServer httpServer(80);
Preferences wifiPrefs;
String savedSsid, savedPassword, wifiIp = "";
bool wifiCfgOn = false, wifiConnecting = false, wifiConnected = false;
unsigned long wifiConnectStarted = 0;
const unsigned long WIFI_CONNECT_TIMEOUT_MS = 15000;

Button btnTheme = {BTN_THEME, HIGH, HIGH, 0, 0, false, 0};
Button btnMode  = {BTN_MODE,  HIGH, HIGH, 0, 0, false, 0};
Button btnDelay = {BTN_DELAY, HIGH, HIGH, 0, 0, false, 0};

SemaphoreHandle_t dataMutex;
TaskHandle_t sensorTaskHandle = NULL;

// =========================================================
// ПРОТОТИПЫ
// =========================================================
void tcaSelect(uint8_t channel);
bool channelAllowed(int ch);
void loadSettings();
void saveSettings();
void applySettings();
void updateDisplayBuffer();
void sensorTask(void *pvParameters);
void drawMenu();
void drawMain();
void printCSV();
void handleSerialCommand();
bool buttonShortPress(Button &b);
bool buttonLongPress(Button &b);
bool buttonHeld(Button &b);
void handleMenuButtons();
void startWifiConfig();
void serviceWiFi();
void beginStationConnect();
void handleDataHttp();

float interpolateCalib(CalibData &data, CalibSegment *segments, float rawVal);
void rebuildCalib(CalibData &data, CalibSegment *segments);
float rhToAbsolute(float rh, float t);
float absoluteToRh(float ah, float t);
float calibrateHumidityAH(float rhIn, float t, float off);
float computeOffsetAH(float rhRaw, float rhRef, float tempC);
void printCalibPoints(const char* name, CalibData &d);

// =========================================================
// КАЛИБРОВКА
// =========================================================
void rebuildCalib(CalibData &data, CalibSegment *segments) {
  if (data.count > MAX_CALIB_POINTS) data.count = 0;

  // Сортировка выполняется только при загрузке или изменении калибровки.
  for (int i = 0; i < data.count; ++i) {
    for (int j = i + 1; j < data.count; ++j) {
      if (data.points[i].raw > data.points[j].raw) {
        CalibPoint tmp = data.points[i];
        data.points[i] = data.points[j];
        data.points[j] = tmp;
      }
    }
  }

  for (int i = 0; i < MAX_CALIB_POINTS - 1; ++i) {
    segments[i].slope = 1.0f;
    segments[i].intercept = 0.0f;
  }

  // Одинаковые raw делают интерполяцию неоднозначной — отключаем такую калибровку.
  for (int i = 1; i < data.count; ++i) {
    if (data.points[i].raw <= data.points[i - 1].raw) {
      data.count = 0;
      return;
    }
  }

  for (int i = 0; i + 1 < data.count; ++i) {
    float dx = data.points[i + 1].raw - data.points[i].raw;
    float slope = (data.points[i + 1].ref - data.points[i].ref) / dx;
    segments[i].slope = slope;
    segments[i].intercept = data.points[i].ref - slope * data.points[i].raw;
  }
}

float interpolateCalib(CalibData &data, CalibSegment *segments, float rawVal) {
  if (data.count == 0) return rawVal;
  // Одна точка задаёт параллельный перенос: ref = raw + (refPoint - rawPoint).
  if (data.count == 1) return rawVal + (data.points[0].ref - data.points[0].raw);
  if (rawVal <= data.points[0].raw) return data.points[0].ref;
  if (rawVal >= data.points[data.count - 1].raw) return data.points[data.count - 1].ref;

  // В цикле только выбор готового участка и применение заранее рассчитанных коэффициентов.
  for (int i = 0; i + 1 < data.count; ++i) {
    if (rawVal <= data.points[i + 1].raw)
      return segments[i].slope * rawVal + segments[i].intercept;
  }
  return rawVal;
}

float rhToAbsolute(float rh, float t) {
  float es = 6.112 * exp((17.67 * t) / (t + 243.5));
  return (rh / 100.0) * es * 2.1674 / (273.15 + t);
}

float absoluteToRh(float ah, float t) {
  float es = 6.112 * exp((17.67 * t) / (t + 243.5));
  float rh = 100.0 * ah * (273.15 + t) / (es * 2.1674);
  if (rh < 0) rh = 0;
  if (rh > 100) rh = 100;
  return rh;
}

float calibrateHumidityAH(float rhIn, float t, float off) {
  if (off == 0.0f) return rhIn;
  float ah = rhToAbsolute(rhIn, t);
  ah += off;
  if (ah < 0) ah = 0;
  return absoluteToRh(ah, t);
}

float computeOffsetAH(float rhRaw, float rhRef, float tempC) {
  float ahRaw = rhToAbsolute(rhRaw, tempC);
  float ahRef = rhToAbsolute(rhRef, tempC);
  return ahRef - ahRaw;
}

void printCalibPoints(const char* name, CalibData &d) {
  Serial.print(name);
  Serial.print(" count=");
  Serial.print(d.count);
  for (int i = 0; i < d.count; i++) {
    Serial.print(" [");
    Serial.print(d.points[i].raw, 2);
    Serial.print("->");
    Serial.print(d.points[i].ref, 2);
    Serial.print("]");
  }
  Serial.println();
}

// =========================================================
// РЕАЛИЗАЦИЯ
// =========================================================
void tcaSelect(uint8_t channel) {
  if (channel > 7) return;
  Wire.beginTransmission(TCA9548A_ADDR);
  Wire.write(1 << channel);
  Wire.endTransmission();
}

bool channelAllowed(int ch) {
  if (useAllChannels) return true;
  return channelEnabled[ch];
}

void loadSettings() {
  Settings s;
  EEPROM.get(0, s);
  if (s.magic != SETTINGS_MAGIC) return;
  avgMode = s.avgMode; darkTheme = s.darkTheme; cycleDelay = s.cycleDelay;
  avgSamples = s.avgSamples; useAllChannels = s.useAllChannels;
  for (int i = 0; i < 8; i++) channelEnabled[i] = s.channelEnabled[i];
  avgBufferType = s.avgBufferType; usbMode = s.usbMode;
  for (int i = 0; i < 8; i++) {
    calibTemp[i] = s.calibTemp[i];
    calibHum[i]  = s.calibHum[i];
    if (calibTemp[i].count > MAX_CALIB_POINTS) calibTemp[i].count = 0;
    if (calibHum[i].count > MAX_CALIB_POINTS) calibHum[i].count = 0;
    rebuildCalib(calibTemp[i], tempSegments[i]);
    rebuildCalib(calibHum[i], humSegments[i]);
  }
}

void saveSettings() {
  Settings s;
  s.magic = SETTINGS_MAGIC; s.avgMode = avgMode; s.darkTheme = darkTheme;
  s.cycleDelay = cycleDelay; s.avgSamples = avgSamples; s.useAllChannels = useAllChannels;
  for (int i = 0; i < 8; i++) s.channelEnabled[i] = channelEnabled[i];
  s.avgBufferType = avgBufferType; s.usbMode = usbMode;
  for (int i = 0; i < 8; i++) {
    s.calibTemp[i] = calibTemp[i];
    s.calibHum[i]  = calibHum[i];
  }
  EEPROM.put(0, s); EEPROM.commit();
}

void applySettings() {
  for (int ch = 0; ch < 8; ch++) {
    sumT[ch] = 0; sumH[ch] = 0; count[ch] = 0; ringPos[ch] = 0; ringCount[ch] = 0;
    for (int i = 0; i < AVG_SAMPLES_MAX; i++) { ringT[ch][i] = 0; ringH[ch][i] = 0; ringFilled[ch][i] = false; }
  }
}

void updateDisplayBuffer() {
  if (xSemaphoreTake(dataMutex, pdMS_TO_TICKS(10)) == pdTRUE) {
    for (int ch = 0; ch < 8; ch++) {
      displayTemps[ch] = rawTemps[ch]; displayHums[ch] = rawHums[ch]; displayValid[ch] = rawSensorOk[ch];
    }
    xSemaphoreGive(dataMutex);
  }
}

void sensorTask(void *pvParameters) {
  static uint8_t failCount[8] = {0};
  for (;;) {
    if (xSemaphoreTake(dataMutex, portMAX_DELAY) == pdTRUE) {
      for (int ch = 0; ch < 8; ch++) {
        if (!sensorOk[ch]) continue;
        if (!channelAllowed(ch)) continue;

        tcaSelect(ch);
        delay(MUX_SWITCH_DELAY_MS);
        sensors_event_t humidity, temp;
        aht.getEvent(&humidity, &temp);

        if (isnan(temp.temperature) || isnan(humidity.relative_humidity)) {
          if (++failCount[ch] >= 3) {
            tcaSelect(ch); delay(10);
            sensorOk[ch] = aht.begin(&Wire);
            failCount[ch] = 0;
          }
          continue;
        }
        if (humidity.relative_humidity < 0 || humidity.relative_humidity > 100) continue;
        failCount[ch] = 0;

        // === КАЛИБРОВКА ===
        float calT   = interpolateCalib(calibTemp[ch], tempSegments[ch], temp.temperature);
        float humBase = interpolateCalib(calibHum[ch], humSegments[ch], humidity.relative_humidity);
        float calH   = calibrateHumidityAH(humBase, calT, calibHum[ch].humOffsetAH);
        if (calH < 0) calH = 0;
        if (calH > 100) calH = 100;

        if (avgMode) {
          if (avgBufferType == 0) {
            sumT[ch] += calT; sumH[ch] += calH; count[ch]++;
            if (count[ch] >= avgSamples) {
              rawTemps[ch] = sumT[ch] / count[ch]; rawHums[ch] = sumH[ch] / count[ch];
              sumT[ch] = 0; sumH[ch] = 0; count[ch] = 0;
            } else continue;
          } else {
            ringT[ch][ringPos[ch]] = calT; ringH[ch][ringPos[ch]] = calH;
            ringFilled[ch][ringPos[ch]] = true; ringPos[ch] = (ringPos[ch] + 1) % avgSamples;
            if (ringCount[ch] < avgSamples) ringCount[ch]++;
            float st = 0, sh = 0;
            for (int i = 0; i < avgSamples; i++) { if (ringFilled[ch][i]) { st += ringT[ch][i]; sh += ringH[ch][i]; } }
            if (ringCount[ch] > 0) { rawTemps[ch] = st / ringCount[ch]; rawHums[ch] = sh / ringCount[ch]; }
            else continue;
          }
        } else {
          rawTemps[ch] = calT; rawHums[ch] = calH;
        }
        rawSensorOk[ch] = true;
      }
      xSemaphoreGive(dataMutex);
    }
    vTaskDelay(pdMS_TO_TICKS(SENSOR_TASK_DELAY_MS));
  }
}

void drawMenu() {
  uint16_t bg = darkTheme ? TFT_BLACK : TFT_WHITE;
  uint16_t fg = darkTheme ? TFT_WHITE : TFT_BLACK;
  canvas.fillScreen(bg); canvas.setTextSize(TEXT_SIZE_MENU); canvas.setTextColor(fg, bg);
  canvas.setCursor(HEADER_X, MENU_HEADER_Y);

  if (editingChannels) {
    canvas.print("Channels [EDIT]");
    for (int row = -1; row < 8; row++) {
      int y = CHAN_ROW_Y0 + (row + 1) * CHAN_ROW_H;
      bool sel = (row == channelCursor);
      if (sel) { canvas.fillRect(0, y - 4, canvas.width(), CHAN_ROW_BOX_H, fg); canvas.setTextColor(bg, fg); }
      else canvas.setTextColor(fg, bg);
      canvas.setCursor(CHAN_X, y);
      if (row == -1) canvas.print("> ALL OFF");
      else canvas.printf("CH%d: %s", row, channelEnabled[row] ? "ON" : "OFF");
    }
  } else {
    canvas.print("MENU "); canvas.print(editingItem ? "[EDIT]" : "");
    if (wifiCfgOn) { canvas.setTextSize(1); canvas.setCursor(205, 8); canvas.print("AP 192.168.4.1"); canvas.setTextSize(TEXT_SIZE_MENU); }
    for (int row = 0; row < MENU_VISIBLE_ROWS; row++) {
      int i = menuScrollOffset + row;
      if (i >= MI_COUNT) break;
      int y = MENU_ROW_Y0 + row * MENU_ROW_H;
      bool sel = (i == menuCursor);
      if (sel) { canvas.fillRect(0, y - 4, canvas.width(), MENU_ROW_BOX_H, fg); canvas.setTextColor(bg, fg); }
      else canvas.setTextColor(fg, bg);
      canvas.setCursor(TEXT_X, y);
      canvas.printf("%s%s: ", sel ? "> " : "  ", menuNames[i]);
      switch (i) {
        case MI_CYCLE_DELAY: canvas.printf("%ums", cycleDelay); break;
        case MI_CHANNELS:
          if (useAllChannels) canvas.print("ALL");
          else {
            bool first = true;
            for (int ch = 0; ch < 8; ch++) {
              if (channelEnabled[ch]) { if (!first) canvas.print(","); canvas.printf("%d", ch); first = false; }
            }
            if (first) canvas.print("none");
          }
          break;
        case MI_AVG_SAMPLES: canvas.printf("%d", avgSamples); break;
        case MI_AVG_BUFFER:  canvas.printf("%s", avgBufferType == 0 ? "BLOCK" : "RING"); break;
        case MI_USB_CSV:
          if (usbMode == 0) canvas.print("OFF");
          else if (usbMode == 1) canvas.print("ON");
          else canvas.print("DEMAND");
          break;
        case MI_WIFI_CFG:
          if (wifiCfgOn) canvas.print("AP ON");
          else if (wifiConnected) canvas.print("CONNECTED");
          else if (wifiConnecting) canvas.print("CONNECTING");
          else canvas.print("OFF");
          break;
      }
    }
    if (MI_COUNT > MENU_VISIBLE_ROWS) {
      canvas.setTextSize(1); canvas.setCursor(296, 224);
      canvas.printf("%d/%d", menuScrollOffset + 1, MI_COUNT - MENU_VISIBLE_ROWS + 1);
      canvas.setTextSize(TEXT_SIZE_MENU);
    }
  }
  canvas.pushSprite(0, 0);
}

void drawMain() {
  uint16_t bg = darkTheme ? TFT_BLACK : TFT_WHITE;
  uint16_t fg = darkTheme ? TFT_WHITE : TFT_BLACK;

  canvas.fillScreen(bg);
  canvas.setTextSize(TEXT_SIZE_MENU); canvas.setTextColor(fg, bg);
  canvas.setCursor(HEADER_X, HEADER_Y);
  canvas.printf("%s %dms %s", avgMode ? "AVG" : "INST", cycleDelay, useAllChannels ? "ALL" : "SEL");
  if (wifiConnected && wifiIp.length()) {
    canvas.setTextSize(1); canvas.setCursor(226, 7); canvas.print(wifiIp); canvas.setTextSize(TEXT_SIZE_MENU);
  } else if (wifiCfgOn) {
    canvas.setTextSize(1); canvas.setCursor(214, 7); canvas.print("AP 192.168.4.1"); canvas.setTextSize(TEXT_SIZE_MENU);
  }

  int visibleIndex = 0;
  for (int ch = 0; ch < 8; ch++) {
    if (!useAllChannels && !channelEnabled[ch]) continue;
    int rowIndex = useAllChannels ? ch : visibleIndex;
    int y = CHANNEL_ROW_Y0 + rowIndex * CHANNEL_ROW_H;
    canvas.setTextColor(fg, bg);
    canvas.setCursor(HEADER_X, y); canvas.printf("CH%d: ", ch);
    canvas.setCursor(VALUE_X, y);
    if (!displayValid[ch]) canvas.print("--");
    else canvas.printf("T=%.1fC H=%.1f%%", displayTemps[ch], displayHums[ch]);
    visibleIndex++;
  }
  canvas.pushSprite(0, 0);
}

void printCSV() {
  if (usbMode == 0) return;
  if (Serial.availableForWrite() < USB_TX_MIN_FREE) return;
  unsigned long t0 = millis();
  if (csvHeaderPending) {
    for (int ch = 0; ch < 8; ch++) {
      if (ch > 0) Serial.print(",");
      Serial.print("CH"); Serial.print(ch);
    }
    Serial.println(); csvHeaderPending = false;
  }
  for (int ch = 0; ch < 8; ch++) {
    while (Serial.availableForWrite() < 16) { if (millis() - t0 > USB_TX_TIMEOUT_MS) return; delay(1); }
    if (ch > 0) Serial.print(",");
    if (displayValid[ch] && channelAllowed(ch)) {
      Serial.print(displayTemps[ch], 1); Serial.print(","); Serial.print(displayHums[ch], 1);
    } else {
      Serial.print("--,--");
    }
  }
  if (Serial.availableForWrite() >= 2) Serial.println();
}

void handleSerialCommand() {
  if (Serial.available() == 0) return;

  static char cmdBuffer[CMD_BUFFER_SIZE];
  static int idx = 0;
  unsigned long t0 = millis();

  while (Serial.available() && millis() - t0 < CMD_READ_BUDGET_MS) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      cmdBuffer[idx] = '\0';
      if (idx > 0) {
        // --- разбор команды ---
        // /tcal[ch,idx,rawT,refT]
        if (strncmp(cmdBuffer, "/tcal[", 6) == 0) {
          char* e = strchr(cmdBuffer, CMD_END_CHAR);
          if (!e) { Serial.println("TCAL ERR: format"); }
          else {
            *e = '\0';
            int ch = -1, idxP = -1; float rT = 0, fT = 0;
            int n = sscanf(cmdBuffer + 6, "%d,%d,%f,%f", &ch, &idxP, &rT, &fT);
            if (ch < 0 || ch >= 8 || idxP < 0 || idxP >= MAX_CALIB_POINTS || n != 4) {
              Serial.println("TCAL ERR: args");
            } else if (!isfinite(rT) || !isfinite(fT)) {
              Serial.println("TCAL ERR: non-finite");
            } else {
              if (xSemaphoreTake(dataMutex, pdMS_TO_TICKS(CMD_MUTEX_TIMEOUT_MS)) != pdTRUE) {
                Serial.println("TCAL ERR: busy");
              } else {
                calibTemp[ch].points[idxP].raw = rT;
                calibTemp[ch].points[idxP].ref = fT;
                if (idxP >= calibTemp[ch].count) calibTemp[ch].count = idxP + 1;
                rebuildCalib(calibTemp[ch], tempSegments[ch]);
                saveSettings();
                xSemaphoreGive(dataMutex);
                Serial.print("TCAL OK CH"); Serial.print(ch);
                Serial.print(" idx="); Serial.print(idxP);
                Serial.print(" "); Serial.print(rT, 2);
                Serial.print("->"); Serial.println(fT, 2);
              }
            }
          }
        }
        // /tcal_show[ch]
        else if (strncmp(cmdBuffer, "/tcal_show[", 11) == 0) {
          char* e = strchr(cmdBuffer, CMD_END_CHAR);
          if (!e) { Serial.println("TCAL_SHOW ERR: format"); }
          else {
            *e = '\0';
            int ch = atoi(cmdBuffer + 11);
            if (ch < 0 || ch >= 8) { Serial.println("TCAL_SHOW ERR: ch"); }
            else { printCalibPoints("TCAL", calibTemp[ch]); }
          }
        }
        // /tcal_clear[ch]
        else if (strncmp(cmdBuffer, "/tcal_clear[", 12) == 0) {
          char* e = strchr(cmdBuffer, CMD_END_CHAR);
          if (!e) { Serial.println("TCAL_CLEAR ERR: format"); }
          else {
            *e = '\0';
            int ch = atoi(cmdBuffer + 12);
            if (ch < 0 || ch >= 8) { Serial.println("TCAL_CLEAR ERR: ch"); }
            else {
              if (xSemaphoreTake(dataMutex, pdMS_TO_TICKS(CMD_MUTEX_TIMEOUT_MS)) == pdTRUE) {
                calibTemp[ch].count = 0;
                rebuildCalib(calibTemp[ch], tempSegments[ch]);
                saveSettings();
                xSemaphoreGive(dataMutex);
                Serial.print("TCAL_CLEAR OK CH"); Serial.println(ch);
              } else Serial.println("TCAL_CLEAR ERR: busy");
            }
          }
        }
        // /hcal[ch,idx,rawH,refH]
        else if (strncmp(cmdBuffer, "/hcal[", 6) == 0) {
          char* e = strchr(cmdBuffer, CMD_END_CHAR);
          if (!e) { Serial.println("HCAL ERR: format"); }
          else {
            *e = '\0';
            int ch = -1, idxP = -1; float rH = 0, fH = 0;
            int n = sscanf(cmdBuffer + 6, "%d,%d,%f,%f", &ch, &idxP, &rH, &fH);
            if (ch < 0 || ch >= 8 || idxP < 0 || idxP >= MAX_CALIB_POINTS || n != 4) {
              Serial.println("HCAL ERR: args");
            } else if (!isfinite(rH) || !isfinite(fH)) {
              Serial.println("HCAL ERR: non-finite");
            } else {
              if (xSemaphoreTake(dataMutex, pdMS_TO_TICKS(CMD_MUTEX_TIMEOUT_MS)) != pdTRUE) {
                Serial.println("HCAL ERR: busy");
              } else {
                calibHum[ch].points[idxP].raw = rH;
                calibHum[ch].points[idxP].ref = fH;
                if (idxP >= calibHum[ch].count) calibHum[ch].count = idxP + 1;
                rebuildCalib(calibHum[ch], humSegments[ch]);
                saveSettings();
                xSemaphoreGive(dataMutex);
                Serial.print("HCAL OK CH"); Serial.print(ch);
                Serial.print(" idx="); Serial.print(idxP);
                Serial.print(" "); Serial.print(rH, 2);
                Serial.print("->"); Serial.println(fH, 2);
              }
            }
          }
        }
        // /hcal_show[ch]
        else if (strncmp(cmdBuffer, "/hcal_show[", 11) == 0) {
          char* e = strchr(cmdBuffer, CMD_END_CHAR);
          if (!e) { Serial.println("HCAL_SHOW ERR: format"); }
          else {
            *e = '\0';
            int ch = atoi(cmdBuffer + 11);
            if (ch < 0 || ch >= 8) { Serial.println("HCAL_SHOW ERR: ch"); }
            else {
              printCalibPoints("HCAL", calibHum[ch]);
              Serial.print("HCAL offsetAH="); Serial.print(calibHum[ch].humOffsetAH, 3); Serial.println(" g/m3");
            }
          }
        }
        // /hcal_clear[ch]
        else if (strncmp(cmdBuffer, "/hcal_clear[", 12) == 0) {
          char* e = strchr(cmdBuffer, CMD_END_CHAR);
          if (!e) { Serial.println("HCAL_CLEAR ERR: format"); }
          else {
            *e = '\0';
            int ch = atoi(cmdBuffer + 12);
            if (ch < 0 || ch >= 8) { Serial.println("HCAL_CLEAR ERR: ch"); }
            else {
              if (xSemaphoreTake(dataMutex, pdMS_TO_TICKS(CMD_MUTEX_TIMEOUT_MS)) == pdTRUE) {
                calibHum[ch].count = 0;
                calibHum[ch].humOffsetAH = 0.0f;
                rebuildCalib(calibHum[ch], humSegments[ch]);
                saveSettings();
                xSemaphoreGive(dataMutex);
                Serial.print("HCAL_CLEAR OK CH"); Serial.println(ch);
              } else Serial.println("HCAL_CLEAR ERR: busy");
            }
          }
        }
        // /hcal2[ch,rhRaw,rhRef]
        else if (strncmp(cmdBuffer, "/hcal2[", 7) == 0) {
          char* e = strchr(cmdBuffer, CMD_END_CHAR);
          if (!e) { Serial.println("HCAL2 ERR: format"); }
          else {
            *e = '\0';
            int ch = -1; float rhRaw = 0, rhRef = 0;
            int n = sscanf(cmdBuffer + 7, "%d,%f,%f", &ch, &rhRaw, &rhRef);
            if (ch < 0 || ch >= 8 || n != 3) { Serial.println("HCAL2 ERR: args"); }
            else if (rhRaw < 0 || rhRaw > 100 || rhRef < 0 || rhRef > 100) { Serial.println("HCAL2 ERR: rh 0..100"); }
            else if (xSemaphoreTake(dataMutex, pdMS_TO_TICKS(CMD_MUTEX_TIMEOUT_MS)) != pdTRUE) {
              Serial.println("HCAL2 ERR: busy");
            } else {
              tcaSelect(ch); delay(MUX_SWITCH_DELAY_MS);
              sensors_event_t h, t;
              aht.getEvent(&h, &t);
              if (isnan(t.temperature)) { Serial.println("HCAL2 ERR: sensor"); }
              else {
                float tempC = interpolateCalib(calibTemp[ch], tempSegments[ch], t.temperature);
                float off = computeOffsetAH(rhRaw, rhRef, tempC);
                calibHum[ch].humOffsetAH = off;
                saveSettings();
                Serial.print("HCAL2 OK CH"); Serial.print(ch);
                Serial.print(" Tcal="); Serial.print(tempC, 2);
                Serial.print(" offsetAH="); Serial.print(off, 3); Serial.println(" g/m3");
              }
              xSemaphoreGive(dataMutex);
            }
          }
        }
        // /get_value[...]
        else if (strncmp(cmdBuffer, CMD_PREFIX, CMD_PREFIX_LEN) == 0) {
          char* endBracket = strchr(cmdBuffer, CMD_END_CHAR);
          if (endBracket) {
            char* chanStr = cmdBuffer + CMD_PREFIX_LEN;
            *endBracket = '\0';

            bool reqChannels[8] = {false};
            bool hasValidChannel = false;
            int requestedList[8];
            int requestedCount = 0;

            char* token = strtok(chanStr, ",");
            while (token != NULL) {
              int ch = atoi(token);
              if (ch >= 0 && ch < 8) {
                if (!reqChannels[ch]) {
                  reqChannels[ch] = true;
                  requestedList[requestedCount++] = ch;
                }
                hasValidChannel = true;
              }
              token = strtok(NULL, ",");
            }

            if (hasValidChannel) {
              if (xSemaphoreTake(dataMutex, pdMS_TO_TICKS(CMD_MUTEX_TIMEOUT_MS)) == pdTRUE) {
                for (int i = 0; i < requestedCount; i++) {
                  int ch = requestedList[i];
                  if (!sensorOk[ch]) {
                    tcaSelect(ch); delay(10); sensorOk[ch] = aht.begin(&Wire);
                    if (!sensorOk[ch]) continue;
                  }
                  tcaSelect(ch);
                  delay(MUX_SWITCH_DELAY_MS);
                  sensors_event_t humidity, temp;
                  aht.getEvent(&humidity, &temp);
                  if (!isnan(temp.temperature) && !isnan(humidity.relative_humidity) &&
                      humidity.relative_humidity >= 0 && humidity.relative_humidity <= 100) {
                    float calT   = interpolateCalib(calibTemp[ch], tempSegments[ch], temp.temperature);
                    float humBase = interpolateCalib(calibHum[ch], humSegments[ch], humidity.relative_humidity);
                    float calH   = calibrateHumidityAH(humBase, calT, calibHum[ch].humOffsetAH);
                    if (calH < 0) calH = 0;
                    if (calH > 100) calH = 100;
                    rawTemps[ch] = calT;
                    rawHums[ch] = calH;
                    rawSensorOk[ch] = true;
                  }
                }
                xSemaphoreGive(dataMutex);
              }
              updateDisplayBuffer();

              for (int i = 0; i < requestedCount; i++) {
                int ch = requestedList[i];
                if (i > 0) Serial.print(",");
                if (displayValid[ch]) {
                  Serial.print(displayTemps[ch], 1); Serial.print(","); Serial.print(displayHums[ch], 1);
                } else {
                  Serial.print("--,--");
                }
              }
              Serial.println();

              bool prevUseAll = useAllChannels;
              bool prevEnabled[8];
              for (int i = 0; i < 8; i++) { prevEnabled[i] = channelEnabled[i]; channelEnabled[i] = reqChannels[i]; }
              useAllChannels = false;
              drawMain();
              useAllChannels = prevUseAll;
              for (int i = 0; i < 8; i++) channelEnabled[i] = prevEnabled[i];
            }
          }
        }
        else {
          Serial.println("CMD ERR: unknown");
        }
      }
      idx = 0;
      return;
    }
    if (idx < CMD_BUFFER_SIZE - 1) cmdBuffer[idx++] = c;
  }
}

bool buttonShortPress(Button &b) {
  bool reading = digitalRead(b.pin);
  if (reading != b.lastState) { b.lastChange = millis(); b.lastState = reading; }
  if ((millis() - b.lastChange) > DEBOUNCE_MS) {
    if (reading != b.stableState) {
      b.stableState = reading;
      if (b.stableState == LOW) { b.pressStart = millis(); b.longFired = false; }
      else { if (!b.longFired && (millis() - b.pressStart) < LONG_PRESS_MS) return true; }
    }
  }
  return false;
}

bool buttonLongPress(Button &b) {
  if (b.stableState == LOW && !b.longFired && (millis() - b.pressStart) >= LONG_PRESS_MS) {
    b.longFired = true; return true;
  }
  return false;
}

bool buttonHeld(Button &b) {
  if (b.stableState != LOW) return false;
  unsigned long held = millis() - b.pressStart;
  if (held < REPEAT_DELAY_MS) return false;
  unsigned long now = millis();
  if (now - b.lastRepeat >= REPEAT_RATE_MS) { b.lastRepeat = now; return true; }
  return false;
}

void handleMenuButtons() {
  bool upShort = buttonShortPress(btnTheme);
  bool upHeld  = (editingChannels || (editingItem && (menuCursor == MI_CYCLE_DELAY || menuCursor == MI_AVG_SAMPLES)) || (!editingChannels && !editingItem)) ? buttonHeld(btnTheme) : false;

  if (upShort || upHeld) {
    if (editingChannels) {
      if (channelCursor > -1) channelCursor--;
    } else if (editingItem) {
      switch (menuCursor) {
        case MI_CYCLE_DELAY: cycleDelay += CYCLE_DELAY_STEP; if (cycleDelay > MAX_CYCLE_DELAY) cycleDelay = 0; break;
        case MI_CHANNELS: if (upShort) useAllChannels = !useAllChannels; break;
        case MI_AVG_SAMPLES: if (avgSamples < AVG_SAMPLES_MAX) avgSamples += AVG_SAMPLES_STEP; break;
        case MI_AVG_BUFFER: if (upShort) avgBufferType = (avgBufferType + 1) % 2; break;
        case MI_USB_CSV:
          if (upShort) { usbMode = (usbMode + 1) % 3; if (usbMode == 1) csvHeaderPending = true; }
          break;
        case MI_WIFI_CFG: if (upShort) { startWifiConfig(); editingItem = false; } break;
      }
    } else {
      menuCursor = (menuCursor - 1 + MI_COUNT) % MI_COUNT;
      if (menuCursor < menuScrollOffset) menuScrollOffset = menuCursor;
      if (menuCursor >= menuScrollOffset + MENU_VISIBLE_ROWS) menuScrollOffset = menuCursor - MENU_VISIBLE_ROWS + 1;
    }
    firstDraw = true;
  }

  bool downShort = buttonShortPress(btnDelay);
  bool downHeld  = (editingChannels || (editingItem && (menuCursor == MI_CYCLE_DELAY || menuCursor == MI_AVG_SAMPLES)) || (!editingChannels && !editingItem)) ? buttonHeld(btnDelay) : false;

  if (downShort || downHeld) {
    if (editingChannels) {
      if (channelCursor < 7) channelCursor++;
    } else if (editingItem) {
      switch (menuCursor) {
        case MI_CYCLE_DELAY: if (cycleDelay >= CYCLE_DELAY_STEP) cycleDelay -= CYCLE_DELAY_STEP; else cycleDelay = MAX_CYCLE_DELAY; break;
        case MI_CHANNELS: if (downShort) useAllChannels = !useAllChannels; break;
        case MI_AVG_SAMPLES: if (avgSamples > AVG_SAMPLES_MIN) avgSamples -= AVG_SAMPLES_STEP; break;
        case MI_AVG_BUFFER: if (downShort) avgBufferType = (avgBufferType + 1) % 2; break;
        case MI_USB_CSV:
          if (downShort) { usbMode = (usbMode + 1) % 3; if (usbMode == 1) csvHeaderPending = true; }
          break;
        case MI_WIFI_CFG: if (downShort) { startWifiConfig(); editingItem = false; } break;
      }
    } else {
      menuCursor = (menuCursor + 1) % MI_COUNT;
      if (menuCursor < menuScrollOffset) menuScrollOffset = menuCursor;
      if (menuCursor >= menuScrollOffset + MENU_VISIBLE_ROWS) menuScrollOffset = menuCursor - MENU_VISIBLE_ROWS + 1;
    }
    firstDraw = true;
  }

  if (buttonShortPress(btnMode)) {
    if (editingChannels) {
      if (channelCursor == -1) { for (int ch = 0; ch < 8; ch++) channelEnabled[ch] = false; useAllChannels = false; }
      else channelEnabled[channelCursor] = !channelEnabled[channelCursor];
      firstDraw = true;
    } else if (editingItem) {
      if (menuCursor == MI_CHANNELS) { editingChannels = true; channelCursor = -1; }
      else if (menuCursor == MI_WIFI_CFG) { startWifiConfig(); editingItem = false; }
      else editingItem = false;
      firstDraw = true;
    } else {
      if (menuCursor == MI_WIFI_CFG) startWifiConfig();
      else editingItem = true;
      firstDraw = true;
    }
  }

  if (buttonLongPress(btnMode)) {
    if (editingChannels) { editingChannels = false; firstDraw = true; }
    else {
      inMenu = false; editingItem = false; applySettings(); saveSettings();
      tft.fillScreen(darkTheme ? TFT_BLACK : TFT_WHITE); canvas.fillScreen(darkTheme ? TFT_BLACK : TFT_WHITE);
      updateDisplayBuffer(); drawMain();
      needPoll = false; lastPollTime = millis();
      if (usbMode == 1) csvHeaderPending = true;
    }
  }
}

// ======================= WI-FI =======================
const char WIFI_CONFIG_HTML[] PROGMEM = R"HTML(<!doctype html><html lang="ru"><meta name="viewport" content="width=device-width,initial-scale=1"><meta charset="utf-8"><title>ESP32 Wi-Fi</title><style>body{font:16px Arial;background:#eef3f1;color:#263a35;margin:0;padding:24px}.card{max-width:420px;margin:auto;background:white;padding:22px;border-radius:12px;box-shadow:0 4px 18px #0001}input,button{box-sizing:border-box;width:100%;padding:12px;margin:8px 0;border:1px solid #cbd8d2;border-radius:7px;font-size:16px}button{background:#d6e6df;color:#244238;border:0;font-weight:bold}</style><div class="card"><h2>Настройка Wi-Fi</h2><form method="POST" action="/save"><label>Имя сети (SSID)</label><input name="ssid" maxlength="32" required><label>Пароль</label><input name="password" type="password" maxlength="64"><button type="submit">Send</button></form><p>После сохранения прибор подключится к указанной сети.</p></div></html>)HTML";

void handleDataHttp() {
  updateDisplayBuffer();
  String json = "{\"channels\":[";
  bool locked = dataMutex && xSemaphoreTake(dataMutex, pdMS_TO_TICKS(20)) == pdTRUE;
  for (int ch = 0; ch < 8; ch++) {
    if (ch) json += ",";
    bool ok = locked && displayValid[ch] && channelAllowed(ch);
    json += "{\"ch\":" + String(ch) + ",\"valid\":" + String(ok ? "true" : "false") + ",\"t\":";
    json += ok ? String(displayTemps[ch], 2) : "null";
    json += ",\"h\":";
    json += ok ? String(displayHums[ch], 2) : "null";
    json += "}";
  }
  if (locked) xSemaphoreGive(dataMutex);
  json += "],\"ip\":\"" + WiFi.localIP().toString() + "\"}";
  httpServer.sendHeader("Access-Control-Allow-Origin", "*");
  httpServer.send(200, "application/json; charset=utf-8", json);
}

void startWifiConfig() {
  if (wifiCfgOn) return;
  wifiConnecting = false; wifiConnected = false; wifiIp = "";
  WiFi.disconnect(true); WiFi.mode(WIFI_AP);
  WiFi.softAP("ESP32-CFG", "12345678");
  httpServer.stop();
  httpServer.on("/", HTTP_GET, []() { httpServer.send_P(200, "text/html; charset=utf-8", WIFI_CONFIG_HTML); });
  httpServer.on("/save", HTTP_POST, []() {
    String ssid = httpServer.arg("ssid");
    String pass = httpServer.arg("password");
    ssid.trim();
    if (!ssid.length() || ssid.length() > 32 || pass.length() > 64) {
      httpServer.send(400, "text/plain; charset=utf-8", "Некорректные данные. Вернитесь назад и проверьте SSID/пароль."); return;
    }
    wifiPrefs.begin("wifi", false);
    wifiPrefs.putString("ssid", ssid); wifiPrefs.putString("pass", pass);
    wifiPrefs.end();
    httpServer.send(200, "text/html; charset=utf-8", "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><h2>Данные сохранены</h2><p>Точка доступа будет отключена. Прибор подключается к вашей сети.</p>");
    savedSsid = ssid; savedPassword = pass;
    wifiCfgOn = false;
    delay(250);
    httpServer.stop(); WiFi.softAPdisconnect(true); beginStationConnect();
  });
  httpServer.onNotFound([](){ httpServer.send(404, "text/plain", "Not found"); });
  httpServer.begin();
  wifiCfgOn = true;
  Serial.println("WIFI CFG ON: connect to ESP32-CFG, open http://192.168.4.1");
  firstDraw = true;
}

void beginStationConnect() {
  wifiCfgOn = false;
  wifiConnecting = true; wifiConnected = false; wifiIp = "";
  WiFi.mode(WIFI_STA);
  WiFi.begin(savedSsid.c_str(), savedPassword.c_str());
  wifiConnectStarted = millis();
  firstDraw = true;
}

void serviceWiFi() {
  if (wifiCfgOn) { httpServer.handleClient(); return; }
  if (wifiConnecting) {
    if (WiFi.status() == WL_CONNECTED) {
      wifiConnecting = false; wifiConnected = true; wifiIp = WiFi.localIP().toString();
      httpServer.stop();
      httpServer.on("/data", HTTP_GET, handleDataHttp);
      httpServer.onNotFound([](){ httpServer.send(404, "text/plain", "Not found"); });
      httpServer.begin();
      Serial.print("WIFI CONNECTED IP="); Serial.println(wifiIp);
      firstDraw = true;
      if (!inMenu) { updateDisplayBuffer(); drawMain(); }
    } else if (millis() - wifiConnectStarted >= WIFI_CONNECT_TIMEOUT_MS) {
      WiFi.disconnect(true); WiFi.mode(WIFI_OFF);
      wifiConnecting = false; wifiConnected = false; wifiIp = "";
      Serial.println("WIFI CONNECT FAILED; normal operation");
      firstDraw = true;
      if (!inMenu) { updateDisplayBuffer(); drawMain(); }
    }
  } else if (wifiConnected) {
    if (WiFi.status() != WL_CONNECTED) {
      wifiConnected = false; wifiIp = ""; httpServer.stop();
      Serial.println("WIFI LOST"); firstDraw = true;
      if (!inMenu) { updateDisplayBuffer(); drawMain(); }
    } else httpServer.handleClient();
  }
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  delay(STARTUP_DELAY_MS);

  EEPROM.begin(EEPROM_SIZE);
  loadSettings();
  wifiPrefs.begin("wifi", true);
  savedSsid = wifiPrefs.getString("ssid", "");
  savedPassword = wifiPrefs.getString("pass", "");
  wifiPrefs.end();

  pinMode(BTN_THEME, INPUT_PULLUP); pinMode(BTN_MODE, INPUT_PULLUP); pinMode(BTN_DELAY, INPUT_PULLUP);
  Wire.begin(I2C_SDA, I2C_SCL); Wire.setClock(I2C_CLOCK_HZ);

  tft.init(); tft.setRotation(1); tft.fillScreen(TFT_BLACK);
  canvas.setColorDepth(1); canvas.createSprite(SCREEN_W, SCREEN_H); canvas.setTextColor(TFT_WHITE, TFT_BLACK);

  for (int ch = 0; ch < 8; ch++) {
    displayValid[ch] = false; rawSensorOk[ch] = false;
    tcaSelect(ch); delay(SENSOR_INIT_DELAY_MS);
    sensorOk[ch] = aht.begin(&Wire);
  }

  if (usbMode == 1) csvHeaderPending = true;

  dataMutex = xSemaphoreCreateMutex();
  if (dataMutex != NULL) {
    xTaskCreatePinnedToCore(sensorTask, "SensorTask", SENSOR_TASK_STACK, NULL, SENSOR_TASK_PRIORITY, &sensorTaskHandle, SENSOR_TASK_CORE);
  }
  if (savedSsid.length()) beginStationConnect();
}

void loop() {
  serviceWiFi();
  // Команды принимаются всегда (калибровка не зависит от usbMode)
  handleSerialCommand();

  if (buttonLongPress(btnMode)) {
    if (!inMenu) {
      inMenu = true; editingItem = false; editingChannels = false; menuCursor = 0;
      tft.fillScreen(darkTheme ? TFT_BLACK : TFT_WHITE); canvas.fillScreen(darkTheme ? TFT_BLACK : TFT_WHITE); firstDraw = true;
    } else {
      inMenu = false; editingItem = false; editingChannels = false;
      applySettings(); saveSettings();
      updateDisplayBuffer(); tft.fillScreen(darkTheme ? TFT_BLACK : TFT_WHITE); canvas.fillScreen(darkTheme ? TFT_BLACK : TFT_WHITE);
      drawMain(); firstDraw = false; needPoll = false; lastPollTime = millis();
      if (usbMode == 1) csvHeaderPending = true;
    }
    return;
  }

  if (inMenu) {
    handleMenuButtons();
    if (firstDraw) { drawMenu(); firstDraw = false; }
    delay(1); return;
  }

  bool uiChanged = false;
  if (buttonShortPress(btnMode)) { avgMode = !avgMode; applySettings(); updateDisplayBuffer(); uiChanged = true; }
  if (buttonShortPress(btnTheme)) { darkTheme = !darkTheme; tft.fillScreen(darkTheme ? TFT_BLACK : TFT_WHITE); canvas.fillScreen(darkTheme ? TFT_BLACK : TFT_WHITE); updateDisplayBuffer(); uiChanged = true; }
  if (buttonShortPress(btnDelay)) { useAllChannels = !useAllChannels; tft.fillScreen(darkTheme ? TFT_BLACK : TFT_WHITE); canvas.fillScreen(darkTheme ? TFT_BLACK : TFT_WHITE); updateDisplayBuffer(); uiChanged = true; }

  if (uiChanged) { drawMain(); firstDraw = false; lastPollTime = millis(); }

  unsigned long now = millis();

  if (usbMode != 2 && (needPoll || (now - lastPollTime >= cycleDelay))) {
    needPoll = false; lastPollTime = now;
    updateDisplayBuffer();
    drawMain();
    if (usbMode == 1) printCSV();
    firstDraw = false;
  }

  delay(1);
}