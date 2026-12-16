#include <SPI.h>
#include <mcp_can.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <stdio.h>

MCP_CAN CAN(9);

const byte SLOT_COUNT = 16;
const byte CAMERA_LED_PIN = 6;
const byte CAMERA_LED_RETURN_PIN = 7;
bool cameraLedOn = false;
uint32_t cameraLedStarted = 0;
uint32_t cameraLedDuration = 0;
const uint16_t SPEED_CALIBRATION = 60;

struct FrameSlot {
  bool active;
  uint16_t id;
  uint16_t period;
  uint32_t last;
  byte len;
  byte data[8];
};

FrameSlot slots[SLOT_COUNT];

bool ready = false;
bool ign = false;
bool baseTx = false;
bool monitorRx = false;

bool speedEnabled = false;
bool fuelEnabled = false;
bool absEnabled = false;
bool srsEnabled = false;
bool epsEnabled = false;
bool engineEnabled = false;
bool engineRunning = false;
bool gearEnabled = false;
bool clockEnabled = false;

uint16_t rpm = 0;
uint16_t speedKmh = 0;
uint16_t speedCounter = 0;
uint16_t tickCounter = 0;
uint32_t speedAccumulator = 0;

uint16_t fuelTarget = 500;
uint16_t fuelCurrent = 500;

uint16_t consumption = 0;
uint16_t injectionTotal = 0;
uint32_t injectionAccumulator = 0;

byte coolantTemp = 90;
byte oilTemp = 95;

byte ignitionCounter = 0xE2;
byte absCounter = 0;
byte srsCounter = 0xC3;
byte engineCounter = 0;
byte gearCounter = 0;
byte epsByte0 = 0x0F;
byte epsByte1 = 0x0F;

byte gearMode = 0xB4;
byte manualGear = 0;

uint16_t clockYear = 2026;
byte clockMonth = 12;
byte clockDay = 15;
byte clockHour = 0;
byte clockMinute = 0;
byte clockSecond = 0;
uint32_t lastRPM = 0;
uint32_t last100 = 0;

uint32_t last200 = 0;
uint32_t last1000 = 0;
uint32_t lastIgnCounter = 0;
uint32_t lastClockTick = 0;

uint32_t txOK = 0;
uint32_t txFail = 0;
uint32_t rxCount = 0;

char line[100];
byte used = 0;
bool overflow = false;

// ========================================
// CAMERA SYNC LED
// ========================================

void setCameraLed(bool on, uint32_t duration) {
  cameraLedDuration = on ? duration : 0;
  cameraLedStarted = millis();
  cameraLedOn = on;
  digitalWrite(CAMERA_LED_PIN, on ? HIGH : LOW);
}

void serviceCameraLed() {
  if (cameraLedOn && cameraLedDuration &&
      millis() - cameraLedStarted >= cameraLedDuration) {
    setCameraLed(false, 0);
  }
}

// ========================================
// CAN CORE
// ========================================

// MCP_CAN::abortTX sets CANCTRL.ABAT but does not clear it (v1.5.1).
// Use the same SPI bus and CS as the shield, outside library transactions.
byte canRegister(byte address) {
  SPI.beginTransaction(SPISettings(10000000, MSBFIRST, SPI_MODE0));
  digitalWrite(9, LOW);
  SPI.transfer(0x03); SPI.transfer(address);
  byte value = SPI.transfer(0);
  digitalWrite(9, HIGH);
  SPI.endTransaction();
  return value;
}

void clearAbortBit() {
  SPI.beginTransaction(SPISettings(10000000, MSBFIRST, SPI_MODE0));
  digitalWrite(9, LOW);
  SPI.transfer(0x05); SPI.transfer(0x0F);
  SPI.transfer(0x10); SPI.transfer(0);
  digitalWrite(9, HIGH);
  SPI.endTransaction();
}

bool abortPending() {
  CAN.abortTX();
  unsigned long start = millis();
  while ((canRegister(0x30) | canRegister(0x40) | canRegister(0x50)) & 0x08) {
    if (millis() - start >= 20) return false;
  }
  clearAbortBit();
  return (canRegister(0x0F) & 0x10) == 0;
}

bool initCan() {
  if (CAN.begin(MCP_ANY, CAN_100KBPS, MCP_16MHZ) != CAN_OK) return false;
  if (CAN.setMode(MCP_NORMAL) != CAN_OK) return false;
  return CAN.enOneShotTX() == CAN_OK;
}

