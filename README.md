# jumpstarter-driver-benchpod

A [Jumpstarter](https://jumpstarter.dev) driver for the
[EmbeddedCI BenchPod](https://www.embeddedci.com/benchpod), a hardware-in-the-loop tester that
powers, flashes and measures the board under test.

One exporter entry gives a composite driver with five children:

| Child | Jumpstarter interface | What it does |
|---|---|---|
| `power` | `PowerInterface` | Target power on/off/cycle; `read()` from the pod's current monitor |
| `serial` | `PySerialClient` stream | The DUT's UART console through the pod (pexpect, `j ... serial pipe`) |
| `flasher` | `FlasherInterface` | Flash ELF/HEX/BIN over SWD or JTAG through the pod's probe (no read-back: `dump` is not supported) |
| `can` | Jumpstarter `CanClient` (a python-can bus) | The pod's CAN / CAN FD port; ISO-TP, UDS and cantools code runs on it unchanged |
| `instrument` | BenchPod-specific | ADC reads and captures, logic analyzer, DAC waveforms, GPIO, target reset |

Pins, I/O voltage, supply, baud rate and the SWD target come from the wiring profile stored on the
pod (the same profiles the BenchPod web app edits), so the exporter config only needs a connection.

Status: early release. Works with Jumpstarter 0.9 and 0.10 (tested against 0.10.0-rc.4).

## Install

```bash
pip install jumpstarter-driver-benchpod
```

**OpenOCD, for flashing.** The `flasher` runs OpenOCD on the exporter host and needs its CMSIS-DAP
TCP backend, which is newer than OpenOCD 0.12.0: the `apt` and `brew` packages are too old. Install
[xPack OpenOCD](https://github.com/xpack-dev-tools/openocd-xpack/releases) and put its `bin`
directory on the exporter's `PATH`. This must run without an error:

```bash
openocd -c "adapter driver cmsis-dap" -c "cmsis-dap backend tcp" -c "exit"
```

**Cloud connections** (`embeddedci:<device>`) sign in with `benchpod login` on the exporter host or
an API key in `BENCHPOD_API_KEY`.

## Exporter configuration

```yaml
export:
  benchpod:
    type: jumpstarter_driver_benchpod.driver.BenchPod
    config:
      connection: "usb:benchpod-xxxxxx"
      wiring_profile: "nucleo-f446re"
      can_term: true
```

| Setting | Default | Meaning |
|---------|---------|---------|
| `connection` | the SDK's default | `host[:port]`, `usb`, `usb:<pod name>`, a pod name found over mDNS, or `embeddedci:<device>` (EmbeddedCI cloud). |
| `wiring_profile` | the pod's default profile | A wiring profile stored on the pod: LA channels, I/O voltage, supply, UART baud rate, SWD target. |
| `wiring` | unset | A wiring profile file on the exporter host instead of a stored profile. |
| `la_voltage` | the profile's | The board's I/O voltage in volts. Without it, the BenchPod SDK selects the profile's voltage when the pod has none: on connect for the pod's default profile, else before the first operation that uses the LA pins. |
| `supply` | the profile's | Target supply for `power`, for example `5v`. |
| `flash_target` | the profile's | OpenOCD target for `flasher`, for example `target/stm32f4x.cfg`. |
| `flash_load_address` | `0` | Where a raw `.bin` image is written, for example `0x08000000`. `.elf` and `.hex` images carry their own addresses. |
| `baudrate` | the profile's | UART baud rate for `serial`. |
| `lease_wait` | `60` | Seconds to wait for the pod's own lease when another user holds it. |
| `can` | `true` | Add the `can` child. |
| `can_bitrate` | `500000` | CAN nominal bit rate. |
| `can_data_bitrate` | unset | CAN FD data-phase bit rate; unset is classic CAN. |
| `can_mode` | `normal` | `normal`, `listen`, or a loopback for a self-test without a bus (`internal`, `external`). |
| `can_term` | `false` | The pod's switchable 120 Ohm termination. A client can switch it for its own lease with `set_termination`. |

With Jumpstarter 0.10 or later, `jmp driver schema BenchPod` prints the same as JSON Schema.

## Use

```python
from jumpstarter.common.utils import env

with env() as client:
    pod = client.benchpod
    pod.flasher.flash("build/firmware.elf")
    with pod.serial.pexpect() as console:
        pod.power.on()
        console.expect("boot ok", timeout=10)
    print(pod.instrument.adc_read()["voltage"])
    la = pod.instrument.capture_la(samples=10000, sample_rate_hz=1e6)
    pod.power.off()
```

CAN is a python-can bus, so the usual tools work on the client:

```python
import can, isotp

bus = client.benchpod.can
bus.send(can.Message(arbitration_id=0x7DF, data=[0x02, 0x01, 0x0C], is_extended_id=False))
reply = bus.recv(timeout=1.0)
stack = isotp.CanStack(bus, address=isotp.Address(isotp.AddressingMode.Normal_11bits, txid=0x7E0, rxid=0x7E8))
bus.set_termination(True)          # the pod's 120 Ohm, until the lease ends
print(bus.can_status())            # error counters, bus-off
```

The CAN port is configured on the first frame and switched off when the lease ends. A CAN FD frame
sent on a classic CAN bus (no `can_data_bitrate`) is refused with an error.

From a `jmp shell`: `j benchpod power on`, `j benchpod serial pipe`,
`j benchpod flasher flash firmware.elf`, `j benchpod instrument adc-read`.

## Locking

The driver connects to the pod when a client first uses it and disconnects when the lease
ends. While connected it holds the pod's own lease, so the BenchPod web app, the EmbeddedCI cloud
and other SDK users see the pod as busy instead of driving it at the same time.

When the lease ends the driver closes the console and the CAN port, stops a waveform it started and
releases the GPIO pins it claimed. Periodic CAN sends stop, a CAN receive that is still waiting ends
with an error, and the CAN termination goes back to `can_term` for the next lease. A stopped DAC
output holds its last voltage; it does not return to 0 V. Target power stays as the client left it.

## Testing

Results and full output from a real board, in every mode: [docs/hardware-results.md](docs/hardware-results.md).

None of this needs Kubernetes: Jumpstarter's local mode runs the exporter inside `jmp shell`.

- **Unit tests** (no pod, no simulator): `pytest tests` runs power, console, flasher, CAN and
  instrument tests against a fake pod; the simulator tests skip without one.
- **Simulated pod** (no hardware): start `benchsim` from
  [benchpod-sim](https://github.com/embeddedci-com/benchpod-sim)
  (`go run ./cmd/benchsim -addr 127.0.0.1:18381 -wiring /tmp/sim-wiring.json`), then
  `BENCHPOD_SIM=127.0.0.1:18381 BENCHPOD_SIM_WIRING=/tmp/sim-wiring.json BENCHPOD_TLS=off pytest`.
- **Real board**: [`examples/test_process_node.py`](examples/test_process_node.py) flashes a
  NUCLEO-F446RE with the [process-node example](https://github.com/embeddedci-com/examples/tree/main/process-node-stm32) (its README has the wiring), boots it on the console, reads its power, resets it,
  captures its UART on the logic analyzer, exchanges CAN frames with the board's CAN node
  (`can_term: true` in the exporter config) and checks the pod reports itself busy to other clients:

  ```bash
  jmp shell --exporter-config examples/exporter.yaml -- \
      env FIRMWARE=process-node.elf BENCHPOD_CONNECTION=usb:benchpod-xxxxxx pytest examples/test_process_node.py
  ```

## Network modes

The driver runs the same in every Jumpstarter mode. Tested on a bench: local mode, direct mode
(`jmp run --tls-grpc-listener` with TLS and a passphrase, client in a container on another
network) and distributed mode (controller in Kubernetes). The exporter also reaches the pod
through the EmbeddedCI cloud (`connection: embeddedci:<device>`), so the exporter host need not be
next to the pod; expect slower flashing that way (about 40 s for a 1.5 MB ELF).

- **Console timing**: the pod opens its UART session when the client's stream starts, and the
  client does not wait for it. Wait for output (a prompt) before resetting or powering the board
  if the test needs its first lines; over a slow link the open takes a few hundred ms.

- **Direct mode with TLS**: the client verifies the exporter's certificate against gRPC's
  roots, so with a self-signed certificate point it at that certificate:
  `GRPC_DEFAULT_SSL_ROOTS_FILE_PATH=exporter-cert.pem jmp shell --tls-grpc host:port --passphrase ...`.
  The client's `--tls-grpc-insecure` turns TLS off; it does not skip verification.
- **Distributed mode**: the client's `drivers.allow` patterns are matched against full class
  paths, and the pod's children use Jumpstarter's own client classes (composite, power, pyserial,
  opendal, can) next to ours. Allow `jumpstarter_driver_*`; `jumpstarter_driver_benchpod` alone
  matches nothing.
- **`jmp run` on macOS**: the exporter forks after loading its
  config, and several macOS libraries fail in a forked child. Start it with
  `no_proxy='*' OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES GRPC_DNS_RESOLVER=native jmp run ...`
  (Python's proxy lookup, Objective-C initialisation and gRPC's c-ares resolver). Found on macOS;
  a Linux exporter has not been tried with `jmp run` yet.

## Test results in EmbeddedCI

Tests run inside `jmp shell` can still upload their results to EmbeddedCI
(`pytest --embeddedci-upload`) for run history, comparisons and traces.

## License

Apache 2.0
