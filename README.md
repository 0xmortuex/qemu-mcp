# qemu-mcp

**Let your AI agent boot an operating system and drive it.**

<!-- mcp-name: io.github.0xmortuex/qemu-mcp -->

qemu-mcp is an [MCP](https://modelcontextprotocol.io) server that gives AI agents (Claude Code, or any MCP client) hands on a QEMU virtual machine: boot an ISO or a raw kernel, press keys, take screenshots, read the serial console, and wait for boot markers — all headless, with **zero cooperation from the guest**. No SSH, no guest agent, no network. If it boots in QEMU, an agent can drive it.

<p align="center">
  <img src="assets/demo-terminal.png" width="720" alt="MORT OS terminal after the agent typed help — captured through qemu-mcp">
</p>

*This screenshot was taken by an AI agent: it booted [MORT OS](https://github.com/0xmortuex/MortOS) (a hobby kernel with no SSH, no agent, no TCP required) headless, pressed `Esc`, typed `help`, and captured the framebuffer — four tool calls.*

## Who this is for

**OS developers and hobby kernel hackers.** The osdev inner loop is: edit kernel → build → boot in QEMU → *look at the screen* → type something → read serial → repeat. An AI agent can already do the edit and build steps; qemu-mcp gives it the rest of the loop, so it can boot-test its own kernel changes and actually see the triple fault.

It's equally useful for anyone who needs an agent to poke at a VM below the OS level: bootloaders, installers, BIOS/UEFI menus, recovery consoles, firmware.

## Why another QEMU MCP server?

The existing ones assume a *full, running guest OS* — they exec commands over SSH or a guest agent. That's useless when your guest is a 40 KB kernel you wrote yourself, an installer ISO, or anything pre-boot. qemu-mcp is built for the boot-test loop instead:

- **Serial console capture** — continuously logged to a file, readable at any time (`qemu_serial`), and writable too (`qemu_serial_send`)
- **`qemu_wait_serial`** — block until `"kernel ready"` (or `"login:"`, or your panic string) appears, the reliable way to sequence an automated boot test
- **`-kernel` boot** — boot a multiboot/bzImage kernel directly, with `append`/`initrd`
- **Screenshots of the VGA framebuffer** — works headless, shows exactly what a monitor would
- **Raw QMP escape hatch** — the full QEMU Machine Protocol when you need `memsave`, `system_reset`, `device_add`…

## Tools

| Tool | What it does |
|------|--------------|
| `qemu_boot` | Boot a VM headless from `iso`, `kernel` (+`append`/`initrd`), and/or `disk`. Any arch QEMU supports (`x86_64`, `i386`, `aarch64`, `riscv64`…), an optional `machine` (QEMU `-M`, required on some archs), an optional `smp` (QEMU `-smp`, number of virtual CPUs, for testing SMP-aware guest code) plus optional `smp_cores`/`smp_threads`/`smp_sockets`/`smp_maxcpus` (QEMU `-smp` topology qualifiers `cores=`/`threads=`/`sockets=`/`maxcpus=` combined onto the same flag, for shaping a guest's CPU topology rather than just its total count), an optional `accel` (QEMU `-accel`, e.g. `"kvm:tcg"`/`"hvf:tcg"`/`"whpx:tcg"`, to opt into hardware acceleration), an optional `cpu` (QEMU `-cpu`, e.g. `"qemu64,+avx"`/`"max"`/`"host"`, to select or customize the emulated CPU model for testing a specific feature set), an optional `hostfwd` (QEMU's `hostfwd` rule, e.g. `"tcp::2222-:22"`, to reach a guest service like SSH from the host without needing QEMU's own NIC/chipset flags), `no_reboot`/`no_shutdown` (QEMU's `-no-reboot`/`-no-shutdown`, to freeze the VM on a guest crash/reboot/poweroff instead of losing the crash screen to a restart or exit), an optional `max_runtime_s` (force-stop the VM that many seconds after boot — a safety net against a VM an agent forgets to `qemu_stop`), an optional `vnc_display` (QEMU `-vnc :<n>`, to watch the guest live over VNC on TCP port `5900+n`, alongside the normal headless `-display none`), arbitrary extra QEMU args (networking, devices…), and overridable `qmp_connect_timeout_s`/`qmp_read_timeout_s` for slow hosts or long-running QMP commands |
| `qemu_version` | Report the installed `qemu-system-<arch> --version` output, without booting a VM |
| `qemu_machines` | Report `qemu-system-<arch> -M help` output: every valid `qemu_boot` `machine` value for that arch, without booting a VM |
| `qemu_cpu_models` | Report `qemu-system-<arch> -cpu help` output: every valid `qemu_boot` `cpu` value for that arch, without booting a VM |
| `qemu_disk_create` | Create a fresh disk image via `qemu-img create` (`format` `"qcow2"`/`"raw"`, `size` like `"10G"`), ready for `qemu_boot`'s `disk` param — `qemu_boot` never creates one itself |
| `qemu_disk_resize` | Grow or shrink an existing disk image via `qemu-img resize`. `size` is absolute (`"20G"`) or relative (`"+5G"`/`"-1G"`); `shrink=true` is required to actually shrink below the current size, since that can discard data past the new end. Refuses to run if the disk is attached to a currently running VM (whether given to `qemu_boot` directly or swapped in later via `qemu_change_media`), or to one whose `qemu_boot` call is still in flight (use `qemu_stop`/wait for that boot to finish, or QEMU's live `block_resize` via `qemu_qmp`) |
| `qemu_screenshot` | PNG of the guest's display, straight from the framebuffer |
| `qemu_type` | Type text as keyboard input (`\n` = Enter, shifted symbols handled, tunable keystroke delay) |
| `qemu_key` | Press a key or chord: `enter`, `esc`, `f12`, `ctrl-alt-f2`… |
| `qemu_mouse` | Move the absolute pointer (fractions of screen width/height) and optionally click `left`/`right`/`middle`, scroll with `wheel-up`/`wheel-down`/`wheel-left`/`wheel-right`, or press a 5-button mouse's `side`/`extra` buttons |
| `qemu_pause` | Pause the VM's execution (QMP `stop`) without exiting QEMU — RAM/device state stay frozen until `qemu_resume`. Useful for inspecting a VM without guest time advancing, or for a guaranteed-consistent `qemu_snapshot_save` |
| `qemu_resume` | Resume a VM previously paused with `qemu_pause` (QMP `cont`) |
| `qemu_snapshot_save` | Save a full RAM+device snapshot under a tag (needs a qcow2 disk). Reports failure if QEMU's savevm rejects it (e.g. a raw disk) instead of claiming success |
| `qemu_snapshot_load` | Restore a VM to a previously saved snapshot tag. Reports failure if QEMU's loadvm rejects it (e.g. an unknown tag) instead of claiming success |
| `qemu_snapshot_delete` | Delete a previously saved snapshot tag, freeing its space in the qcow2 disk. Reports failure if QEMU's delvm rejects it (e.g. an unknown tag) instead of claiming success |
| `qemu_snapshot_list` | List snapshot tags saved on the VM's qcow2 disk (raw `info snapshots` output), so you can see what's available before loading or deleting one |
| `qemu_change_media` | Swap the medium in a removable drive (e.g. a CD-ROM) without rebooting. `device` is the block backend's id/QOM path, found via `qemu_qmp(name, "query-block")` — not guessable, since it depends on the machine type/QEMU version |
| `qemu_serial` | Tail the serial console (COM1) output — works after the VM has exited too, to see what it printed right before dying |
| `qemu_serial_send` | Write text to the serial console (COM1) |
| `qemu_inspect` | Show the exact QEMU command line used to boot the VM, plus a tail of QEMU's own stdout/stderr log (not the guest's — that's `qemu_serial`). Works after the VM has exited too |
| `qemu_wait_serial` | Block until given text appears on serial, or timeout. Each wait only searches output after the previous match, so waiting for a prompt after a command finds the new one (`from_start=True` searches the whole log) |
| `qemu_wait_screen` | Block until the display stops changing (for VGA-only guests with no serial output), or timeout. A blinking text cursor counts as settled (`max_changed_pixels`, default 64) |
| `qemu_list` | All managed VMs with state, arch, machine, hostfwd, pid, uptime. A VM paused via `qemu_pause` shows as `running (paused)`; one booted with `max_runtime_s` shows `auto-stops in Ns`; one booted with `vnc_display` shows `VNC on :n` |
| `qemu_stop` | Graceful ACPI powerdown, or `force=true` to kill. `graceful_timeout_s`/`kill_timeout_s` override the default 10s/3s waits |
| `qemu_qmp` | Run any raw QMP command on the VM |

Multiple named VMs can run at once.

Every tool declares all four MCP behaviour hints, so your client knows which calls to
confirm with you. Only the waiting and reading tools (`qemu_screenshot`, `qemu_serial`,
`qemu_inspect`, `qemu_wait_serial`, `qemu_wait_screen`, `qemu_snapshot_list`, `qemu_version`,
`qemu_machines`, `qemu_cpu_models`) are read-only. `qemu_boot` and `qemu_list` are marked destructive because they clean up VMs
that exited on their own, deleting their serial logs; read a crashed guest's output with
`qemu_serial` first. `qemu_boot` and `qemu_qmp` are open-world: `extra_args` and raw QMP
can reach anything QEMU can.

## Resources

Besides tools, this server exposes two read-only MCP resources for a client that can fetch
resources directly, without a tool-call round trip:

| Resource | What it is |
|----------|------------|
| `serial://<vm-name>` | The full COM1 serial console log for the named VM — the same data `qemu_serial` reads, as plain text. Works after the VM has exited too. |
| `screenshot://<vm-name>` | The VM's display as a PNG image — the same data `qemu_screenshot` captures, as a binary resource. Unlike `serial://`, this needs a live QMP connection, so it only works while the VM is running. |

## Install

Requirements: Python 3.10+, and [QEMU](https://www.qemu.org/download/) on your PATH (on Windows, `C:\Program Files\qemu` is found automatically, or set `QEMU_DIR`).

```bash
pip install qemu-mcp
```

**Claude Code:**

```bash
claude mcp add qemu -- qemu-mcp
```

**Any other MCP client** (stdio transport):

```json
{
  "mcpServers": {
    "qemu": {
      "command": "qemu-mcp"
    }
  }
}
```

Or without installing, via [uv](https://docs.astral.sh/uv/): `claude mcp add qemu -- uvx qemu-mcp`

## Example session

> **you:** boot build/os.iso and check the shell works
>
> **agent:** `qemu_boot(name="test", iso="build/os.iso", arch="i386")` → booted
> `qemu_wait_serial(name="test", text="boot ok")` → FOUND
> `qemu_type(name="test", text="help\n")`
> `qemu_screenshot(name="test")` → *sees the help output rendered*
> `qemu_stop(name="test", force=true)`
> "Your ISO boots, the shell responds to `help`, and the new command is listed. Screenshot attached."

A typical kernel test the agent can run by itself:

```
qemu_boot(name="k", kernel="build/kernel.elf", arch="i386",
          extra_args="-device rtl8139,netdev=n0 -netdev user,id=n0")
qemu_wait_serial(name="k", text="MORTNET READY", timeout_s=20)
qemu_serial_send(name="k", text="net\n")  # guest has no keyboard driver, only a serial shell
qemu_serial(name="k")          # did DHCP bind?
qemu_screenshot(name="k")      # what does the console show?
```

### Non-x86 archs

`x86_64` and `i386` boot with no `machine` argument. Other archs have no
default machine in QEMU and need `-M` set explicitly, or they'll fail to
boot:

```
qemu_boot(name="a", kernel="build/kernel-aarch64.elf", arch="aarch64", machine="virt")
qemu_boot(name="r", kernel="build/kernel-riscv64.elf", arch="riscv64", machine="virt")
```

Run `qemu_machines(arch="aarch64")` for the full list of machines an arch supports —
it reports `qemu-system-<arch> -M help`'s own output without needing a shell.

`virt` has no default display device — unlike the PC-family boards `x86_64`/
`i386` boot with, it doesn't wire up VGA on its own. `qemu_screenshot`/
`qemu_wait_screen` against a `virt` VM will see an empty/black framebuffer (or
a QMP error, depending on QEMU version) unless the guest itself sets one up,
which most bare-metal aarch64/riscv64 kernels don't. Add a display device
explicitly if you need screenshots:

```
qemu_boot(name="a", kernel="build/kernel-aarch64.elf", arch="aarch64",
          machine="virt", extra_args="-device virtio-gpu-pci")
```

(This is documented QEMU `virt`-board behavior, not verified against a real
boot in this environment — no QEMU available here.)

### Hardware acceleration

`qemu_boot` defaults to TCG (QEMU's software emulator) with no `accel` given -
correct on any host, but a real slowdown for anything beyond a trivial kernel.
Opt into your host's accelerator with `accel`, falling back to TCG if it's
unavailable so the boot doesn't hard-fail on a host without it:

```
qemu_boot(name="fast", kernel="build/kernel.elf", accel="kvm:tcg")   # Linux
qemu_boot(name="fast", kernel="build/kernel.elf", accel="hvf:tcg")   # macOS
qemu_boot(name="fast", kernel="build/kernel.elf", accel="whpx:tcg")  # Windows
```

If the requested accelerator genuinely isn't usable on the host (no `/dev/kvm`
permission, virtualization disabled in firmware, etc.) QEMU itself reports why
QEMU exited, and `qemu_boot` surfaces that in the error it raises.

### CPU model

`qemu_boot` defaults to QEMU's own default CPU model for the arch/machine.
Pass `cpu` (QEMU `-cpu`) to test guest code against a specific model or
feature set instead:

```
qemu_boot(name="k", kernel="build/kernel.elf", cpu="qemu64,+avx")  # base model + one extra feature
qemu_boot(name="k", kernel="build/kernel.elf", cpu="max")          # every feature QEMU/TCG can emulate
qemu_boot(name="k", kernel="build/kernel.elf", accel="kvm", cpu="host")  # pass the host CPU through under KVM
```

Run `qemu_cpu_models(arch="x86_64")` for the full list of models/features an
arch supports — it reports `qemu-system-<arch> -cpu help`'s own output without
needing a shell.

### CPU topology

`smp` alone sets a flat vCPU count. For guest code that cares about the
socket/core/thread *shape* (ACPI MADT entries, CPUID topology leaves,
per-socket vs. per-core scheduling), pass `smp_cores`/`smp_threads`/
`smp_sockets`/`smp_maxcpus` too - they're combined onto the same `-smp` flag:

```
qemu_boot(name="k", kernel="build/kernel.elf",
          smp=8, smp_cores=4, smp_threads=2, smp_sockets=1)
# -> -smp 8,cores=4,threads=2,sockets=1
```

`smp` itself is optional when the topology params are given - QEMU can infer
the total CPU count from `cores`/`threads`/`sockets`.

### Host port forwarding

To reach a guest service (SSH, a web server under test) from the host without
needing QEMU's NIC/chipset flags, pass `hostfwd` (QEMU's `hostfwd` rule):

```
qemu_boot(name="k", disk="build/linux.qcow2", hostfwd="tcp::2222-:22")
# host:2222 -> guest:22, e.g. ssh -p 2222 user@localhost
```

This adds `-netdev user,id=net0,hostfwd=...` and `-device e1000,netdev=net0`
for you - the guest needs its own e1000 driver, which most general-purpose
OSes (Linux included) already have built in. For a bare-metal kernel with its
own NIC driver (like the `rtl8139` example above), use `extra_args` instead -
`hostfwd` is for forwarding a port to a guest that already has working
networking, not for picking which NIC a from-scratch kernel talks to.

To forward more than one port, give a comma-separated list of rules - QEMU's
`-netdev user` accepts `hostfwd=` multiple times on one netdev, so both land
on the same NIC instead of needing a second one:

```
qemu_boot(name="k", disk="build/linux.qcow2", hostfwd="tcp::2222-:22,tcp::8080-:80")
# host:2222 -> guest:22 (ssh), host:8080 -> guest:80 (http)
```

A rule's host port may also be the literal `auto` to have `qemu_boot` pick a
free port itself (the same way it already does for the QMP/serial ports),
useful when you don't care which host port is used, just that it's free:

```
qemu_boot(name="k", disk="build/linux.qcow2", hostfwd="tcp::auto-:22")
# qemu_boot's return value and qemu_list's hostfwd= note report the port
# actually chosen, e.g. "hostfwd=tcp::54321-:22", not the literal "auto"
```

### Freezing on a crash

Without `-no-reboot`/`-no-shutdown`, a guest kernel panic (triple fault, or
an ACPI shutdown) immediately restarts or exits the emulated machine - by
the time `qemu_wait_serial`/`qemu_screenshot` looks, the crash screen or
last serial output is already gone. Pass `no_reboot`/`no_shutdown` to freeze
QEMU instead, leaving the VM inspectable (`qemu_screenshot`, `qemu_serial`)
until you stop it yourself:

```
qemu_boot(name="k", kernel="build/kernel.elf", no_reboot=True, no_shutdown=True)
```

### Auto-stopping a forgotten VM

A VM an agent boots and then never `qemu_stop`s keeps its QEMU process,
QMP/serial ports, and workdir alive forever - in a long session this quietly
piles up. Pass `max_runtime_s` to force-stop it automatically after that many
seconds (same as `qemu_stop(force=True)`); calling `qemu_stop` yourself
before the deadline cancels it:

```
qemu_boot(name="k", kernel="build/kernel.elf", max_runtime_s=300)
```

`qemu_list` shows the remaining time as `auto-stops in Ns`.

### Watching the guest live over VNC

`qemu_screenshot`/`qemu_wait_screen` are one-shot PPM dumps - fine for an
agent, but there's no way for a human sitting next to it to just watch the
guest live. Pass `vnc_display` to add QEMU's `-vnc :<n>`, which runs
alongside the normal headless `-display none` rather than replacing it, then
point any VNC client at this host on TCP port `5900+n`:

```
qemu_boot(name="k", disk="build/linux.qcow2", vnc_display=1)
# connect a VNC client to localhost:5901
```

Like `hostfwd`'s host port, `vnc_display` is probed pre-flight (a bind
attempt on its TCP port) so a collision - two VMs sharing a display number,
or an unrelated VNC server already bound to it - raises a clear error
instead of QEMU's own confusing bind-failure output. There's no `auto`
sugar for `vnc_display` the way `hostfwd`'s host port has one; pick a
display number yourself.

## Debugging the kernel

qemu-mcp lets an agent *see* a crash. To find out *why* it happened, pair it with
[gdbstub-mcp](https://github.com/0xmortuex/gdbstub-mcp). Boot with QEMU's gdbstub on
and an interrupt log:

```python
qemu_boot(name="k", kernel="build/kernel.elf", no_reboot=True,
          extra_args="-s -S -d int,cpu_reset -D int.log")
```

Then the agent can `debug_connect` with the kernel ELF, set breakpoints on symbols
or `file.c:line`, read registers and memory, and get backtraces. If the VM triple
faults, `debug_explain_fault` turns `int.log` into the exception chain and its root
cause. No gdb binary is needed.

## Tests

[![CI](https://github.com/0xmortuex/qemu-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/0xmortuex/qemu-mcp/actions/workflows/ci.yml)

Unit tests for the character/key-name -> QMP qcode translation in `keys.py`,
the screen-fraction -> QMP pointer-event translation in `mouse.py`, the
serial chardev args and reconnect logic in `serial.py`, the framebuffer
stability tracker in `screen.py`, the snapshot tag validation and HMP
command-line building in `snapshot.py`, the QMP client's error handling in
`qmp.py`, the missing-binary error path, the `__version__`/`pyproject.toml`
version-drift guard in `test_version.py`, the pinned tool behaviour hints
(readOnlyHint/destructiveHint/idempotentHint/openWorldHint) in
`test_tool_hints.py`, and an MCP stdio handshake smoke test all need no QEMU
install - this is what CI runs on every push:

```bash
pip install -e ".[test]"
ruff check src tests
mypy --strict src
pytest tests/test_keys.py tests/test_mouse.py tests/test_screen.py tests/test_snapshot.py tests/test_serial.py tests/test_qmp.py tests/test_vm.py tests/test_stdio_handshake.py tests/test_tool_hints.py tests/test_version.py
```

There's also an end-to-end test that boots a real ISO and exercises every tool:

```bash
QEMU_MCP_TEST_ISO=path/to/anything-bootable.iso python tests/smoke_test.py
```

`qemu_snapshot_save`/`qemu_snapshot_load` need a qcow2 disk rather than an
ISO, so they're only exercised if you also set `QEMU_MCP_TEST_QCOW2` to a
qcow2 disk image (booted as a second VM alongside the ISO one).

## Notes

- VMs run headless (`-display none`); screenshots still work because QEMU keeps rendering the VGA framebuffer.
- Serial output requires the guest to write to COM1 (most hobby kernels and all Linux `console=ttyS0` setups do). Guests that only draw to VGA are still fully drivable via screenshots + keys.
- `qemu_stop` tries ACPI powerdown first; hobby kernels usually ignore it and get killed after a grace period — use `force=true` to skip the wait, or raise `graceful_timeout_s` (default 10s) for a guest that legitimately needs longer to shut down cleanly.
- `qemu_stop` waits briefly (up to 5s, best-effort) for any in-flight `qemu_wait_serial`/`qemu_wait_screen`/`qemu_screenshot`/`qemu_serial_send`/`qemu_qmp`/`qemu_change_media`/`qemu_type`/`qemu_key`/`qemu_mouse`/`qemu_pause`/`qemu_resume`/`qemu_snapshot_save`/`qemu_snapshot_load`/`qemu_snapshot_delete`/`qemu_snapshot_list` call against the same VM to finish before closing its QMP/serial connections and removing its temp directory, so a call racing a concurrent stop sees a clean result instead of an error from a handle closed out from under it.
- This server launches QEMU processes on your machine with files you point it at. `extra_args` is passed to QEMU verbatim — same trust level as running QEMU yourself.

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the exact local setup and checks
CI runs.

## Security

qemu-mcp assumes the agent driving it is trusted — it does not sandbox
`qemu_qmp`, `extra_args`, or `hostfwd`. See [SECURITY.md](SECURITY.md) for
the full trust model and how to report a vulnerability.

## License

MIT