byte transmit(uint16_t id, byte len, byte *data) {
  if (!ready || (canRegister(0x0F) & 0x10)) {
    txFail++;
    return CAN_FAIL;
  }
  byte before = CAN.errorCountTX();
  byte r = CAN.sendMsgBuf(id, 0, len, data);
  // One-shot completion alone is not proof of ACK.
  if (r == CAN_OK && (CAN.errorCountTX() > before || (CAN.getError() & 0x20)))
    r = CAN_FAIL;
  if (r == CAN_OK) txOK++;
  else txFail++;
  return r;
}

void hexByte(byte b) {
  if (b < 16) Serial.print('0');
  Serial.print(b, HEX);
}

int findSlot(uint16_t id) {
  for (byte i = 0; i < SLOT_COUNT; i++) {
    if (slots[i].active && slots[i].id == id)
      return i;
  }
  return -1;
}

void deleteSlots(uint16_t id) {
  for (byte i = 0; i < SLOT_COUNT; i++) {
    if (slots[i].id == id)
      slots[i].active = false;
  }
}

void clearSlots() {
  for (byte i = 0; i < SLOT_COUNT; i++)
    slots[i].active = false;
}

bool setSlot(uint16_t id, uint16_t period,
             byte len, const byte *data) {

  int index = -1;

  for (byte i = 0; i < SLOT_COUNT; i++) {
    if (!slots[i].active || slots[i].id != id)
      continue;

    // Multiple Check Control messages
    // may share CAN ID 0x592.
    if (id == 0x592 && len >= 4 &&
        slots[i].len >= 4) {
      if (slots[i].data[1] != data[1] ||
          slots[i].data[2] != data[2])
        continue;
    }

    index = i;
    break;
  }

  if (index < 0) {
    for (byte i = 0; i < SLOT_COUNT; i++) {
      if (!slots[i].active) {
        index = i;
        break;
      }
    }
  }

  if (index < 0) return false;

  FrameSlot &s = slots[index];

  s.active = true;
  s.id = id;
  s.period = period;
  s.last = millis() - period;
  s.len = len;

  memcpy(s.data, data, len);
  return true;
}

bool reservedID(uint16_t id) {
  switch (id) {
    case 0x130:
    case 0x0AA:
    case 0x1A6:
    case 0x349:
    case 0x19E:
    case 0x0C0:
    case 0x0D7:
    case 0x1FB:
    case 0x1D0:
    case 0x1D2:
      return true;
  }

  if (id == 0x39E && clockEnabled)
    return true;

  return false;
}

// ========================================
// IGNITION / RPM
// ========================================

void sendIgnition() {
  byte f[5] = {
    (byte)(ign ? 0x45 : 0x00),
    0x40, 0x21, 0x8F, ignitionCounter
  };

  transmit(0x130, 5, f);
}

void sendRPM() {
  uint16_t v = ign ? rpm * 4U : 0;

  byte f[8] = {
    0x5F, 0x59, 0xFF, 0x00,
    lowByte(v), highByte(v), 0x80, 0x99
  };

  transmit(0x0AA, 8, f);
}

// ========================================
// SPEED
// ========================================

void sendSpeed() {
  uint16_t speed = ign ? speedKmh : 0;

  speedAccumulator +=
    (uint32_t)speed * (1360 - SPEED_CALIBRATION);

  speedCounter += speedAccumulator / 1000;
  speedAccumulator %= 1000;

  tickCounter += 400;

  byte lo = lowByte(speedCounter);
  byte hi = highByte(speedCounter);

  byte f[8] = {
    lo, hi, lo, hi, lo, hi,
    lowByte(tickCounter),
    (byte)(0xF0 | (highByte(tickCounter) & 0x0F))
  };

  transmit(0x1A6, 8, f);
}

// ========================================
// FUEL LEVEL
// ========================================

const uint16_t fuelPoints[] = {
  0, 250, 500, 750, 875, 1000
};

const uint16_t fuelLeft[] = {
  625, 1950, 3600, 6250, 8200, 9700
};

const uint16_t fuelRight[] = {
  950, 2200, 3350, 4600, 5400, 8400
};

