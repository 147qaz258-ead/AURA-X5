/*
 * AURA-X5 V4 Motorized Turntable Firmware (Arduino + Gravity IO Expansion Shield)
 * Hardware:
 *   - Pin D9  : MG996R / DS3218 (180-deg edition) PWM signal wire (power MUST come from external 5V/2A+ into shield)
 *   - Pin D2  : Optional physical APPROVE push button (active LOW, INPUT_PULLUP)
 *   - Pin D3  : Optional physical REJECT  push button (active LOW, INPUT_PULLUP)
 * Serial Protocol (115200 baud, newline-terminated):
 *   Commands RX -> ANGLE:<30..150> | HOME | NOD | PRIVACY | LEFT | RIGHT | PING
 *   Events   TX -> POS:<deg> | BTN:APPROVE | BTN:REJECT | PONG:MG996R_TURNTABLE_V1
 */

#include <Servo.h>

static const int PIN_SERVO = 9;
static const int PIN_BTN_APPROVE = 2;
static const int PIN_BTN_REJECT = 3;

static const int MIN_SAFE_ANGLE = 30;   // Prevents twisting rear HDMI / power cables
static const int MAX_SAFE_ANGLE = 150;
static const int CENTER_ANGLE = 90;

Servo turntableServo;
int currentAngle = CENTER_ANGLE;
int targetAngle = CENTER_ANGLE;
unsigned long lastStepMs = 0;
unsigned long lastBtnMs = 0;
String rxBuffer = "";

int clampSafe(int deg) {
  if (deg < MIN_SAFE_ANGLE) return MIN_SAFE_ANGLE;
  if (deg > MAX_SAFE_ANGLE) return MAX_SAFE_ANGLE;
  return deg;
}

void setTarget(int deg) {
  targetAngle = clampSafe(deg);
}

void performNod() {
  int base = targetAngle;
  int left = clampSafe(base - 14);
  int right = clampSafe(base + 14);
  for (int a = currentAngle; a != left; a += (left > a ? 1 : -1)) {
    turntableServo.write(a);
    delay(16);
  }
  for (int a = left; a != right; a += (right > a ? 1 : -1)) {
    turntableServo.write(a);
    delay(16);
  }
  currentAngle = right;
  targetAngle = base;
}

void handleLine(String line) {
  line.trim();
  line.toUpperCase();
  if (line.length() == 0) return;

  if (line == "PING") {
    Serial.println("PONG:MG996R_TURNTABLE_V1");
  } else if (line == "HOME") {
    setTarget(CENTER_ANGLE);
  } else if (line == "LEFT") {
    setTarget(128);
  } else if (line == "RIGHT") {
    setTarget(52);
  } else if (line == "PRIVACY") {
    setTarget(145);
  } else if (line == "NOD") {
    performNod();
  } else if (line.startsWith("ANGLE:")) {
    int deg = line.substring(6).toInt();
    setTarget(deg);
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_BTN_APPROVE, INPUT_PULLUP);
  pinMode(PIN_BTN_REJECT, INPUT_PULLUP);
  turntableServo.attach(PIN_SERVO);
  turntableServo.write(CENTER_ANGLE);
  Serial.println("READY:MG996R_TURNTABLE_V1");
}

void loop() {
  while (Serial.available() > 0) {
    char ch = (char)Serial.read();
    if (ch == '\n' || ch == '\r') {
      handleLine(rxBuffer);
      rxBuffer = "";
    } else if (rxBuffer.length() < 48) {
      rxBuffer += ch;
    }
  }

  unsigned long now = millis();
  // Smooth S-curve-like 20ms incremental easing
  if (now - lastStepMs >= 20) {
    lastStepMs = now;
    if (currentAngle != targetAngle) {
      int diff = targetAngle - currentAngle;
      int step = (abs(diff) > 12) ? 2 : 1;
      currentAngle += (diff > 0) ? step : -step;
      turntableServo.write(currentAngle);
      if (currentAngle == targetAngle) {
        Serial.print("POS:");
        Serial.println(currentAngle);
      }
    }
  }

  if (now - lastBtnMs >= 250) {
    if (digitalRead(PIN_BTN_APPROVE) == LOW) {
      lastBtnMs = now;
      Serial.println("BTN:APPROVE");
    } else if (digitalRead(PIN_BTN_REJECT) == LOW) {
      lastBtnMs = now;
      Serial.println("BTN:REJECT");
    }
  }
}
