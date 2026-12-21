"""Power, console and instrument with a fake pod: no hardware and no simulator needed."""

import threading
import time
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from jumpstarter_driver_benchpod.driver import BenchPod

from jumpstarter.common.utils import serve


class FakeUart:
    """A console that boots, then answers every line with an echo and a prompt."""

    def __init__(self, pod):
        self.pod = pod
        self.closed = False
        self._out = "boot ok\r\n> "
        self._lock = threading.Lock()

    def read(self, timeout=None):
        deadline = time.monotonic() + (timeout or 0)
        while True:
            with self._lock:
                if self._out:
                    out, self._out = self._out, ""
                    return out
            if self.closed or time.monotonic() >= deadline:
                return ""
            time.sleep(0.01)

    def write(self, data):
        line = bytes(data).decode("latin-1").strip()
        with self._lock:
            self._out += f"you said {line}\r\n> "

    def close(self):
        if not self.closed:
            self.closed = True
            self.pod.uart_closes += 1


@dataclass
class AdcReading:  # the SDK returns dataclasses; the driver sends them without ``raw``
    voltage: float
    source: str
    range: str
    raw: dict


def _eventually(check, timeout=3.0):
    """The UART session closes on the exporter's side just after the client's stream ends."""
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


class FakePod:
    def __init__(self):
        self.calls = []
        self.powered = False
        self.uart = None
        self.uart_closes = 0
        self.wiring = SimpleNamespace(supply="5v", la_mv=3300)
        self.levels = {}

    def _log(self, *call):
        self.calls.append(call)

    # power
    def power_on(self, supply=None):
        self._log("power_on", supply)
        self.powered = True

    def power_off(self, supply=None):
        self._log("power_off", supply)
        self.powered = False

    def power_status(self):
        volts = 5.02 if self.powered else 0.0
        return SimpleNamespace(supplies={"5v": SimpleNamespace(ok=True, bus_voltage=volts,
                                                                current=0.042 if self.powered else 0.0)})

    # console
    def open_uart(self, baud=None, encoding=None):
        if self.uart is not None and not self.uart.closed:
            raise RuntimeError("BP0049: a UART session is already open")
        self._log("open_uart", baud, encoding)
        self.uart = FakeUart(self)
        return self.uart

    # instrument
    def status(self):
        return {"version": "4.2.0", "la_voltage": 3.3}

    def adc_read(self, source="ext", range=None):
        return AdcReading(voltage=1.25, source=source, range=range or "auto", raw={"x": 1})

    def capture_adc(self, samples, sample_rate_hz=None, source=None):
        assert isinstance(samples, int), "sample count arrived as a float"
        return SimpleNamespace(sample_rate_hz=sample_rate_hz or 1e6, source=source or "ext",
                               range="auto", volts=[0.5] * samples, currents=[])

    def capture_la(self, samples, sample_rate_hz=None):
        assert isinstance(samples, int), "sample count arrived as a float"
        words = [(i & 1) << 2 | 0x8000 for i in range(samples)]  # LA3 toggles, LA16 high
        return SimpleNamespace(sample_rate_hz=sample_rate_hz or 1e6, channels=16, truncated=False, words=words)

    def generate(self, waveform, **kw):
        self._log("generate", waveform, kw)

    def dac_stop(self):
        self._log("dac_stop")

    def gpio(self, la, mode, level=None):
        assert not isinstance(la, float), "LA channel arrived as a float"
        self._log("gpio", la, mode, level)
        if mode == "output":
            self.levels[la] = level
        return SimpleNamespace(read=lambda: self.levels.get(la, 1))

    def release_gpio(self, la):
        self._log("release_gpio", la)

    def reset_target(self, pulse=0.1):
        self._log("reset_target", pulse)
        return {"pulse": pulse}

    def get_la_voltage(self):
        return SimpleNamespace(voltage=3.3)

    def close(self):
        self._log("close")


@pytest.fixture
def served():
    fake = FakePod()
    drv = BenchPod(connection="fake", can=False)

    def get():
        drv.pod._pod = fake
        return fake

    drv.pod.get = get
    with serve(drv) as client:
        yield client, fake, drv


def test_children(served):
    client, _, _ = served
    assert set(client.children) == {"power", "serial", "flasher", "instrument"}


def test_power(served):
    client, fake, _ = served
    client.power.on()
    (reading,) = list(client.power.read())
    assert reading.voltage == pytest.approx(5.02) and reading.current == pytest.approx(0.042)
    client.power.off()
    assert ("power_on", None) in fake.calls and ("power_off", None) in fake.calls


def test_power_read_without_monitor(served):
    client, fake, _ = served
    fake.power_status = lambda: SimpleNamespace(supplies={})
    with pytest.raises(Exception, match="no current monitor"):
        list(client.power.read())


def test_console(served):
    client, fake, _ = served
    with client.serial.pexpect() as console:
        console.expect("boot ok", timeout=5)
        console.expect("> ", timeout=5)
        console.send("hello\r\n")
        console.expect("you said hello", timeout=5)
    assert _eventually(lambda: fake.uart.closed)  # the session ends with the stream


def test_console_twice(served):
    """Each connection opens and closes its own UART session; the second does not hit BP0049."""
    client, fake, _ = served
    for i in range(2):
        with client.serial.pexpect() as console:
            console.expect("boot ok", timeout=5)
        assert _eventually(lambda n=i + 1: fake.uart_closes == n)


def test_lease_end_closes_console(served):
    _, fake, drv = served
    serial = drv.children["serial"]
    drv.pod.get()  # connected, as after the first call of a lease
    serial._session = fake.open_uart()
    drv.pod.close()  # what the lease end does
    assert fake.uart.closed and serial._session is None


def test_instrument(served):
    client, fake, _ = served
    inst = client.instrument
    assert inst.status()["version"] == "4.2.0"
    reading = inst.adc_read()
    assert reading["voltage"] == 1.25 and "raw" not in reading
    adc = inst.capture_adc(samples=8)
    assert len(adc["volts"]) == 8
    cap = inst.capture_la(samples=100, sample_rate_hz=2e6)
    assert len(cap["words"]) == 100 and all(isinstance(w, int) for w in cap["words"])
    assert inst.la_channel(cap, 3) == [0, 1] * 50
    assert set(inst.la_channel(cap, 16)) == {1}
    inst.generate("square", freq_hz=500.0, amplitude=0.5)
    inst.dac_stop()
    inst.gpio_write(7, 0)
    assert inst.gpio_read(7) == 0
    inst.gpio_release(7)
    assert inst.reset_target(0.2)["pulse"] == 0.2
    kinds = [c[0] for c in fake.calls]
    for kind in ("generate", "dac_stop", "gpio", "release_gpio", "reset_target"):
        assert kind in kinds


def test_no_pod_contact_before_use(served):
    _, fake, _ = served
    assert fake.calls == []