uint16_t fuelInterpolate(uint16_t value,
                         const uint16_t *table) {
  for (byte i = 1; i < 6; i++) {
    if (value <= fuelPoints[i]) {
      uint32_t delta =
        (uint32_t)(value - fuelPoints[i - 1]) *
        (table[i] - table[i - 1]);

      return table[i - 1] +
        delta / (fuelPoints[i] - fuelPoints[i - 1]);
    }
  }

  return table[5];
}

void sendFuel() {
  fuelCurrent = fuelTarget;

  uint16_t l = fuelInterpolate(fuelCurrent, fuelLeft);
  uint16_t r = fuelInterpolate(fuelCurrent, fuelRight);

  byte f[8] = {
    lowByte(l), highByte(l),
    lowByte(r), highByte(r),
    0, 0, 0, 0
  };

  transmit(0x349, 8, f);
}

// ========================================
// ENGINE / INSTANT CONSUMPTION
// ========================================

void sendEngine() {
  bool running = ign && engineRunning;

  uint16_t speed = ign && speedEnabled ?
                   speedKmh : 0;

  if (running) {
    injectionAccumulator +=
      (uint32_t)consumption * speed *
      5UL * (1000 - SPEED_CALIBRATION + 28);

    injectionTotal +=
      injectionAccumulator / 180000UL;

    injectionAccumulator %= 180000UL;
  }

  engineCounter = (engineCounter + 1) & 0x0F;

  byte f[8] = {
    (byte)(coolantTemp + 48),
    (byte)(oilTemp + 48),
    (byte)(engineCounter | (running ? 0x20 : 0)),
    0xCD,
    lowByte(injectionTotal),
    highByte(injectionTotal),
    0xCD,
    0xA8
  };

  transmit(0x1D0, 8, f);
}

// ========================================
// ABS / SRS / EPS
// ========================================

void sendABS() {
  byte f[8] = {
    0x00, 0xE0,
    (byte)(((absCounter % 3) << 4) | 0x03),
    0xFC, 0xCC, 0x00, 0x00, absCounter
  };

  byte alive[8] = {
    (byte)(0xF0 | (absCounter & 0x0F)),
    0xFF, 0, 0, 0, 0, 0, 0
  };

  transmit(0x19E, 8, f);
  transmit(0x0C0, 8, alive);

  absCounter++;
}

void sendSRS() {
  byte f[8] = {
    srsCounter++, 0xFF, 0, 0, 0, 0, 0, 0
  };

  transmit(0x0D7, 8, f);
}

void sendEPS() {
  byte f[2] = {epsByte0, epsByte1};

  transmit(0x1FB, 2, f);

  epsByte0 = (epsByte0 + 1) & 0x0F;
  epsByte1 = (epsByte1 + 0x10) & 0xF0;
}

// ========================================
// GEARBOX
// ========================================

void sendGear() {
  byte b1 = manualGear ?
            (byte)((manualGear + 4) << 4) : 0x0F;

  bool pr = gearMode == 0xE1 ||
            gearMode == 0xD2;

  byte f[8] = {
    gearMode,
    b1,
    0xFF,
    (byte)((gearCounter << 4) |
           (pr ? 0x0C : 0x0D)),
    (byte)(manualGear ? 0xF2 : 0xF0),
    0xFF, 0xFF, 0xFF
  };

  transmit(0x1D2, 8, f);

  gearCounter = (gearCounter + 1) %
                (pr ? 16 : 15);
}

// ========================================
// CLOCK / CALENDAR
// ========================================

bool leapYear(uint16_t y) {
  return (y % 4 == 0 &&
          (y % 100 != 0 || y % 400 == 0));
}

byte daysInMonth(uint16_t y, byte m) {
  const byte days[] = {
    31, 28, 31, 30, 31, 30,
    31, 31, 30, 31, 30, 31
  };

  if (m < 1 || m > 12) return 0;
  if (m == 2 && leapYear(y)) return 29;

  return days[m - 1];
}

void advanceClock() {
  if (!clockEnabled) return;

  uint32_t now = millis();

  while (now - lastClockTick >= 1000) {
    lastClockTick += 1000;

    if (++clockSecond < 60) continue;
    clockSecond = 0;

    if (++clockMinute < 60) continue;
    clockMinute = 0;

    if (++clockHour < 24) continue;
    clockHour = 0;

    if (++clockDay <=
        daysInMonth(clockYear, clockMonth))
      continue;

    clockDay = 1;

    if (++clockMonth <= 12) continue;

    clockMonth = 1;
    clockYear++;
  }
}

