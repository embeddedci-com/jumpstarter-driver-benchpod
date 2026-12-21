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
    with serve(BenchPod(connection=SIM, wiring=WIRING, lease_wait=5)) as client:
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
    status = pod.instrument.status()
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

