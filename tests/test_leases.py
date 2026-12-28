"""One lease after another on the same exporter: what a lease did, or left running, must not
reach the pod once it has ended, and the next lease starts from the exporter configuration."""

import threading
import time
from types import SimpleNamespace

import can
import pytest
from embeddedci.benchpod.can import CanBus, CanReadResult

from jumpstarter_driver_benchpod.driver import BenchPod

from jumpstarter.common.utils import serve


class Pod:
    """A fake SDK pod: a CAN port that receives nothing, and a log of what was asked of it."""

    def __init__(self, log):
        self.log = log
        self.wiring = SimpleNamespace(supply="5v", la_mv=3300)

    def status(self):
        return {"version": "4.2.7", "la_voltage": None}

    def get_la_voltage(self):
        return SimpleNamespace(voltage=None)

    def set_la_voltage(self, voltage):
        self.log.append(("set_la_voltage", voltage))

    def open_can(self, **kw):
        return CanBus(self, **kw)

    def can_config(self, **kw):
        self.log.append(("config", kw["term"]))
        return {}

    def can_write(self, can_id, data=None, *, ext=False, rtr=False, fd=None, brs=None):
        self.log.append(("write", can_id, fd))
        return {}

    def can_read(self, *, max_frames=8):
        return CanReadResult.from_reply({"frames": [], "pending": 0})

    def can_respond_clear(self):
        return {}

    def can_disable(self):
        self.log.append(("disable",))
        return {}

    def can_term(self, on):
        self.log.append(("term", on))
        return {}

    def close(self):
        self.log.append(("close",))


def _exporter(**config):
    """A driver whose every connection is a new fake pod; ``log`` records the connections too."""
    log = []
    drv = BenchPod(connection="fake", **config)

    def connect(connection, **kwargs):
        log.append(("connect", kwargs.get("la_voltage")))
        return Pod(log)

    drv.pod.connect = connect
    return drv, log


def _count(log, kind):
    return sum(1 for entry in log if entry[0] == kind)


def _wait(check, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def test_voltage_is_left_to_the_sdk():
    """Connecting and reading status select no I/O voltage: the SDK does that, with its checks."""
    drv, log = _exporter()
    with serve(drv) as client:
        client.instrument.pod_status()
    assert log[0] == ("connect", None) and _count(log, "set_la_voltage") == 0


def test_configured_voltage_goes_to_the_sdk():
    drv, log = _exporter(la_voltage=1.8)
    with serve(drv) as client:
        client.instrument.pod_status()
    assert log[0] == ("connect", 1.8) and _count(log, "set_la_voltage") == 0


def test_pending_receive_ends_with_the_lease():
    """A receive without a timeout that is still waiting when the lease ends stops there: it does
    not connect to the pod again."""
    drv, log = _exporter()
    with serve(drv) as client:
        outcome = []

        def receive():
            try:
                outcome.append(client.can.recv())
            except Exception as exc:  # noqa: BLE001 - the test looks at what came back
                outcome.append(exc)

        thread = threading.Thread(target=receive, daemon=True)
        thread.start()
        assert _wait(lambda: drv.pod.connected)
        drv.reset()  # the lease ends
        thread.join(3)
        assert not thread.is_alive() and isinstance(outcome[0], Exception)
        time.sleep(0.1)
        assert not drv.pod.connected and _count(log, "connect") == 1

        # The next lease connects again and receives as usual.
        assert client.can.recv(timeout=0.05) is None
        assert drv.pod.connected and _count(log, "connect") == 2


def test_periodic_send_ends_with_the_lease():
    drv, log = _exporter()
    with serve(drv) as client:
        client.can.send_periodic(can.Message(arbitration_id=0x100, data=[1], is_extended_id=False), 0.01)
        assert _wait(lambda: _count(log, "write") >= 3)
        drv.reset()  # the lease ends
        sent = _count(log, "write")
        time.sleep(0.15)
        assert _count(log, "write") == sent
        assert not drv.pod.connected and _count(log, "connect") == 1


def test_periodic_send_ends_when_the_client_closes_its_bus():
    drv, log = _exporter()
    with serve(drv) as client:
        client.can.send_periodic(can.Message(arbitration_id=0x100, data=[1], is_extended_id=False), 0.01)
        assert _wait(lambda: _count(log, "write") >= 3)
        client.can.shutdown()
        sent = _count(log, "write")
        time.sleep(0.15)
        assert _count(log, "write") == sent


@pytest.mark.parametrize("configured", [False, True])
def test_termination_returns_to_the_configuration(configured):
    """Termination a client switched lasts for its lease. The relay is switched out when the lease
    ends, also when the port was never opened, and the next lease opens with the configured one."""
    drv, log = _exporter(can_term=configured)
    with serve(drv) as client:
        client.can.set_termination(not configured)  # the port is not open
        assert log[-1] == ("term", not configured)
        drv.reset()  # the lease ends
        assert log[-2:] == [("term", False), ("close",)]

        client.can.send(can.Message(arbitration_id=1, data=[], is_extended_id=False))
        assert [entry for entry in log if entry[0] == "config"] == [("config", configured)]


def test_termination_untouched_sends_nothing_extra():
    drv, log = _exporter()
    with serve(drv) as client:
        client.instrument.pod_status()
        drv.reset()
    assert _count(log, "term") == 0


def test_fd_frame_on_classic_can_is_refused():
    drv, log = _exporter()
    with serve(drv) as client, pytest.raises(Exception, match="classic CAN"):
        client.can.send(can.Message(arbitration_id=1, data=[0] * 12, is_fd=True, is_extended_id=False))
    assert _count(log, "write") == 0


def test_fd_frame_on_fd_bus():
    drv, log = _exporter(can_data_bitrate=2_000_000)
    with serve(drv) as client:
        client.can.send(can.Message(arbitration_id=1, data=[0] * 12, is_fd=True, is_extended_id=False))
    assert ("write", 1, True) in log