void sendClock() {
  byte f[8] = {
    clockHour, clockMinute, clockSecond,
    clockDay,
    (byte)((clockMonth << 4) | 0x0F),
    lowByte(clockYear),
    highByte(clockYear),
    0xF2
  };

  transmit(0x39E, 8, f);
}

// ========================================
// LIGHTS
// ========================================

bool setLights(byte mask) {
  byte f[3] = {mask, 0x00, 0xF7};
  return setSlot(0x21A, 100, 3, f);
}

byte getLights() {
  int i = findSlot(0x21A);
  return i < 0 ? 0 : slots[i].data[0];
}

bool setIndicator(byte value) {
  byte f[8] = {
    value, 0xF0, 0, 0, 0, 0, 0, 0
  };

  return setSlot(0x1F6, 100, 8, f);
}

bool setHandbrake(bool on) {
  byte f[2] = {
    (byte)(on ? 0xFE : 0xFD), 0xFF
  };

  return setSlot(0x34F, 100, 2, f);
}

bool setBrightness(byte percent) {
  // Experimental 0x202 dimmer scaling.
  byte f[2] = {
    (byte)((uint16_t)percent * 254 / 100),
    0xFF
  };

  return setSlot(0x202, 200, 2, f);
}

void sendCC(uint16_t id, bool on) {
  byte f[8] = {
    0x40, lowByte(id), highByte(id),
    (byte)(on ? 0x31 : 0x30),
    0xFF, 0xFF, 0xFF, 0xFF
  };

  transmit(0x592, 8, f);
}

// ========================================
// NORMAL PROFILE
// ========================================

void normalProfile() {
  if (!ready || (canRegister(0x0F) & 0x10) || (CAN.getError() & 0x20)) {
    Serial.println(F("ERR CAN NOT READY; USE CANRESET"));
    return;
  }
  clearSlots();

  ign = true;
  baseTx = true;

  rpm = 800;
  speedKmh = 0;
  speedEnabled = true;

  fuelTarget = 500;
  fuelCurrent = 500;
  fuelEnabled = true;

  absEnabled = true;
  srsEnabled = true;
  epsEnabled = true;

  engineEnabled = true;
  engineRunning = true;

  coolantTemp = 90;
  oilTemp = 95;
  consumption = 0;

  gearEnabled = false;
  manualGear = 0;

  const byte steering[8] = {
    0x83, 0, 0, 0, 0, 0xFF, 0xF1, 0
  };

  const byte dme[8] = {
    0x3F, 0, 0, 0, 0, 0x40, 0x01, 0
  };

  const byte oil[8] = {
    0x35, 0xF0, 0xFF, 0, 0, 0, 0, 0
  };

  setSlot(0x0C4, 200, 8, steering);
  setSlot(0x12F, 100, 8, dme);
  setSlot(0x381, 1000, 8, oil);

  setIndicator(0x80);
  setLights(0x00);
  setHandbrake(false);

  Serial.println(F("OK NORMAL"));
}

// ========================================
// SERIAL HELPERS
// ========================================

bool number(const char *s, byte base,
            unsigned long limit,
            unsigned long &out) {

  if (!s || !*s || *s == '-' || *s == '+')
    return false;

  char *end;
  out = strtoul(s, &end, base);

  return *end == '\0' && out <= limit;
}

void result(bool ok) {
  Serial.println(ok ? F("OK") : F("ERR"));
}

void help() {
  Serial.println(F("=== E90 SERIAL LAB v0.4.4 ==="));
  Serial.println(F("HELP | STATUS | NORMAL | STOP | CANRESET | CLOCKOFF"));
  Serial.println(F("IGN 0/1 | RPM 0..6000"));
  Serial.println(F("SPEED 0..260/OFF"));
  Serial.println(F("FUEL 0..100/OFF"));
  Serial.println(F("ENGINE 0/1/OFF"));
  Serial.println(F("CONSUMPTION 0..30"));
  Serial.println(F("COOLANT 0..150 | OILTEMP 0..150"));
  Serial.println(F("ABS 0/1 | SRS 0/1 | EPS 0/1"));
  Serial.println(F("GEAR P/R/N/D/1..8/OFF"));
  Serial.println(F("IND OFF/LEFT/RIGHT/HAZARD"));
  Serial.println(F("BACKLIGHT 0/1 | HIGHBEAM 0/1"));
  Serial.println(F("FOGFRONT 0/1 | FOGREAR 0/1"));
  Serial.println(F("LIGHTS HEX | BRIGHTNESS 0..100"));
  Serial.println(F("HANDBRAKE 0/1"));
  Serial.println(F("TIME HH:MM:SS | DATE YYYY-MM-DD"));
  Serial.println(F("CC ID_DECIMAL 0/1"));
  Serial.println(F("TX ID [0..8 BYTES]"));
  Serial.println(F("ADD ID PERIOD_MS BYTE..."));
  Serial.println(F("DEL ID | LIST | CLEAR | RX 0/1"));
  Serial.println(F("CAMLED 0/1 | CAMLED PULSE 1..60000"));
}

