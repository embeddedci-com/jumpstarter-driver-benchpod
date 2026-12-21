# Changelog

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
