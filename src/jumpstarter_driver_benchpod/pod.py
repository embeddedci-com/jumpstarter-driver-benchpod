"""One BenchPod SDK connection shared by every child driver of a BenchPod in an exporter.

The connection is opened on first use and closed when the Jumpstarter lease ends, so the pod's
own lease (the one the web app, the cloud and ``benchpod ci`` respect) is held only while a
Jumpstarter client is actually using the pod.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from embeddedci import benchpod

_log = logging.getLogger(__name__)


class LeaseEnded(RuntimeError):
    """An operation of an earlier Jumpstarter lease tried to use the pod after that lease ended."""


class PodHandle:
    """Lazily opened, thread-safe access to one :class:`embeddedci.benchpod.BenchPod`."""

    def __init__(self, connection: str | None, *, wiring_profile: str | None = None,
                 wiring: str | None = None, la_voltage: float | None = None,
                 lease_wait: float = 60.0, lease_purpose: str = "jumpstarter") -> None:
        self.connection = connection
        self.wiring_profile = wiring_profile
        self.wiring = wiring
        self.la_voltage = la_voltage
        self.lease_wait = lease_wait
        self.lease_purpose = lease_purpose
        self._pod: benchpod.BenchPod | None = None
        # What opens the connection: the SDK's BenchPod (tests put a fake pod here).
        self.connect: Callable[..., Any] = benchpod.BenchPod
        # Counts lease ends. A long-running operation (a CAN receive, a periodic send) notes it
        # when it starts and passes it to get(), so it cannot reconnect after its lease ended.
        self.epoch = 0
        # Called (with the connection still open) before it closes, to stop open sessions.
        self.on_close: list[Callable[[], None]] = []
        # The SDK is synchronous and one pod connection is not meant for concurrent commands:
        # every driver call goes through this lock.
        self.lock = threading.RLock()

    def get(self, epoch: int | None = None) -> benchpod.BenchPod:
        """The connected pod. With ``epoch`` (the value of :attr:`epoch` when the caller's
        operation started): raise :class:`LeaseEnded` instead when a lease ended since."""
        with self.lock:
            if epoch is not None and epoch != self.epoch:
                raise LeaseEnded("the lease this operation belongs to has ended")
            if self._pod is None:
                kwargs: dict[str, Any] = {
                    "lease_wait": self.lease_wait,
                    "lease_purpose": self.lease_purpose,
                }
                if self.wiring_profile:
                    kwargs["wiring_profile"] = self.wiring_profile
                if self.wiring:
                    kwargs["wiring"] = self.wiring
                if self.la_voltage is not None:
                    kwargs["la_voltage"] = self.la_voltage
                _log.info("connecting to BenchPod %s", self.connection or "(default connection)")
                # The SDK selects the I/O voltage itself: la_voltage when given, else the wiring
                # profile's, on connect or before the first operation that uses the LA pins.
                self._pod = self.connect(self.connection, **kwargs)
            return self._pod

    @property
    def connected(self) -> bool:
        return self._pod is not None

    def close(self) -> None:
        with self.lock:
            if self._pod is not None:
                for hook in self.on_close:
                    try:
                        hook()
                    except Exception as exc:  # noqa: BLE001 - release the pod whatever a hook did
                        _log.warning("stopping a session before release failed: %s", exc)
            pod, self._pod = self._pod, None
            self.epoch += 1
        if pod is not None:
            _log.info("releasing BenchPod %s", self.connection or "(default connection)")
            try:
                pod.close()
            except Exception as exc:  # noqa: BLE001 - never fail a lease teardown on a pod that went away
                _log.warning("closing the BenchPod connection failed: %s", exc)