void status() {
  Serial.print(F("READY=")); Serial.print(ready);
  Serial.print(F(" FW=0.4.4"));
  Serial.print(F(" IGN=")); Serial.print(ign);
  Serial.print(F(" BASE_TX=")); Serial.print(baseTx);
  Serial.print(F(" RPM=")); Serial.print(rpm);
  Serial.print(F(" SPEED=")); Serial.print(speedKmh);
  Serial.print(F(" SPEED_TX=")); Serial.print(speedEnabled);
  Serial.print(F(" FUEL=")); Serial.print(fuelTarget / 10.0, 1);
  Serial.print(F(" FUEL_TX=")); Serial.print(fuelEnabled);
  Serial.print(F(" CONS=")); Serial.print(consumption / 10.0, 1);
  Serial.print(F(" LIGHTS=")); hexByte(getLights());
  Serial.print(F(" ABS=")); Serial.print(absEnabled);
  Serial.print(F(" SRS=")); Serial.print(srsEnabled);
  Serial.print(F(" EPS=")); Serial.print(epsEnabled);
  Serial.print(F(" ENGINE_TX=")); Serial.print(engineEnabled);
  Serial.print(F(" RUNNING=")); Serial.print(ign && engineRunning);
  Serial.print(F(" GEAR_TX=")); Serial.print(gearEnabled);
  Serial.print(F(" CLOCK_TX=")); Serial.print(clockEnabled);
  Serial.print(F(" TX_OK=")); Serial.print(txOK);
  Serial.print(F(" TX_FAIL=")); Serial.print(txFail);
  Serial.print(F(" RX=")); Serial.print(rxCount);
  Serial.print(F(" CAMLED=")); Serial.print(cameraLedOn);

  if (ready) {
    Serial.print(F(" TEC="));
    Serial.print(CAN.errorCountTX());
    Serial.print(F(" REC="));
    Serial.print(CAN.errorCountRX());
    Serial.print(F(" EFLG=")); hexByte(CAN.getError());
    Serial.print(F(" CANCTRL=")); hexByte(canRegister(0x0F));
    Serial.print(F(" CANSTAT=")); hexByte(canRegister(0x0E));
    Serial.print(F(" TXB0=")); hexByte(canRegister(0x30));
    Serial.print(F(" TXB1=")); hexByte(canRegister(0x40));
    Serial.print(F(" TXB2=")); hexByte(canRegister(0x50));
  }

  Serial.println();
}

void listFrames() {
  for (byte i = 0; i < SLOT_COUNT; i++) {
    FrameSlot &s = slots[i];

    if (!s.active) continue;

    Serial.print(F("ADD "));
    Serial.print(s.id, HEX);
    Serial.print(' ');
    Serial.print(s.period);

    for (byte j = 0; j < s.len; j++) {
      Serial.print(' ');
      hexByte(s.data[j]);
    }

    Serial.println();
  }
}

void stopOutputs() {
  setCameraLed(false, 0);
  clearSlots();

  ign = false;
  baseTx = false;

  rpm = 0;
  speedKmh = 0;
  consumption = 0;

  speedEnabled = false;
  fuelEnabled = false;
  absEnabled = false;
  srsEnabled = false;
  epsEnabled = false;
  engineEnabled = false;
  engineRunning = false;
  gearEnabled = false;

  clockEnabled = false;
}

void stopAll() {
  stopOutputs();
  if (ready && !abortPending()) {
    ready = false;
    Serial.println(F("ERR CAN ABORT; USE CANRESET"));
    return;
  }
  Serial.println(F("OK STOP"));
}

// ========================================
// COMMAND PARSER
// ========================================

