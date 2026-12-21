"""The CAN child with a fake pod in loopback: python-can and ISO-TP over the exported bus."""

import time

import can
import isotp
import pytest
from embeddedci.benchpod.can import CanBus, CanReadResult

from jumpstarter_driver_benchpod.driver import BenchPod

from jumpstarter.common.utils import serve


class LoopbackPod:
    """Just enough of the SDK's BenchPod for CanBus: every frame written is received."""

    def __init__(self):
        self.rx = []
        self.log = []
        self.enabled = False

    def open_can(self, **kw):
        return CanBus(self, **kw)

    def can_config(self, **kw):
        self.log.append(("config", kw))
        self.enabled = True
        return {}

    def can_write(self, can_id, data=None, *, ext=False, rtr=False, fd=None, brs=None):
        assert self.enabled, "CAN written before it was configured"
        data = bytes(data or b"")
        self.log.append(("write", can_id, data, ext, rtr))
        self.rx.append({"id": can_id, "data": list(data), "ext": ext, "rtr": rtr, "ts_ms": 1000})
        return {"dlc": len(data)}

    def can_read(self, *, max_frames=8):
        out, self.rx = self.rx[:max_frames], self.rx[max_frames:]
        return CanReadResult.from_reply({"frames": out, "pending": len(self.rx)})

    def can_respond_clear(self):
        return {}

    def can_disable(self):
        self.log.append(("disable",))
        self.enabled = False
        return {}

    def can_status(self):
        return {"mode": "internal", "enabled": self.enabled, "tec": 0, "rec": 0}

    def can_term(self, on):
        self.log.append(("term", on))
        return {"term": on}

    def close(self):
        pass


@pytest.fixture
def served():
    fake = LoopbackPod()
    drv = BenchPod(connection="fake", can_mode="internal", can_bitrate=250_000)

    def get():
        drv.pod._pod = fake  # as a real connection: close() then runs the close hooks
        return fake

    drv.pod.get = get
    with serve(drv) as client:
        yield client, fake, drv


def test_send_recv(served):
    client, fake, _ = served
    bus = client.can
    assert fake.log == []  # nothing touches the pod before the first frame
    bus.send(can.Message(arbitration_id=0x123, data=[1, 2, 3], is_extended_id=False))
    assert fake.log[0] == ("config", {"bitrate": 250_000, "mode": "internal", "term": False,
                                      "data_bitrate": None})
    rx = bus.recv(timeout=1)
    assert rx.arbitration_id == 0x123 and bytes(rx.data) == b"\x01\x02\x03" and not rx.is_extended_id
    assert rx.timestamp == 1.0
    bus.send(can.Message(arbitration_id=0x1ABCDE, data=b"\xaa", is_extended_id=True))
    rx = bus.recv(timeout=1)
    assert rx.is_extended_id and rx.arbitration_id == 0x1ABCDE
    t = time.monotonic()
    assert bus.recv(timeout=0.2) is None
    assert time.monotonic() - t >= 0.15


def test_filters_on_client(served):
    client, _, _ = served
    bus = client.can
    bus.set_filters([{"can_id": 0x200, "can_mask": 0x7FF}])
    bus.send(can.Message(arbitration_id=0x100, data=[1], is_extended_id=False))
    bus.send(can.Message(arbitration_id=0x200, data=[2], is_extended_id=False))
    rx = bus.recv(timeout=1)
    assert rx.arbitration_id == 0x200


def test_status_term_and_release(served):
    client, fake, drv = served
    client.can.set_termination(True)
    assert ("term", True) in fake.log
    assert client.can.can_status()["mode"] == "internal"
    client.can.send(can.Message(arbitration_id=1, data=[], is_extended_id=False))
    assert fake.enabled
    drv.pod.close()  # the lease ends: the CAN port is disabled before the connection closes
    assert not fake.enabled and ("disable",) in fake.log


def test_shutdown_reopens(served):
    client, fake, _ = served
    client.can.send(can.Message(arbitration_id=1, data=[1], is_extended_id=False))
    client.can.shutdown()
    assert not fake.enabled
    fake.rx.clear()
    client.can.send(can.Message(arbitration_id=2, data=[2], is_extended_id=False))
    assert fake.enabled and client.can.recv(timeout=1).arbitration_id == 2


def test_isotp_multiframe(served):
    """python-can-isotp in the client, over the exported bus: the first frame of a multi-frame
    transfer reaches the pod with the ISO-TP header and total length."""
    client, fake, _ = served
    payload = bytes(range(20))
    tx = isotp.CanStack(client.can, address=isotp.Address(isotp.AddressingMode.Normal_11bits,
                                                          txid=0x7E0, rxid=0x7E8))
    tx.send(payload)
    tx.process()
    writes = [entry for entry in fake.log if entry[0] == "write"]
    _, can_id, data, ext, _ = writes[0]
    assert can_id == 0x7E0 and not ext
    assert data[0] >> 4 == 1 and data[1] == len(payload) and data[2:8] == payload[:6]
