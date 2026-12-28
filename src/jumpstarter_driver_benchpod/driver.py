"""Jumpstarter drivers for the EmbeddedCI BenchPod.

One exporter entry gives a composite driver with these children::

    benchpod
    ├── power       PowerInterface   (j benchpod power on/off/cycle/read)
    ├── serial      PySerial client  (j benchpod serial pipe, pexpect)
    ├── flasher     FlasherInterface (j benchpod flasher flash firmware.elf)
    ├── can         Jumpstarter CAN client, a python-can bus (ISO-TP, UDS, cantools work on it)
    └── instrument  BenchPod-specific: ADC, logic analyzer, DAC, GPIO, reset

Every child uses one SDK connection, opened on first use and closed when the lease ends.
"""

from __future__ import annotations

import base64
import dataclasses
import os
import sys
import tempfile
from array import array
from collections.abc import Generator
from contextlib import asynccontextmanager
from dataclasses import field
from typing import Any, Literal, cast

from anyio import CancelScope, EndOfStream, to_thread
from anyio.abc import ObjectStream
from jumpstarter_driver_can.driver import Can
from jumpstarter_driver_opendal.driver import FlasherInterface
from jumpstarter_driver_power.common import PowerReading
from jumpstarter_driver_power.driver import PowerInterface
from pydantic import ConfigDict
from pydantic.dataclasses import dataclass

from .canbus import BenchPodCanBus
from .pod import PodHandle
from jumpstarter.driver import Driver, export, exportstream

_ARBITRARY = ConfigDict(arbitrary_types_allowed=True)
CanMode = Literal["normal", "listen", "internal", "external"]


def _la(value: float | str) -> int | str:
    """An LA channel from the client: Jumpstarter sends numbers as floats (3 arrives as 3.0)."""
    return int(value) if isinstance(value, float) else value


def _plain(value: Any) -> Any:
    """An SDK result as JSON-friendly data (dataclasses to dicts, without the raw pod reply)."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)
                if f.name != "raw"}
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


@dataclass(kw_only=True, config=_ARBITRARY)
class BenchPod(Driver):
    """A BenchPod and the board wired to it.

    ``connection`` is anything the BenchPod SDK accepts: ``host[:port]``, ``usb``,
    ``usb:<pod name>``, a pod name found over mDNS, or ``embeddedci:<device>`` (cloud).
    Channels, supply, baud rate and SWD target default to the pod's stored wiring profile
    (``wiring_profile`` picks one by name; ``wiring`` is a profile file instead).
    """

    connection: str | None = None
    wiring_profile: str | None = None
    wiring: str | None = None
    la_voltage: float | None = None
    supply: str | None = None
    flash_target: str = ""
    flash_load_address: str = ""
    baudrate: int | None = None
    lease_wait: float = 60.0
    can: bool = True
    can_bitrate: int = 500_000
    can_data_bitrate: int | None = None
    can_mode: CanMode = "normal"
    can_term: bool = False

    pod: Any = field(init=False, repr=False, default=None)

    @classmethod
    def client(cls) -> str:
        return "jumpstarter_driver_composite.client.CompositeClient"

    def __post_init__(self):
        if hasattr(super(), "__post_init__"):
            super().__post_init__()
        self.pod = PodHandle(self.connection, wiring_profile=self.wiring_profile, wiring=self.wiring,
                             la_voltage=self.la_voltage, lease_wait=self.lease_wait)
        self.children.setdefault("power", BenchPodPower(pod=self.pod, supply=self.supply))
        self.children.setdefault("serial", BenchPodSerial(pod=self.pod, baudrate=self.baudrate))
        self.children.setdefault("flasher", BenchPodFlasher(
            pod=self.pod, target=self.flash_target, load_address=self.flash_load_address))
        if self.can:
            self.children.setdefault("can", BenchPodCan(
                pod=self.pod, bitrate=self.can_bitrate, data_bitrate=self.can_data_bitrate,
                mode=self.can_mode, term=self.can_term))
        self.children.setdefault("instrument", BenchPodInstrument(pod=self.pod))
        serial = self.children["serial"]
        if isinstance(serial, BenchPodSerial):
            self.pod.on_close.append(serial._close_session)
        instrument = self.children["instrument"]
        if isinstance(instrument, BenchPodInstrument):
            self.pod.on_close.append(instrument._stop_outputs)

    def reset(self):
        super().reset()
        # A new lease starts from a fresh connection (and takes the pod's lease again).
        self.pod.close()

    def close(self):
        try:
            super().close()
        finally:
            self.pod.close()


@dataclass(kw_only=True, config=_ARBITRARY)
class _PodChild(Driver):
    pod: Any = field(repr=False)

    def _call(self, fn, *, epoch: int | None = None):
        """Run ``fn(bp)`` with the connected pod under its lock. ``epoch``: see PodHandle.get."""
        with self.pod.lock:
            return fn(self.pod.get(epoch))


@dataclass(kw_only=True, config=_ARBITRARY)
class BenchPodPower(PowerInterface, _PodChild):
    """Target power through the pod's supplies, with its INA monitor as ``read()``."""

    supply: str | None = None

    @export
    def on(self) -> None:
        # power_on applies the wiring profile first: I/O voltage, pull resistors, then the supply.
        self._call(lambda bp: bp.power_on(self.supply))

    @export
    def off(self) -> None:
        self._call(lambda bp: bp.power_off(self.supply))

    @export
    def read(self) -> Generator[PowerReading, None, None]:
        def reading(bp):
            status = bp.power_status()
            supply = self.supply or getattr(bp.wiring, "supply", None) or "5v"
            monitor = status.supplies.get(str(supply))
            if monitor is None or not monitor.ok:
                raise ValueError(f"the {supply!r} supply has no current monitor reading")
            return PowerReading(voltage=monitor.bus_voltage, current=monitor.current)

        yield self._call(reading)


