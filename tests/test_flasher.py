"""The flasher with a fake pod: the image reaches the SDK as a file with the right suffix."""

import os
from types import SimpleNamespace

import pytest
from jumpstarter.common.utils import serve

from jumpstarter_driver_benchpod.driver import BenchPod, _image_suffix


class FakePod:
    def __init__(self, ok=True):
        self.ok = ok
        self.calls = []

    def flash(self, **kwargs):
        path = kwargs["file"]
        with open(path, "rb") as f:
            self.calls.append({**kwargs, "data": f.read(), "suffix": os.path.splitext(path)[1]})
        return SimpleNamespace(ok=self.ok, returncode=0 if self.ok else 1, stdout="",
                               stderr="" if self.ok else "Error: target not examined")

    def close(self):
        pass


def _served(fake, **config):
    drv = BenchPod(connection="fake", **config)
    drv.pod.get = lambda: fake
    return serve(drv)


@pytest.mark.parametrize("head,suffix", [(b"\x7fELF\x01", ".elf"), (b":10000000", ".hex"), (b"\x00\x20", ".bin")])
def test_image_suffix(head, suffix):
    assert _image_suffix(head) == suffix


def test_flash_sends_file(tmp_path):
    image = tmp_path / "fw.elf"
    image.write_bytes(b"\x7fELF" + bytes(range(256)) * 64)
    fake = FakePod()
    with _served(fake, flash_target="target/stm32f4x.cfg") as client:
        client.flasher.flash(str(image))
    (call,) = fake.calls
    assert call["data"] == image.read_bytes()
    assert call["suffix"] == ".elf"
    assert call["target"] == "target/stm32f4x.cfg"
    assert not os.path.exists(call["file"])  # the temporary image is removed


def test_flash_failure_raises(tmp_path):
    image = tmp_path / "fw.bin"
    image.write_bytes(b"\x00" * 100)
    with _served(FakePod(ok=False)) as client:
        # Jumpstarter's upload adapter wraps the driver's error in an ExceptionGroup.
        with pytest.raises(BaseException) as info:
            client.flasher.flash(str(image))
    assert "target not examined" in " ".join(_messages(info.value))


def _messages(exc):
    if isinstance(exc, BaseExceptionGroup):
        return [m for e in exc.exceptions for m in _messages(e)]
    return [str(exc)]
