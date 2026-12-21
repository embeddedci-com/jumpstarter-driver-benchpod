"""The BenchPod's CAN port as a python-can bus.

Jumpstarter's CAN client is a python-can bus, so everything built on python-can (ISO-TP, UDS,
cantools, can.Notifier) runs on a remote BenchPod unchanged. This module is the exporter side:
a :class:`can.BusABC` backed by the pod's FDCAN port through the BenchPod SDK.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import can

# How often an idle receive asks the pod for frames. The pod buffers received frames in its RX
# ring, so polling decides latency, not whether a frame is seen.
POLL_INTERVAL = 0.01


class BenchPodCanBus(can.BusABC):
    """A python-can bus on the pod's CAN port, opened on first use.

    ``pod`` is a callable that runs a function with the connected SDK pod under its lock
    (``fn(bp)``); the CAN port is configured when the first frame is sent or received, so an
    exporter does not touch the pod until a client uses it.
    """

    def __init__(self, channel: Any = "benchpod", *, pod: Callable[..., Any],
                 bitrate: int = 500_000, data_bitrate: int | None = None,
                 mode: str = "normal", term: bool = False, **kwargs: Any) -> None:
        self._pod = pod
        self.channel = channel
        self.bitrate = int(bitrate)
        self.data_bitrate = int(data_bitrate) if data_bitrate is not None else None
        self.mode = mode
        self.term = bool(term)
        self._sdk_bus: Any = None
        self.channel_info = (f"BenchPod CAN {self.bitrate} bit/s"
                             + (f", FD data {self.data_bitrate} bit/s" if self.data_bitrate else "")
                             + f", mode {mode}, termination {'on' if self.term else 'off'}")
        self._can_protocol = can.CanProtocol.CAN_FD if self.data_bitrate else can.CanProtocol.CAN_20
        super().__init__(channel, **kwargs)

    # -- the pod side --------------------------------------------------------
    def _bus(self, bp: Any) -> Any:
        if self._sdk_bus is None:
            self._sdk_bus = bp.open_can(bitrate=self.bitrate, mode=self.mode, term=self.term,
                                        data_bitrate=self.data_bitrate)
        return self._sdk_bus

    def release(self) -> None:
        """Disable the pod's CAN port (if open). Called before the pod connection closes."""
        bus, self._sdk_bus = self._sdk_bus, None
        if bus is not None:
            try:
                bus.close()
            except Exception:  # the connection may already be gone
                pass

    def forget(self) -> None:
        """Drop the port without talking to the pod (its connection is already closed)."""
        self._sdk_bus = None

    # -- python-can ----------------------------------------------------------
    def send(self, msg: can.Message, timeout: float | None = None) -> None:
        if msg.is_error_frame:
            raise can.CanOperationError("the BenchPod cannot send error frames")
        fd = msg.is_fd if self.data_bitrate else None
        brs = msg.bitrate_switch if fd else None
        data = bytes(msg.data or b"")
        self._pod(lambda bp: self._bus(bp).write(msg.arbitration_id, data, ext=msg.is_extended_id,
                                                 rtr=msg.is_remote_frame, fd=fd, brs=brs))

    def _read_one(self) -> can.Message | None:
        frames = self._pod(lambda bp: self._bus(bp).read(1))
        if not frames:
            return None
        f = frames[0]
        return can.Message(timestamp=f.ts / 1000.0, arbitration_id=f.id, is_extended_id=f.ext,
                           is_remote_frame=f.rtr, is_fd=f.fd, bitrate_switch=f.brs,
                           dlc=len(f.data) if not f.rtr else None, data=f.data,
                           channel=self.channel, is_rx=True)

    def _recv_internal(self, timeout: float | None):
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            msg = self._read_one()
            if msg is not None:
                return msg, False
            if deadline is not None and time.monotonic() >= deadline:
                return None, False
            time.sleep(POLL_INTERVAL if deadline is None else
                       max(0.0, min(POLL_INTERVAL, deadline - time.monotonic())))

    def flush_tx_buffer(self) -> None:
        pass  # frames are queued on the pod as they are sent

    def shutdown(self) -> None:
        # Jumpstarter calls this when a client closes its bus. The port is disabled and opens
        # again on the next frame, so a later client (or the same lease) can use it again.
        if self._sdk_bus is not None:
            self._pod(lambda bp: self.release())
        super().shutdown()
        self._is_shutdown = False

    def __del__(self) -> None:
        # python-can warns about buses that were never shut down; this one stays usable across
        # leases on purpose and its pod port is closed by release() when the lease ends.
        pass