void command(char *s) {
  for (char *p = s; *p; p++)
    *p = toupper((unsigned char)*p);

  char *argv[12];
  byte argc = 0;

  char *p = strtok(s, " \t");

  while (p && argc < 12) {
    argv[argc++] = p;
    p = strtok(NULL, " \t");
  }

  if (p || !argc) return;

  const char *cmd = argv[0];
  unsigned long v, id, period = 0;

  // Independent of CAN readiness; useful for camera-only calibration.
  if (!strcmp(cmd, "CAMLED")) {
    if (argc == 2 && number(argv[1], 10, 1, v)) {
      setCameraLed(v != 0, 0);
      result(true);
    } else if (argc == 3 && !strcmp(argv[1], "PULSE") &&
               number(argv[2], 10, 60000, v) && v > 0) {
      setCameraLed(true, v);
      result(true);
    } else {
      result(false);
    }
    return;
  }

  if (!strcmp(cmd, "HELP")) {
    help();
    return;
  }

  if (!strcmp(cmd, "STATUS")) {
    status();
    return;
  }

  if (!strcmp(cmd, "NORMAL")) {
    normalProfile();
    return;
  }

  if (!strcmp(cmd, "LIST")) {
    listFrames();
    return;
  }

  if (!strcmp(cmd, "CLEAR")) {
    clearSlots();
    result(true);
    return;
  }

  if (!strcmp(cmd, "STOP")) {
    stopAll();
    return;
  }

  if (!strcmp(cmd, "CANRESET")) {
    stopOutputs();
    ready = initCan();
    Serial.println(ready ? F("OK CANRESET") : F("ERR CANRESET"));
    return;
  }

  if (!strcmp(cmd, "CLOCKOFF")) {
    clockEnabled = false;
    result(true);
    return;
  }

  if (argc == 3 && !strcmp(cmd, "CC")) {
    if (number(argv[1], 10, 65535, id) &&
        number(argv[2], 10, 1, v)) {

      if (ready) {
        sendCC(id, v);
        result(true);
      } else result(false);

      return;
    }
  }

  if (argc == 2) {

    if (!strcmp(cmd, "IGN") &&
        number(argv[1], 10, 1, v)) {

      ign = v;
      baseTx = true;

      if (!ign) {
        rpm = 0;
        speedKmh = 0;
      }

      last100 = millis() - 100;

      result(true);
      return;
    }

    if (!strcmp(cmd, "RPM") &&
        number(argv[1], 10, 6000, v)) {
      rpm = v;
      result(true);
      return;
    }

    if (!strcmp(cmd, "SPEED")) {
      if (!strcmp(argv[1], "OFF")) {
        speedKmh = 0;
        speedEnabled = false;
      } else if (number(argv[1], 10, 260, v)) {
        speedKmh = v;
        speedEnabled = true;
      } else {
        result(false);
        return;
      }

      result(true);
      return;
    }

    if (!strcmp(cmd, "FUEL")) {
      if (!strcmp(argv[1], "OFF")) {
        fuelEnabled = false;
      } else if (number(argv[1], 10, 100, v)) {
        fuelTarget = v * 10;

        if (!fuelEnabled)
          fuelCurrent = fuelTarget;

        fuelEnabled = true;
      } else {
        result(false);
        return;
      }

      result(true);
      return;
    }

    if (!strcmp(cmd, "ENGINE")) {
      if (!strcmp(argv[1], "OFF")) {
        engineEnabled = false;
      } else if (number(argv[1], 10, 1, v)) {
        engineEnabled = true;
        engineRunning = v;
      } else {
        result(false);
        return;
      }

      result(true);
      return;
    }

    if (!strcmp(cmd, "CONSUMPTION")) {
      char *end;
      double x = strtod(argv[1], &end);

      if (*end || !(x >= 0 && x <= 30)) {
        result(false);
        return;
      }

      consumption = (uint16_t)(x * 10 + 0.5);
      engineEnabled = true;

      result(true);
      return;
    }

    if (!strcmp(cmd, "COOLANT") &&
        number(argv[1], 10, 150, v)) {
      coolantTemp = v;
      result(true);
      return;
    }

    if (!strcmp(cmd, "OILTEMP") &&
        number(argv[1], 10, 150, v)) {
      oilTemp = v;
      result(true);
      return;
    }

    if (!strcmp(cmd, "ABS") &&
        number(argv[1], 10, 1, v)) {
      absEnabled = v;
      result(true);
      return;
    }

    if (!strcmp(cmd, "SRS") &&
        number(argv[1], 10, 1, v)) {
      srsEnabled = v;
      result(true);
      return;
    }

    if (!strcmp(cmd, "EPS") &&
        number(argv[1], 10, 1, v)) {
      epsEnabled = v;
      result(true);
      return;
    }

    if (!strcmp(cmd, "GEAR")) {
      if (!strcmp(argv[1], "OFF")) {
        gearEnabled = false;
        result(true);
        return;
      }

      byte newMode = 0;
      byte newManual = 0;

      if (!strcmp(argv[1], "P"))
        newMode = 0xE1;
      else if (!strcmp(argv[1], "R"))
        newMode = 0xD2;
      else if (!strcmp(argv[1], "N"))
        newMode = 0xB4;
      else if (!strcmp(argv[1], "D"))
        newMode = 0x78;
      else if (number(argv[1], 10, 8, v) && v) {
        newMode = 0x78;
        newManual = v;
      } else {
        result(false);
        return;
      }

      gearMode = newMode;
      manualGear = newManual;
      gearEnabled = true;

      result(true);
      return;
    }

    if (!strcmp(cmd, "IND")) {
      byte value;

      if (!strcmp(argv[1], "OFF")) value = 0x80;
      else if (!strcmp(argv[1], "LEFT")) value = 0x91;
      else if (!strcmp(argv[1], "RIGHT")) value = 0xA1;
      else if (!strcmp(argv[1], "HAZARD")) value = 0xB1;
      else {
        result(false);
        return;
      }

      result(setIndicator(value));
      return;
    }

    if (!strcmp(cmd, "LIGHTS") &&
        number(argv[1], 16, 255, v)) {
      result(setLights(v));
      return;
    }

    byte mask = 0;

    if (!strcmp(cmd, "BACKLIGHT")) mask = 0x04;
    if (!strcmp(cmd, "HIGHBEAM")) mask = 0x02;
    if (!strcmp(cmd, "FOGFRONT")) mask = 0x20;
    if (!strcmp(cmd, "FOGREAR")) mask = 0x40;

    if (mask && number(argv[1], 10, 1, v)) {
      byte lights = getLights();

      if (v) lights |= mask;
      else lights &= ~mask;

      result(setLights(lights));
      return;
    }

    if (!strcmp(cmd, "BRIGHTNESS") &&
        number(argv[1], 10, 100, v)) {
      result(setBrightness(v));
      return;
    }

    if (!strcmp(cmd, "HANDBRAKE") &&
        number(argv[1], 10, 1, v)) {
      result(setHandbrake(v));
      return;
    }

    if (!strcmp(cmd, "TIME")) {
      unsigned int h, m, sec;
      char extra;

      if (sscanf(argv[1], "%2u:%2u:%2u%c",
                 &h, &m, &sec, &extra) != 3 ||
          h > 23 || m > 59 || sec > 59) {
        result(false);
        return;
      }

      clockHour = h;
      clockMinute = m;
      clockSecond = sec;

      clockEnabled = true;
      lastClockTick = millis();

      deleteSlots(0x39E);

      result(true);
      return;
    }

    if (!strcmp(cmd, "DATE")) {
      unsigned int y, m, d;
      char extra;

      if (sscanf(argv[1], "%4u-%2u-%2u%c",
                 &y, &m, &d, &extra) != 3 ||
          y < 2000 || y > 2099 ||
          m < 1 || m > 12 ||
          d < 1 || d > daysInMonth(y, m)) {
        result(false);
        return;
      }

      clockYear = y;
      clockMonth = m;
      clockDay = d;

      result(true);
      return;
    }

    if (!strcmp(cmd, "RX") &&
        number(argv[1], 10, 1, v)) {
      monitorRx = v;
      result(true);
      return;
    }

    if (!strcmp(cmd, "DEL") &&
        number(argv[1], 16, 0x7FF, id)) {
      deleteSlots(id);
      result(true);
      return;
    }
  }

  bool add = !strcmp(cmd, "ADD");
  bool send = !strcmp(cmd, "TX");

  if (add || send) {
    byte first = add ? 3 : 2;

    if (argc < first || (add && argc == first) ||
        argc - first > 8 ||
        !number(argv[1], 16, 0x7FF, id) ||
        (add && (!number(argv[2], 10, 60000, period)
                 || period < 10))) {

      Serial.println(F("ERR FRAME SYNTAX"));
      return;
    }

    // A one-shot raw TX can use the built-in IDs only with the scheduler
    // stopped and no competing slot/clock. ADD retains the old restriction.
    if (reservedID(id) && !(send && !baseTx && !ign && !clockEnabled && findSlot(id) < 0)) {
      Serial.println(F("ERR RESERVED ID"));
      return;
    }

    if (!ready) {
      Serial.println(F("ERR CAN NOT READY"));
      return;
    }

    byte data[8] = {0};
    byte len = argc - first;

    for (byte i = 0; i < len; i++) {
      if (!number(argv[first + i], 16, 255, v)) {
        result(false);
        return;
      }

      data[i] = v;
    }

    if (send) {
      byte r = transmit(id, len, data);
      Serial.print(F("TX RESULT="));
      Serial.println(r);
    } else {
      result(setSlot(id, period, len, data));
    }

    return;
  }

  Serial.println(F("ERR COMMAND (HELP)"));
}

