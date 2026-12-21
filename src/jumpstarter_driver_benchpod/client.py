"""Clients for the BenchPod-specific drivers: ``instrument``, and the pod's extras on ``can``."""

from __future__ import annotations

import base64
import json
import sys
from array import array
from typing import Any

import click
from jumpstarter_driver_can.client import CanClient
from pydantic.dataclasses import dataclass as _pyd_dataclass

from jumpstarter.client import DriverClient
from jumpstarter.client.decorators import driver_click_group


class BenchPodInstrumentClient(DriverClient):
    """ADC, logic analyzer, DAC, GPIO and target reset of a BenchPod.

    Units are volts, seconds and hertz. Channels are LA numbers (1-14) or names from the pod's
    wiring profile (``"READY"``, ``"uart_rx"``).
    """

    def pod_status(self) -> dict[str, Any]:
        """The pod's status: firmware, capabilities, I/O voltage, open sessions.

        Not ``status``: that is Jumpstarter's own property, the exporter's status.
        """
        return self.call("pod_status")

    def power_status(self) -> dict[str, Any]:
        """Bus voltage and current of the monitored supplies."""
        return self.call("power_status")

    def adc_read(self, source: str = "ext", range: str | None = None) -> dict[str, Any]:
        """One calibrated ADC reading (``voltage``, plus ``current`` for ``current_in``)."""
        return self.call("adc_read", source, range)

    def capture_adc(self, samples: int = 4096, sample_rate_hz: float | None = None,
                    source: str | None = None) -> dict[str, Any]:
        """A block of calibrated ADC samples: ``volts`` (and ``currents``) at ``sample_rate_hz``."""
        return self.call("capture_adc", samples, sample_rate_hz, source)

    def capture_la(self, samples: int = 4096, sample_rate_hz: float | None = None) -> dict[str, Any]:
        """Raw 14-channel logic-analyzer ``words``; bit ``n-1`` of each word is LA``n``."""
        cap = self.call("capture_la", samples, sample_rate_hz)
        packed = array("H", base64.b64decode(cap.pop("words_u16le")))
        if sys.byteorder != "little":
            packed.byteswap()
        cap["words"] = packed.tolist()
        cap["channels"] = int(cap["channels"])
        return cap

    def la_channel(self, capture: dict[str, Any], la: int) -> list[int]:
        """One channel (1-14) of a :meth:`capture_la` result as 0/1 samples."""
        return [(w >> (la - 1)) & 1 for w in capture["words"]]

    def generate(self, waveform: str = "sine", *, freq_hz: float, amplitude: float,
                 offset: float | None = None, dac_path: str | None = None) -> None:
        """Play a sine/square/sawtooth on a DAC output path until :meth:`dac_stop` or the lease ends."""
        self.call("generate", waveform, freq_hz, amplitude, offset, dac_path)

    def dac_stop(self) -> None:
        self.call("dac_stop")

    def gpio_write(self, la: int | str, level: int) -> None:
        """Drive an LA channel as a push-pull output until :meth:`gpio_release` or the lease ends."""
        self.call("gpio_write", la, level)

    def gpio_read(self, la: int | str) -> int:
        """Read an LA channel as an input."""
        return int(self.call("gpio_read", la))

    def gpio_release(self, la: int | str) -> None:
        """Put a channel back to high-Z."""
        self.call("gpio_release", la)

    def reset_target(self, pulse: float = 0.1) -> dict[str, Any]:
        """Pulse the DUT's reset line."""
        return self.call("reset_target", pulse)

    def cli(self):
        @driver_click_group(self)
        def base():
            """BenchPod instruments"""

        @base.command()
        def status():
            """Show the pod's status"""
            click.echo(json.dumps(self.pod_status(), indent=2))

        @base.command("adc-read")
        @click.option("--source", default="ext", show_default=True)
        def adc_read(source):
            """Read the ADC once"""
            r = self.adc_read(source)
            click.echo(f"{r['voltage']:.4f} V")

        @base.command("gpio-write")
        @click.argument("la")
        @click.argument("level", type=int)
        def gpio_write(la, level):
            """Drive an LA channel high (1) or low (0)"""
            self.gpio_write(int(la) if la.isdigit() else la, level)

        @base.command("gpio-read")
        @click.argument("la")
        def gpio_read(la):
            """Read an LA channel"""
            click.echo(self.gpio_read(int(la) if la.isdigit() else la))

        @base.command()
        @click.option("--pulse", default=0.1, show_default=True)
        def reset(pulse):
            """Pulse the DUT's reset line"""
            self.reset_target(pulse)

        return base


@_pyd_dataclass(kw_only=True)
class BenchPodCanClient(CanClient):
    """Jumpstarter's CAN client (a python-can bus) plus the pod's termination and status."""

    def can_status(self) -> dict[str, Any]:
        """Mode, bitrate, error counters and bus-off state of the pod's CAN controller."""
        return self.call("status")

    def set_termination(self, on: bool) -> None:
        """Switch the pod's 120 Ohm termination in or out."""
        self.call("term_set", bool(on))
