/*
  OpenCollimator Motor Protocol (OCMP) v1 - reference firmware
  ------------------------------------------------------------
  Drives up to 3 stepper motors through STEP/DIR drivers (A4988, DRV8825,
  TMC2208/2209 in standalone mode...) from an Arduino Uno/Nano, ESP32 or
  Raspberry Pi Pico (Arduino core). One motor per collimation screw.

  Talk to it at 115200 baud, one command per line:
    HELLO            -> OK OCMP 1 3 OCMP-Stepper
    MOVE <axis> <n>  -> OK     (relative move, n signed steps, axis 0..2)
    MOVING           -> OK 0|1
    POS              -> OK p0 p1 p2
    STOP             -> OK     (stops all motors immediately)
    ENABLE 0|1       -> OK     (power drivers off/on)

  Wiring (change the pin table below to match your board):
    motor 0: STEP 2, DIR 5     motor 1: STEP 3, DIR 6     motor 2: STEP 4, DIR 7
    shared ENABLE pin 8 (active LOW, as on CNC shields)
  An optional emergency-stop button between pin 9 and GND stops all motors.

  License: GPL-3.0-or-later, part of OpenCollimator.
*/

const int NAXES = 3;
const int STEP_PIN[NAXES] = {2, 3, 4};
const int DIR_PIN[NAXES]  = {5, 6, 7};
const int ENABLE_PIN = 8;        // -1 if not used
const int ESTOP_PIN = 9;         // -1 if not used
const unsigned int STEP_US = 1500;  // microseconds between steps (speed); larger = slower, more torque
const long MAX_MOVE = 20000;     // refuse larger single moves

long position[NAXES] = {0, 0, 0};
long remaining[NAXES] = {0, 0, 0};
unsigned long lastStep = 0;
String line;

void setup() {
  Serial.begin(115200);
  for (int i = 0; i < NAXES; i++) {
    pinMode(STEP_PIN[i], OUTPUT);
    pinMode(DIR_PIN[i], OUTPUT);
  }
  if (ENABLE_PIN >= 0) { pinMode(ENABLE_PIN, OUTPUT); digitalWrite(ENABLE_PIN, LOW); }
  if (ESTOP_PIN >= 0) pinMode(ESTOP_PIN, INPUT_PULLUP);
}

void stopAll() {
  for (int i = 0; i < NAXES; i++) remaining[i] = 0;
}

bool moving() {
  for (int i = 0; i < NAXES; i++) if (remaining[i] != 0) return true;
  return false;
}

void handle(String cmd) {
  cmd.trim();
  if (cmd.length() == 0) return;
  int sp = cmd.indexOf(' ');
  String word = sp < 0 ? cmd : cmd.substring(0, sp);
  String rest = sp < 0 ? "" : cmd.substring(sp + 1);
  word.toUpperCase();

  if (word == "HELLO") {
    Serial.print("OK OCMP 1 "); Serial.print(NAXES); Serial.println(" OCMP-Stepper");
  } else if (word == "MOVE") {
    int sp2 = rest.indexOf(' ');
    if (sp2 < 0) { Serial.println("ERR usage MOVE axis steps"); return; }
    int axis = rest.substring(0, sp2).toInt();
    long n = rest.substring(sp2 + 1).toInt();
    if (axis < 0 || axis >= NAXES) { Serial.println("ERR bad axis"); return; }
    if (n > MAX_MOVE || n < -MAX_MOVE) { Serial.println("ERR move too large"); return; }
    if (ESTOP_PIN >= 0 && digitalRead(ESTOP_PIN) == LOW) { Serial.println("ERR emergency stop pressed"); return; }
    remaining[axis] += n;
    Serial.println("OK");
  } else if (word == "MOVING") {
    Serial.print("OK "); Serial.println(moving() ? 1 : 0);
  } else if (word == "POS") {
    Serial.print("OK");
    for (int i = 0; i < NAXES; i++) { Serial.print(' '); Serial.print(position[i]); }
    Serial.println();
  } else if (word == "STOP") {
    stopAll();
    Serial.println("OK");
  } else if (word == "ENABLE") {
    if (ENABLE_PIN >= 0) digitalWrite(ENABLE_PIN, rest.toInt() ? LOW : HIGH);
    Serial.println("OK");
  } else {
    Serial.println("ERR unknown command");
  }
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') { handle(line); line = ""; }
    else if (c != '\r' && line.length() < 64) line += c;
  }
  if (ESTOP_PIN >= 0 && digitalRead(ESTOP_PIN) == LOW) stopAll();

  unsigned long now = micros();
  if (moving() && now - lastStep >= STEP_US) {
    lastStep = now;
    for (int i = 0; i < NAXES; i++) {
      if (remaining[i] == 0) continue;
      int dir = remaining[i] > 0 ? 1 : -1;
      digitalWrite(DIR_PIN[i], dir > 0 ? HIGH : LOW);
      digitalWrite(STEP_PIN[i], HIGH);
      delayMicroseconds(3);
      digitalWrite(STEP_PIN[i], LOW);
      remaining[i] -= dir;
      position[i] += dir;
    }
  }
}
