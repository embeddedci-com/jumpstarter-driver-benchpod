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


def _apply_profile_voltage(pod: benchpod.BenchPod) -> None:
    """Select the wiring profile's I/O voltage when the pod has none, as the BenchPod MCP server
    does on connect. The SDK applies it only at power_on, and the pod refuses UART, flashing and
    captures until one is set: a console opened before power-on would fail."""
    mv = getattr(pod.wiring, "la_mv", None)
    if not mv:
        return
    try:
        if pod.get_la_voltage().voltage is None:
            _log.info("selecting the wiring profile's I/O voltage, %.1f V", mv / 1000)
            pod.set_la_voltage(mv / 1000)
    except Exception as exc:  # noqa: BLE001 - the call that needs it reports the pod's own error
        _log.warning("could not select the profile's I/O voltage: %s", exc)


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
        # Called (with the connection still open) before it closes, to stop open sessions.
        self.on_close: list[Callable[[], None]] = []
        # The SDK is synchronous and one pod connection is not meant for concurrent commands:
        # every driver call goes through this lock.
        self.lock = threading.RLock()

    def get(self) -> benchpod.BenchPod:
        with self.lock:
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
                pod = benchpod.BenchPod(self.connection, **kwargs)
                if self.la_voltage is None:
                    _apply_profile_voltage(pod)
                self._pod = pod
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
        if pod is not None:
            _log.info("releasing BenchPod %s", self.connection or "(default connection)")
            try:
                pod.close()
            except Exception as exc:  # noqa: BLE001 - never fail a lease teardown on a pod that went away
                _log.warning("closing the BenchPod connection failed: %s", exc)