class _UartStream(ObjectStream[bytes]):
    """A BenchPod UART session as the byte stream Jumpstarter's serial clients expect."""

    def __init__(self, session) -> None:
        self._session = session

    async def receive(self) -> bytes:
        while True:
            if self._session.closed:
                # Whatever arrived before the link closed has been read already.
                raise EndOfStream
            text = await to_thread.run_sync(lambda: self._session.read(timeout=0.2))
            if text:
                return text.encode("latin-1")

    async def send(self, item: bytes) -> None:
        await to_thread.run_sync(self._session.write, bytes(item))

    async def send_eof(self) -> None:
        pass

    async def aclose(self) -> None:
        # Shielded: a cancelled client must still free the pod's UART.
        with CancelScope(shield=True):
            await to_thread.run_sync(self._session.close)


@dataclass(kw_only=True, config=_ARBITRARY)
class BenchPodSerial(_PodChild):
    """The DUT's UART console through the pod's LA channels (``uart_rx``/``uart_tx`` of the profile)."""

    baudrate: int | None = None
    _session: Any = field(default=None, init=False, repr=False)

    @classmethod
    def client(cls) -> str:
        return "jumpstarter_driver_pyserial.client.PySerialClient"

    def _close_session(self) -> None:
        """Close the open UART session, if any, so its LA channels are free for the next one."""
        session, self._session = self._session, None
        if session is not None:
            try:
                session.close()
            except Exception as exc:  # noqa: BLE001 - a pod that went away must not fail the close
                self.logger.warning("closing the UART session failed: %s", exc)
            else:
                self.logger.info("UART session closed")

    @exportstream
    @asynccontextmanager
    async def connect(self):
        def open_session():
            # A client that went away abruptly may have left its session open: it still owns the
            # UART's LA channels, so close it before opening the new one.
            self._close_session()
            # latin-1 maps every byte to one character and back, so the stream stays binary-clean.
            self._session = self._call(lambda bp: bp.open_uart(baud=self.baudrate, encoding="latin-1"))
            return self._session

        session = await to_thread.run_sync(open_session)
        self.logger.info("UART session open")
        try:
            async with _UartStream(session) as stream:
                yield stream
        finally:
            # Whether or not the stream was closed cleanly, the session ends with it. Shielded,
            # since a client that goes away cancels this and the pod's UART must still be freed.
            if self._session is session:
                with CancelScope(shield=True):
                    await to_thread.run_sync(self._close_session)

    @export
    def close(self) -> None:
        """Force-close the active UART session (PySerialClient's close)."""
        self._close_session()

    @export
    def set_dtr(self, value: bool) -> None:
        raise NotImplementedError("the BenchPod UART has no DTR line")

    @export
    def set_rts(self, value: bool) -> None:
        raise NotImplementedError("the BenchPod UART has no RTS line")


