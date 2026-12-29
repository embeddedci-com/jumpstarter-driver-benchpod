"""End-to-end tests against the BenchPod simulator (benchpod-sim's benchsim).

    go run ./cmd/benchsim -addr 127.0.0.1:18381 -wiring /tmp/sim-wiring.json
    BENCHPOD_SIM=127.0.0.1:18381 BENCHPOD_SIM_WIRING=/tmp/sim-wiring.json BENCHPOD_TLS=off pytest
"""

import contextlib
import os

import pytest

from jumpstarter_driver_benchpod.driver import BenchPod

from jumpstarter.common.utils import serve

SIM = os.environ.get("BENCHPOD_SIM")
WIRING = os.environ.get("BENCHPOD_SIM_WIRING")

pytestmark = pytest.mark.skipif(not SIM or not WIRING, reason="set BENCHPOD_SIM and BENCHPOD_SIM_WIRING")


@pytest.fixture
def pod():
    # la_voltage: the simulator stores no wiring profiles, and on such a pod the SDK does not select
    # the profile file's I/O voltage before the first console; a real pod (firmware 4.0+) has the store.
    with serve(BenchPod(connection=SIM, wiring=WIRING, la_voltage=3.3, lease_wait=5)) as client:
        yield client
        with contextlib.suppress(Exception):
            client.power.off()


def test_children(pod):
    assert set(pod.children) == {"power", "serial", "flasher", "can", "instrument"}


def test_power_and_console(pod):
    pod.power.off()
    with pod.serial.pexpect() as console:
        pod.power.on()
        console.expect("APP_OK", timeout=15)
        console.expect("> ", timeout=5)
        console.send("help\r\n")
        console.expect("> ", timeout=5)
        assert console.before


def test_power_read(pod):
    pod.power.on()
    readings = list(pod.power.read())
    assert len(readings) == 1
    assert readings[0].voltage > 4.0


def test_instrument(pod):
    status = pod.instrument.pod_status()
    assert status
    reading = pod.instrument.adc_read()
    assert "voltage" in reading
    cap = pod.instrument.capture_la(samples=2000, sample_rate_hz=1e6)
    assert len(cap["words"]) > 0
    assert set(pod.instrument.la_channel(cap, 3)) <= {0, 1}
    adc = pod.instrument.capture_adc(samples=512)
    assert len(adc["volts"]) == 512


def test_gpio(pod):
    pod.instrument.gpio_write(8, 1)
    pod.instrument.gpio_release(8)



def test_lease_end_frees_the_pod():
    """The pod keeps GPIO pins and a waveform across disconnects; the driver's lease end does not."""
    from embeddedci import benchpod

    def in_use():
        with benchpod.BenchPod(SIM, wiring=WIRING, lease_wait=5) as bp:
            return {p.la: p.function for p in bp.la_pins() if p.function != "none"}

    before = in_use()
    drv = BenchPod(connection=SIM, wiring=WIRING, lease_wait=5)
    with serve(drv) as client:
        client.instrument.gpio_write(8, 1)
        client.instrument.generate("sine", freq_hz=1000.0, amplitude=0.5, offset=1.0, dac_path="3v3")
        assert drv.pod.get().la_pins()[7].function == "gpio"
        drv.reset()  # what the exporter does between leases
        assert in_use() == before
