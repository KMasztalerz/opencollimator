# Motorised collimation (experimental)

![Motorised collimation dialog](images/motorised-collimation-dialog.png)

OpenCollimator can turn the collimation screws for you with motors and close the loop on the
star image. This part is **experimental**: test it with *Dry run* first, use small limits, and
keep STOP (Esc) at hand.

Open it with *Menu → Motorised collimation (experimental)...*.

## How it works

1. **Learn.** Each motor is moved by the *learning probe* (for example 200 steps) and moved back.
   The change in the shadow offset gives a 2×N response matrix: how many pixels the shadow moves
   per step of each motor. The software does not need to know your telescope design, which way
   the screws turn, or the gear ratio.
2. **Correct.** The move that cancels the current offset is the least-squares solution of
   `response × steps = −offset`. With three screws the minimum-norm solution spreads the work over
   all of them. Moves are scaled by a gain of 0.7 and clipped to the *largest single move*.
3. **Settle and repeat.** After the motors stop, the software waits, averages the measurement
   (the mount brings the star back if *Auto-centre* is on) and repeats until ΔR stays
   below the *target* twice in a row.
4. **Safety.** If a correction makes things clearly worse the response is relearned once; if it
   is still diverging, or after 15 iterations, the run stops. It also stops, with a message, when a motor
   refuses a move, when the star is lost for 30 s, or when a very large error does not get smaller. In that
   last case align the mirrors roughly by hand first: the ring is then too distorted to judge progress.

## Safety features

| Feature | Meaning |
|---|---|
| Dry run | Planned moves are logged and shown, nothing moves. On by default. |
| Largest single move | Any single move above this is refused. |
| Travel limit from start | A motor may never end further than ± this many steps from where the session started. |
| Session travel | Total steps a motor may move in one session (default 20 000). |
| Return to start | Undoes every move made since the motors were connected. |
| Move log | Every move (and every refused move) with the time and the measurement that triggered it. *Save move log...* writes it as CSV. |
| Emergency stop | Halts all motors and blocks new moves until released. |

## Supported motor hardware

### Focusers as screw motors (works today)
Many stepper focusers are already ASCOM, Alpaca or INDI devices. Couple one stepper to each
collimation screw (flexible shaft coupler, GT2 belt, or a 3D-printed adapter) and choose:

* **ASCOM focusers** (Windows): enter three ProgIDs separated by commas, or leave empty to pick
  each one in the ASCOM Chooser.
* **Alpaca focusers**: `host:port 0,1,2` (server address, then device numbers).
* **INDI focusers**: `localhost:7624 Focuser A,Focuser B,Focuser C`.

Relative and absolute focusers both work. Disable any backlash compensation in the focuser
driver or set it to match your screws.

### DIY boards: the OCMP protocol
The **OpenCollimator Motor Protocol** (OCMP) is a plain-text, line-based protocol that any
microcontroller can speak over USB serial (115 200 baud) or TCP. Each command is one line ending
in `\n`; each reply is one line beginning with `OK` or `ERR`.

| Command | Reply | Meaning |
|---|---|---|
| `HELLO` | `OK OCMP 1 <axes> <name>` | Handshake: protocol name, protocol version, motor count, board name |
| `MOVE <axis> <steps>` | `OK` | Start a relative move; axis counts from 0; steps are signed |
| `MOVING` | `OK 0` or `OK 1` | Whether any motor is still moving |
| `POS` | `OK <p0> <p1> ...` | Step counters since power-up |
| `STOP` | `OK` | Stop all motors immediately |
| `ENABLE <0\|1>` | `OK` | Power the drivers off/on (optional) |

Errors are reported as `ERR <text>`. Future versions will raise the version number in `HELLO`;
clients must accept extra words after the name and boards must reply `ERR unknown command`
to commands they do not know, so old and new sides keep working together.

The [reference firmware](../firmware/ocmp_stepper/ocmp_stepper.ino) drives three steppers through
STEP/DIR drivers (A4988, DRV8825, TMC2208/2209) on an Arduino Uno/Nano with a CNC shield, an
ESP32 or a Raspberry Pi Pico, with an optional hardware emergency-stop button.

Connection string: the serial port (`COM5`, `/dev/ttyACM0`) or `host:port` for a WiFi board.

### Plug-in drivers
A vendor or a contributor can publish a separate Python package with a driver for any
motorised collimation kit. The class subclasses
`opencollimator.drivers.collimator.base.Collimator`, takes one string argument (the connection
string), and implements `connect`, `disconnect`, `_move`, `is_moving` and `abort`. The safety
layer (limits, dry run, journal, return to start, emergency stop) comes from the base class.

Register it in the package's `pyproject.toml`:

```toml
[project.entry-points."opencollimator.collimators"]
acme-tilt = "acme_opencollimator:AcmeCollimator"
```

After `pip install acme-opencollimator` the driver appears as *Plug-in: acme-tilt*.

## Mechanical tips
* Couple the motors with some compliance (flexible couplers, belts) so a misaligned shaft does not
  load the screw.
* Use enough reduction that one step is a very small screw turn: 0.1° or less per step is a good start.
* SCT secondaries: never let motors back a screw out completely. Set the travel limit accordingly.
* Newtonian primaries with locking screws: loosen the locks before a session.