def _image_suffix(head: bytes) -> str:
    if head.startswith(b"\x7fELF"):
        return ".elf"
    if head.startswith(b":"):
        return ".hex"
    return ".bin"


@dataclass(kw_only=True, config=_ARBITRARY)
class BenchPodFlasher(FlasherInterface, _PodChild):
    """Flash the DUT over SWD/JTAG through the pod's probe (pins from the wiring profile).

    ``target`` is the OpenOCD target config (``target/stm32f4x.cfg``); empty means the wiring
    profile's. A ``target`` passed to ``flash()`` overrides it for that call. ``load_address`` is
    where a raw ``.bin`` image goes (``0x08000000``); ``.elf`` and ``.hex`` carry their own.
    """

    target: str = ""
    load_address: str = ""

    @export
    async def flash(self, source, target: str | None = None):
        fd, path = tempfile.mkstemp(prefix="benchpod-image-")
        try:
            head = b""
            with os.fdopen(fd, "wb") as out:
                async with self.resource(source) as res:
                    async for chunk in res:
                        if len(head) < 4:
                            head += chunk[:4]
                        out.write(chunk)
            image = path + _image_suffix(head)
            os.rename(path, image)
            path = image
            cfg = target or self.target

            def run(bp):
                kwargs: dict[str, Any] = {"file": path, "check": False}
                if cfg:
                    kwargs["target"] = cfg
                if self.load_address:
                    kwargs["load_address"] = self.load_address
                return bp.flash(**kwargs)

            result = await to_thread.run_sync(lambda: self._call(run))
            if not result.ok:
                tail = (result.stderr or result.stdout or "").strip().splitlines()[-5:]
                raise RuntimeError("flash failed: " + (" | ".join(tail) or f"exit {result.returncode}"))
            self.logger.info("flashed %s", os.path.basename(path))
        finally:
            if os.path.exists(path):
                os.unlink(path)

    @export
    async def dump(self, target, partition: str | None = None):
        raise NotImplementedError("reading the DUT's flash back is not supported yet")


@dataclass(kw_only=True, config=_ARBITRARY)
class BenchPodCan(Can, _PodChild):
    """The pod's CAN port (FDCAN, switchable 120 Ohm termination) as a Jumpstarter CAN bus.

    The client is Jumpstarter's ``CanClient``, a python-can bus, so ISO-TP, UDS and cantools
    code runs against it unchanged. ``mode`` is ``normal``, ``listen`` or one of the pod's
    loopbacks (``internal``, ``external``) for a self-test without a bus.
    """

    channel: str | int | None = "benchpod"
    interface: str | None = None
    bitrate: int = 500_000
    data_bitrate: int | None = None
    mode: CanMode = "normal"
    term: bool = False
    _term_set: bool = field(default=False, init=False, repr=False)

    @classmethod
    def client(cls) -> str:
        return "jumpstarter_driver_benchpod.client.BenchPodCanClient"

    def __post_init__(self):
        # Skip Can.__post_init__: it would open a python-can interface by name.
        Driver.__post_init__(self)
        self.bus = BenchPodCanBus(self.channel, pod=self._call, epoch=lambda: self.pod.epoch,
                                  bitrate=self.bitrate, data_bitrate=self.data_bitrate, mode=self.mode,
                                  term=self.term)
        self.pod.on_close.append(self._lease_end)

    def _lease_end(self) -> None:
        """Stop periodic sends, switch the CAN port off and put the termination back: the next
        lease starts from the configured ``term``, with the relay out until it opens the port."""
        bus = cast(BenchPodCanBus, self.bus)
        switched, self._term_set = self._term_set, False
        bus.term = self.term
        try:
            bus.release()
        finally:
            if switched:
                # The pod drops the termination with the port, but not when the port was never opened.
                self._call(lambda bp: bp.can_term(False))

    @export
    def term_set(self, on: bool) -> None:
        """Switch the pod's 120 Ohm termination in or out (also while the port is closed), until
        the lease ends."""
        self._call(lambda bp: bp.can_term(bool(on)))
        cast(BenchPodCanBus, self.bus).term = bool(on)
        self._term_set = True

    @export
    def status(self) -> dict:
        """The CAN controller state: mode, bitrate, error counters, bus-off."""
        return _plain(self._call(lambda bp: bp.can_status()))


