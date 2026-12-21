# jumpstarter-driver-benchpod

A [Jumpstarter](https://jumpstarter.dev) driver for the
[EmbeddedCI BenchPod](https://www.embeddedci.com/benchpod), a hardware-in-the-loop tester that
powers, flashes and measures the board under test.

One exporter entry gives a composite driver with four children:

| Child | Jumpstarter interface | What it does |
|---|---|---|
| `power` | `PowerInterface` | Target power on/off/cycle; `read()` from the pod's current monitor |
| `serial` | `PySerialClient` stream | The DUT's UART console through the pod (pexpect, `j ... serial pipe`) |
| `flasher` | `FlasherInterface` | Flash ELF/HEX/BIN over SWD or JTAG through the pod's probe |
| `instrument` | BenchPod-specific | ADC reads and captures, logic analyzer, DAC waveforms, GPIO, target reset |

Pins, I/O voltage, supply, baud rate and the SWD target come from the wiring profile stored on the
pod (the same profiles the BenchPod web app edits), so the exporter config only needs a connection.

Status: **prototype** (0.1.0). Tested against Jumpstarter 0.9.

## Install

```bash
pip install jumpstarter-driver-benchpod
```

## Exporter configuration

```yaml
export:
  benchpod:
    type: jumpstarter_driver_benchpod.driver.BenchPod
    config:
      connection: "usb"                 # host[:port], usb, usb:<pod name>, a pod name, embeddedci:<device>
      # wiring_profile: "nucleo-f446re" # a profile stored on the pod (default: the pod's default)
      # supply: "5v"                    # overrides of the profile
      # flash_target: "target/stm32f4x.cfg"
      # baudrate: 115200
```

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

From a `jmp shell`: `j benchpod power on`, `j benchpod serial pipe`,
`j benchpod flasher flash firmware.elf`, `j benchpod instrument adc-read`.

## Locking

The driver connects to the pod when a client first uses it and disconnects when the lease
ends. While connected it holds the pod's own lease, so the BenchPod web app, the EmbeddedCI cloud
and other SDK users see the pod as busy instead of driving it at the same time.

## Testing

None of this needs Kubernetes: Jumpstarter's local mode runs the exporter inside `jmp shell`.

- **Simulated pod** (no hardware): start `benchsim` from
  [benchpod-sim](https://github.com/embeddedci-com/benchpod-sim)
  (`go run ./cmd/benchsim -addr 127.0.0.1:18381 -wiring /tmp/sim-wiring.json`), then
  `BENCHPOD_SIM=127.0.0.1:18381 BENCHPOD_SIM_WIRING=/tmp/sim-wiring.json BENCHPOD_TLS=off pytest`.
- **Real board**: [`examples/test_process_node.py`](examples/test_process_node.py) flashes a
  NUCLEO-F446RE with the process-node example, boots it on the console, reads its power, resets it,
  captures its UART on the logic analyzer and checks the pod reports itself busy to other clients:

  ```bash
  jmp shell --exporter-config examples/exporter.yaml -- \
      env FIRMWARE=process-node.elf BENCHPOD_CONNECTION=usb:benchpod-xxxxxx pytest examples/test_process_node.py
  ```

## Test results in EmbeddedCI

Tests run inside `jmp shell` can still upload their results to EmbeddedCI
(`pytest --embeddedci-upload`) for run history, comparisons and traces.

## License

Apache 2.0