// ========================================
// SERIAL SERVICE
// ========================================

void serviceSerial() {
  for (byte n = 0;
       n < 48 && Serial.available(); n++) {

    char c = Serial.read();

    if (c == '\r' || c == '\n') {
      if (overflow) {
        Serial.println(F("ERR LINE TOO LONG"));
      } else if (used) {
        line[used] = 0;
        command(line);
      }

      used = 0;
      overflow = false;

    } else if (!overflow) {
      if (used < sizeof(line) - 1)
        line[used++] = c;
      else
        overflow = true;
    }
  }
}

// ========================================
// CAN SCHEDULER
// ========================================

void serviceCAN() {
  if (!ready) return;

  uint32_t now = millis();

  if (baseTx) {
    if (now - lastIgnCounter >= 1400) {
      ignitionCounter++;
      lastIgnCounter = now;
    }
    if (now - lastRPM >= 20) {
      lastRPM = now;
      sendRPM();
    }
    if (now - last100 >= 100) {
      last100 = now;

      sendIgnition();

      if (speedEnabled) sendSpeed();
      if (engineEnabled) sendEngine();
      if (epsEnabled) sendEPS();
    }

    if (now - last200 >= 200) {
      last200 = now;

      if (fuelEnabled) sendFuel();
      if (absEnabled) sendABS();
      if (srsEnabled) sendSRS();
      if (gearEnabled && ign) sendGear();
    }

    if (now - last1000 >= 1000) {
      last1000 = now;

      if (clockEnabled) sendClock();
    }
  }

  for (byte i = 0; i < SLOT_COUNT; i++) {
    FrameSlot &s = slots[i];

    if (s.active && now - s.last >= s.period) {
      s.last = now;
      transmit(s.id, s.len, s.data);
    }
  }

  for (byte n = 0;
       n < 4 && CAN.checkReceive() == CAN_MSGAVAIL;
       n++) {

    unsigned long id;
    byte len = 0;
    byte data[8];

    if (CAN.readMsgBuf(&id, &len, data) != CAN_OK)
      break;

    rxCount++;

    if (monitorRx && Serial &&
        Serial.availableForWrite() >= 48) {

      Serial.print(F("RX "));
      Serial.print(id, HEX);

      for (byte i = 0; i < len && i < 8; i++) {
        Serial.print(' ');
        hexByte(data[i]);
      }

      Serial.println();
    }
  }
}

// ========================================
// SETUP / LOOP
// ========================================

void setup() {
  digitalWrite(CAMERA_LED_PIN, LOW);
  digitalWrite(CAMERA_LED_RETURN_PIN, LOW);
  pinMode(CAMERA_LED_RETURN_PIN, OUTPUT);
  pinMode(CAMERA_LED_PIN, OUTPUT);
  setCameraLed(false, 0);
  Serial.begin(115200);
  delay(2000);

  ready = initCan();

  lastRPM = millis() - 20;
  last100 = millis() - 100;
  last200 = millis() - 200;
  last1000 = millis() - 1000;
  lastIgnCounter = millis();
  lastClockTick = millis();

  Serial.println(
    ready ? F("CAN INIT OK") : F("CAN INIT FAIL")
  );

  help();
}

void loop() {
  serviceCameraLed();
  advanceClock();
  serviceCAN();
  serviceSerial();
}