@dataclass(kw_only=True, config=_ARBITRARY)
class BenchPodInstrument(_PodChild):
    """What only a BenchPod has: analog in and out, the logic analyzer, GPIO and target reset.

    The pod keeps a waveform playing and GPIO pins claimed after a client disconnects, so what
    this driver started is stopped when the lease ends.
    """

    _dac_started: bool = field(default=False, init=False, repr=False)
    _gpio_claimed: set[int | str] = field(default_factory=set, init=False, repr=False)

    @classmethod
    def client(cls) -> str:
        return "jumpstarter_driver_benchpod.client.BenchPodInstrumentClient"

    def _stop_outputs(self) -> None:
        """Stop the waveform and release the GPIO pins this lease left on."""
        dac, self._dac_started = self._dac_started, False
        pins, self._gpio_claimed = self._gpio_claimed, set()
        try:
            if dac:
                self._call(lambda bp: bp.dac_stop())
        finally:
            if pins:
                self._call(lambda bp: bp.release_gpio(*pins))

    @export
    def pod_status(self) -> dict:
        return _plain(self._call(lambda bp: bp.status()))

    @export
    def power_status(self) -> dict:
        return _plain(self._call(lambda bp: bp.power_status()))

    @export
    def adc_read(self, source: str = "ext", range: str | None = None) -> dict:
        return _plain(self._call(lambda bp: bp.adc_read(source, range=range)))

    @export
    def capture_adc(self, samples: int = 4096, sample_rate_hz: float | None = None,
                    source: str | None = None) -> dict:
        cap = self._call(lambda bp: bp.capture_adc(int(samples), sample_rate_hz=sample_rate_hz, source=source))
        return {"sample_rate_hz": cap.sample_rate_hz, "source": cap.source, "range": cap.range,
                "volts": list(cap.volts), "currents": list(cap.currents)}

    @export
    def capture_la(self, samples: int = 4096, sample_rate_hz: float | None = None) -> dict:
        cap = self._call(lambda bp: bp.capture_la(int(samples), sample_rate_hz=sample_rate_hz))
        # Words go as packed little-endian uint16 (base64): a JSON list of a million numbers
        # would be slow, and Jumpstarter's value encoding turns ints into floats.
        packed = array("H", cap.words)
        if sys.byteorder != "little":
            packed.byteswap()
        return {"sample_rate_hz": cap.sample_rate_hz, "channels": cap.channels,
                "truncated": cap.truncated, "words_u16le": base64.b64encode(packed.tobytes()).decode()}

    @export
    def generate(self, waveform: str = "sine", freq_hz: float = 1000.0, amplitude: float = 1.0,
                 offset: float | None = None, dac_path: str | None = None) -> None:
        self._dac_started = True
        self._call(lambda bp: bp.generate(waveform, freq_hz=freq_hz, amplitude=amplitude,
                                          offset=offset, dac_path=dac_path))

    @export
    def dac_stop(self) -> None:
        self._call(lambda bp: bp.dac_stop())
        self._dac_started = False

    @export
    def gpio_write(self, la: int | str, level: int) -> None:
        self._call(lambda bp: bp.gpio(_la(la), "output", level=int(level)))
        self._gpio_claimed.add(_la(la))

    @export
    def gpio_read(self, la: int | str) -> int:
        def read(bp):
            pin = bp.gpio(_la(la), "input")
            self._gpio_claimed.add(_la(la))
            return pin.read()

        return int(self._call(read))

    @export
    def gpio_release(self, la: int | str) -> None:
        self._call(lambda bp: bp.release_gpio(_la(la)))
        self._gpio_claimed.discard(_la(la))

    @export
    def reset_target(self, pulse: float = 0.1) -> dict:
        return _plain(self._call(lambda bp: bp.reset_target(pulse=pulse)))
