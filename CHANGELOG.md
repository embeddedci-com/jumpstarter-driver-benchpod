# Changelog

## 0.3.1

- Changed: the I/O voltage is selected by the BenchPod SDK, not by the driver. The driver used to set
  the wiring profile's voltage on every connect, also for a status read, and without the SDK's
  checks. Needs `embeddedci` 4.2.1 or later.
- Fixed: a CAN receive without a timeout, or a periodic send, that was still running when a lease
  ended connected to the pod again and kept it busy. Both now end with the lease.
- Fixed: termination switched with `set_termination` lasted into later leases, and stayed switched in
  when the CAN port was never opened. It now goes back to `can_term` when the lease ends.
- Fixed: a CAN FD frame sent on a classic CAN bus went out as a classic frame. It is now refused.
- Added: `flash_load_address` in the exporter configuration, for raw `.bin` images.
- Tests run on pull requests, and cover one lease after another.

## 0.3.0

- Changed: `instrument.status()` is now `instrument.pod_status()`. The old name hid Jumpstarter's own
  `status` property. `j benchpod instrument status` is unchanged.
- Fixed: the console's UART session is closed when a client is cut off, not only when it closes the
  stream itself.
- Fixed: when a lease ends, a waveform started with `generate` is stopped and claimed GPIO pins are
  released.
- Fixed: cloud (`embeddedci:<device>`) and pod-name (mDNS) connections work from a plain install; the
  packages they need are now dependencies.
- Tested on a real board with Jumpstarter 0.9 and 0.10.0-rc.4: see docs/hardware-results.md.
- README: the OpenOCD version flashing needs, and how a cloud connection signs in.

## 0.2.0

- Works with Jumpstarter 0.9 and 0.10; CI tests both.
- Fixed: sample counts and LA channel numbers sent by a client arrived as floats; the driver
  now casts them before calling the pod.
- `jmp driver schema BenchPod` (Jumpstarter 0.10) lists the configuration (the driver is registered under the
  `jumpstarter.drivers` entry point).
- Tests for every child against a fake pod, so they run without hardware or the simulator.
- Lint with Jumpstarter's ruff rules and typos.
- Tested through the EmbeddedCI cloud connection (`connection: embeddedci:<device>`). The
  hardware example waits for the console before resetting the board, for slow links.

## 0.1.0

- First release: power, serial console, flasher, CAN (python-can bus) and instrument children.
- The pod's I/O voltage comes from its wiring profile when none is selected.
- Tested on a BenchPod with a NUCLEO-F446RE in local, direct (TLS) and distributed (Kubernetes) mode.
