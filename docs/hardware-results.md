# Hardware test results

The hardware test in [`examples/test_process_node.py`](../examples/test_process_node.py), run through
Jumpstarter against a real BenchPod.

## Setup

- **Pod:** BenchPod analog v3 (an older revision), firmware 4.2.0.
- **Board under test:** NUCLEO-F446RE running the
  [process-node example](https://github.com/embeddedci-com/examples/tree/main/process-node-stm32),
  with an MCP2515 CAN node on the pod's CAN bus.
- **Software:** Jumpstarter 0.10.0rc4 (local and cloud runs) and 0.9.0 (direct and distributed
  runs), embeddedci SDK 4.2.0, Python 3.12, macOS exporter host.
- **Date:** 2026-12-21, with driver 0.2.0.

| Test | What it checks |
|---|---|
| `test_flash` | Flashes the ELF over SWD with the flasher |
| `test_boot_console` | Powers the board and reads its boot banner and prompt on the serial console |
| `test_power_reading` | Reads the board's supply voltage and current |
| `test_reset_reboots` | Resets the board and sees it boot again on the console |
| `test_la_sees_uart_traffic` | Captures the boot log on the logic analyzer |
| `test_can_echo` | Sends CAN frames; the board echoes each one back on id+1 |
| `test_pod_reports_busy_to_other_clients` | A second client is refused while the lease holds the pod |

## Summary

| Mode | How the exporter reaches the pod | Result |
|---|---|---|
| Local (`jmp shell --exporter-config`) | USB | 7 passed in 13 s |
| Local, pod through the EmbeddedCI cloud | `embeddedci:<device>` | 7 passed in 53 s |
| Direct (`jmp run --tls-grpc-listener`, TLS and a passphrase) | USB | 7 passed, twice |
| Distributed (controller on Kubernetes/kind, Jumpstarter 0.9) | USB | 7 passed, twice |

The full output of the first two runs follows. Most of the cloud run's time is flashing: about 40 s
for a 1.5 MB ELF, against 7 s over USB.

## Driver 0.3.0

Rerun on 2026-12-21 in local mode over USB, on the same bench: 7 passed in 13 s with Jumpstarter
0.10.0rc4, and 7 passed in 13 s with 0.9.0. The cloud, direct and distributed modes were not rerun.

Cleanup was checked on the pod as well, the last two with the driver's lease-end cleanup on and off:

| Case | Without the cleanup | Driver 0.3.0 |
|---|---|---|
| `j benchpod serial pipe` killed with SIGKILL | not measured | UART pins free within 2 s, lease still active |
| Lease ends with a GPIO pin driven | pin still driven | pin released |
| Lease ends with a 2 Hz sine playing (read by the board's ADC) | still swings 0.5 to 1.5 V in the next lease | stopped, holds its last level |

## Driver 0.3.1

Rerun on 2026-12-28 in local mode over USB with Jumpstarter 0.9.0, embeddedci SDK 4.2.4 and pod
firmware 4.2.7, on the same bench: 7 passed in 13 s. The exporter used a stored wiring profile that
is not the pod's default (`wiring_profile`). Jumpstarter 0.10, and the cloud, direct and distributed
modes were not rerun.

The changes of 0.3.1 were checked on the pod as well:

| Case | Result |
|---|---|
| Pod restarted (no I/O voltage), then a status read through the driver | I/O voltage still not selected |
| Console opened before power-on, on that pod | board boots on the console; the SDK selected the profile's 3.3 V |
| Termination switched in with the CAN port closed, lease ends | termination out, pod free for another client |
| Lease ends with a CAN receive without a timeout waiting | the receive ends with an error; the driver does not connect again; pod free |
| Lease ends with a periodic CAN send running | the send stops; CAN port off; the driver does not connect again; pod free |
| Next lease sends a frame (`can_term: true`) | CAN port on with termination in |

## Local mode, USB

```
============================= test session starts ==============================
platform darwin -- Python 3.12.11, pytest-9.2.0, pluggy-1.7.0 -- .venv/bin/python
rootdir: jumpstarter-driver-benchpod
configfile: pyproject.toml
plugins: embeddedci-4.2.0, cov-7.1.0, anyio-4.16.0
collecting ... collected 7 items
examples/test_process_node.py::test_flash PASSED [ 14%]
examples/test_process_node.py::test_boot_console PASSED [ 28%]
examples/test_process_node.py::test_power_reading PASSED [ 42%]
examples/test_process_node.py::test_reset_reboots PASSED [ 57%]
examples/test_process_node.py::test_la_sees_uart_traffic PASSED [ 71%]
examples/test_process_node.py::test_can_echo PASSED [ 85%]
examples/test_process_node.py::test_pod_reports_busy_to_other_clients PASSED [100%]
============================== slowest durations ===============================
7.41s call     examples/test_process_node.py::test_flash
2.62s call     examples/test_process_node.py::test_boot_console
1.38s call     examples/test_process_node.py::test_la_sees_uart_traffic
0.43s setup    examples/test_process_node.py::test_flash
0.36s call     examples/test_process_node.py::test_reset_reboots
0.21s call     examples/test_process_node.py::test_can_echo
0.06s call     examples/test_process_node.py::test_pod_reports_busy_to_other_clients
0.01s call     examples/test_process_node.py::test_power_reading
0.01s teardown examples/test_process_node.py::test_pod_reports_busy_to_other_clients
============================== 7 passed in 13.11s ==============================
```

## Local mode, pod through the EmbeddedCI cloud

```
============================= test session starts ==============================
platform darwin -- Python 3.12.11, pytest-9.2.0, pluggy-1.7.0 -- .venv/bin/python
rootdir: jumpstarter-driver-benchpod
configfile: pyproject.toml
plugins: embeddedci-4.2.0, cov-7.1.0, anyio-4.16.0
collecting ... collected 7 items
examples/test_process_node.py::test_flash PASSED [ 14%]
examples/test_process_node.py::test_boot_console PASSED [ 28%]
examples/test_process_node.py::test_power_reading PASSED [ 42%]
examples/test_process_node.py::test_reset_reboots PASSED [ 57%]
examples/test_process_node.py::test_la_sees_uart_traffic PASSED [ 71%]
examples/test_process_node.py::test_can_echo PASSED [ 85%]
examples/test_process_node.py::test_pod_reports_busy_to_other_clients PASSED [100%]
============================== slowest durations ===============================
40.09s call     examples/test_process_node.py::test_flash
3.34s call     examples/test_process_node.py::test_boot_console
3.15s call     examples/test_process_node.py::test_can_echo
2.16s call     examples/test_process_node.py::test_la_sees_uart_traffic
2.14s call     examples/test_process_node.py::test_reset_reboots
0.46s setup    examples/test_process_node.py::test_flash
0.24s call     examples/test_process_node.py::test_pod_reports_busy_to_other_clients
0.18s teardown examples/test_process_node.py::test_pod_reports_busy_to_other_clients
0.16s call     examples/test_process_node.py::test_power_reading
============================== 7 passed in 52.64s ==============================
```
