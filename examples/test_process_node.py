"""Hardware test: a NUCLEO-F446RE running the BenchPod process-node example, through Jumpstarter.

Run inside a Jumpstarter shell (local mode needs no Kubernetes)::

    jmp shell --exporter-config examples/exporter.yaml -- \
        env FIRMWARE=build/process-node.elf BENCHPOD_CONNECTION=usb:benchpod-xxxxxx pytest examples/test_process_node.py

``BENCHPOD_CONNECTION`` is only used by the lock test, which opens its own SDK connection next to
the Jumpstarter session to check that the pod reports itself busy.
"""

import os

import pytest

from jumpstarter.common.utils import env

FIRMWARE = os.environ.get("FIRMWARE", "")


@pytest.fixture(scope="module")
def pod():
    with env() as client:
        yield client.benchpod
        client.benchpod.power.off()


def test_flash(pod):
    if not FIRMWARE:
        pytest.skip("set FIRMWARE to the process-node ELF")
    pod.power.on()
    pod.flasher.flash(FIRMWARE)


def test_boot_console(pod):
    pod.power.off()
    with pod.serial.pexpect() as console:
        pod.power.on()
        console.expect("APP_OK", timeout=20)
        console.expect("\n> ", timeout=5)
        console.send("help\r\n")
        console.expect("\n> ", timeout=5)  # the prompt at the start of a line ("<mV> " is in the help)
        assert b"uart3" in console.before


def test_power_reading(pod):
    (reading,) = list(pod.power.read())
    assert 4.5 < reading.voltage < 5.5
    assert 0.005 < reading.current < 0.5, "the NUCLEO draws tens of mA when running"


def test_reset_reboots(pod):
    with pod.serial.pexpect() as console:
        pod.instrument.reset_target()
        console.expect("APP_OK", timeout=20)


def test_la_sees_uart_traffic(pod):
    # The board prints its boot log right after reset: capture the UART line while it does.
    pod.instrument.reset_target()
    cap = pod.instrument.capture_la(samples=200_000, sample_rate_hz=2e6)
    assert len(cap["words"]) > 0
    changing = [la for la in range(1, 15) if len(set(pod.instrument.la_channel(cap, la))) > 1]
    assert changing, "no LA channel toggled during the boot log"
    print("LA channels with activity:", changing)


def test_pod_reports_busy_to_other_clients(pod):
    connection = os.environ.get("BENCHPOD_CONNECTION")
    if not connection:
        pytest.skip("set BENCHPOD_CONNECTION to check the pod lease")
    from embeddedci import benchpod
    from embeddedci.benchpod.errors import DeviceBusyError

    pod.instrument.status()  # make sure the driver holds its connection (and the pod's lease)
    with pytest.raises(DeviceBusyError):
        benchpod.BenchPod(connection, lease_wait=0)
