import math
import socket
import threading

import pytest

from opencollimator.analysis.pipeline import Analyzer
from opencollimator.control.autocollim import AState, AutoCollimator
from opencollimator.drivers.collimator.base import CollimatorError
from opencollimator.drivers.collimator.simulator import SimulatorCollimator
from opencollimator.drivers.collimator.textproto import TextProtocolCollimator
from opencollimator.simulation import SkyModel


def test_closed_loop_collimation_converges():
    sky = SkyModel(rng_seed=4, collim_x=0.15, collim_y=-0.1, jitter_px=0.4, drift_x_px_s=0, drift_y_px_s=0)
    motors = SimulatorCollimator(sky, realtime=False)
    motors.connect()
    ctl = AutoCollimator(motors, log=lambda *_: None)
    ctl.settle_s = 0.1
    ctl.average_s = 0.3
    a = Analyzer(255, 0.5)
    m = a.process(sky.render(), 0.0)
    a.select_star(m.star.x, m.star.y)
    ctl.start(0.0)
    t = 0.0
    while t < 60 and ctl.active:
        t += 0.05
        m = a.process(sky.render(), t)
        d = m.donut
        ctl.update((d.offset_x, d.offset_y) if d is not None and d.valid else None, t)
    assert ctl.state == AState.DONE, ctl.state
    assert math.hypot(sky.collim_x, sky.collim_y) * sky.defocus_px < 1.5


def test_move_limit_and_emergency_stop():
    motors = SimulatorCollimator(SkyModel(rng_seed=1), realtime=False)
    motors.connect()
    with pytest.raises(CollimatorError):
        motors.move(0, 10_000)
    motors.emergency_stop()
    with pytest.raises(CollimatorError):
        motors.move(0, 10)


def test_text_protocol_driver():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    log = []

    def serve():
        conn, _ = srv.accept()
        f = conn.makefile("rwb")
        for line in f:
            cmd = line.decode().strip()
            log.append(cmd)
            reply = {"HELLO": "OK OCMP 1 3 Test board", "MOVING": "OK 0", "STOP": "OK", "POS": "OK 5 0 -5"}
            if cmd.startswith("MOVE 9"):
                out = "ERR bad axis"
            else:
                out = reply.get(cmd.split()[0], "OK")
            f.write((out + "\n").encode())
            f.flush()
        conn.close()

    threading.Thread(target=serve, daemon=True).start()
    c = TextProtocolCollimator(f"127.0.0.1:{port}")
    assert "3 motors" in c.connect()
    c.move(1, -40)
    assert not c.is_moving()
    assert c.positions() == [5, 0, -5]
    with pytest.raises(CollimatorError):
        c.cmd("MOVE 9 1")
    c.disconnect()
    srv.close()
    assert "MOVE 1 -40" in log and "STOP" in log


def test_dry_run_limits_journal_and_return_to_start(tmp_path):
    sky = SkyModel(rng_seed=1)
    motors = SimulatorCollimator(sky, realtime=False)
    motors.connect()
    motors.travel_limit = 300
    start = (sky.collim_x, sky.collim_y)
    motors.move(0, 200, "test")
    motors.move(1, -150, "test")
    with pytest.raises(CollimatorError):
        motors.move(0, 200)  # would end 400 steps from start
    assert motors.session_position == [200, -150, 0]
    motors.return_to_start()
    assert motors.session_position == [0, 0, 0]
    assert (sky.collim_x, sky.collim_y) == pytest.approx(start)
    motors.dry_run = True
    before = (sky.collim_x, sky.collim_y)
    motors.move(2, 100, "dry")
    assert (sky.collim_x, sky.collim_y) == before
    assert motors.journal[-1].executed is False
    motors.save_journal(tmp_path / "j.csv")
    text = (tmp_path / "j.csv").read_text()
    assert "refused" in text and "return to start" in text


def test_indi_focuser_and_mount_against_fake_server():
    import time as _t

    from opencollimator.drivers.collimator.indi import IndiFocuserCollimator
    from opencollimator.drivers.mount.base import Direction
    from opencollimator.drivers.mount.indi import IndiMount

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(2)
    port = srv.getsockname()[1]
    got = []
    defs = (
        '<defSwitchVector device="Foc A" name="CONNECTION" state="Ok"><defSwitch name="CONNECT">On</defSwitch>'
        '<defSwitch name="DISCONNECT">Off</defSwitch></defSwitchVector>'
        '<defNumberVector device="Foc A" name="REL_FOCUS_POSITION" state="Idle">'
        '<defNumber name="FOCUS_RELATIVE_POSITION">0</defNumber></defNumberVector>'
        '<defSwitchVector device="Scope" name="CONNECTION" state="Ok"><defSwitch name="CONNECT">On</defSwitch>'
        '</defSwitchVector>'
        '<defNumberVector device="Scope" name="TELESCOPE_TIMED_GUIDE_NS" state="Idle">'
        '<defNumber name="TIMED_GUIDE_N">0</defNumber><defNumber name="TIMED_GUIDE_S">0</defNumber>'
        '</defNumberVector>'
    )

    def serve():
        for _ in range(2):
            conn, _ = srv.accept()

            def handle(c):
                c.settimeout(3)
                try:
                    while True:
                        d = c.recv(4096)
                        if not d:
                            break
                        got.append(d.decode())
                        if b"getProperties" in d:
                            c.sendall(defs.encode())
                except OSError:
                    pass
            threading.Thread(target=handle, args=(conn,), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    foc = IndiFocuserCollimator(f"127.0.0.1:{port}", ["Foc A"])
    foc.connect()
    foc.move(0, -120, "test")
    mount = IndiMount(f"127.0.0.1:{port}")
    assert "Scope" in mount.connect()
    mount.pulse(Direction.SOUTH, 300)
    _t.sleep(0.3)
    foc.disconnect()
    mount.disconnect()
    srv.close()
    text = "".join(got)
    assert "FOCUS_INWARD" in text and ">120.0<" in text
    assert 'name="TIMED_GUIDE_S">300.0<' in text


def test_large_error_steers_by_bright_side_then_finishes_on_the_shadow():
    """A big miscollimation gives a lopsided ring with no usable shadow fit: the loop steers by the coarse
    reading (half-size steps, never 'done'), relearns once shadows come back, then finishes normally."""
    # the diffraction model shows real coma (the simple model never makes a lopsided ring)
    sky = SkyModel(rng_seed=5, collim_x=0.45, collim_y=0.10, jitter_px=0.3, drift_x_px_s=0, drift_y_px_s=0,
                   quality="high")
    motors = SimulatorCollimator(sky, realtime=False)
    motors.connect()
    logs = []
    ctl = AutoCollimator(motors, log=logs.append)
    ctl.settle_s = 0.1
    ctl.average_s = 0.3
    ctl.max_iterations = 30
    a = Analyzer(255, 0.5)
    m = a.process(sky.render(), 0.0)
    a.select_star(m.star.x, m.star.y)
    ctl.start(0.0)
    t, coarse_seen = 0.0, 0
    while t < 150 and ctl.active:
        t += 0.1
        sky.star_x, sky.star_y = 640.0, 480.0  # the app's auto-centre keeps the star in view
        m = a.process(sky.render(), t)
        d = m.donut
        if m.coarse and d is not None:
            coarse_seen += 1
            ctl.update((d.asymmetry_x, d.asymmetry_y), t, coarse=True)
        else:
            ctl.update((d.offset_x, d.offset_y) if d is not None and d.valid else None, t)
    assert coarse_seen > 0  # the large error was read as coarse at first
    assert any("learning the motor response again" in x for x in logs)
    assert ctl.state == AState.DONE, (ctl.state, logs[-5:])
    assert math.hypot(sky.collim_x, sky.collim_y) * sky.defocus_px < 1.5


def test_coarse_readings_never_count_as_collimated():
    motors = SimulatorCollimator(SkyModel(rng_seed=1), realtime=False)
    motors.connect()
    ctl = AutoCollimator(motors, log=lambda *_: None)
    ctl.settle_s = ctl.average_s = 0.0
    ctl.response = [[1e-3, 0, -1e-3], [0, 1e-3, 1e-3]]
    import numpy as np
    ctl.response = np.array(ctl.response)
    ctl.start(0.0, learn=False)
    for i in range(10):
        ctl.update((0.0, 0.0), 1.0 + i, coarse=True)  # a zero coarse reading is not "collimated"
    assert ctl.state != AState.DONE
