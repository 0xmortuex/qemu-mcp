# Backlog

Real, finishable improvements — the daily agent picks ONE and ships it end-to-end.
Rules: check items off when done, add follow-ups you discover, never do two at once,
smallest-reviewable-change wins.

Finished items below are kept to a short one-line title — the full verification
narrative (what was tested, what still needs a real QEMU boot) for each one lives in
`BACKLOG_ARCHIVE.md`, in the same order, alongside `CHANGELOG.md` and `git log`. Keep
new entries here short too; put the detail in the commit message instead, so this file
stays something the next session can actually read before picking today's item.

## Features
- [x] `qemu_mouse` tool
- [x] Bidirectional serial: switch `-serial file:` to a chardev socket so a new `qemu_serial_send` tool can write to the guest console; keep the file log
- [x] Snapshot tools
- [x] `machine` parameter on `qemu_boot` (aarch64/riscv64 need `-M virt`; document per-arch examples in README)
- [x] `qemu_wait_screen`

## Quality
- [x] Pin `mcp` below the breaking 2.0.0 release
- [x] Unit tests for `keys.py` (`char_to_keys` full printable-ASCII round-trip, `parse_combo` good + error cases)
- [x] GitHub Actions CI: ruff + the pytest unit tests + `mcp_handshake`-style stdio smoke on ubuntu-latest and windows-latest (handshake needs no QEMU)
- [x] Type-check pass (`mypy --strict src/`) and fix what it finds
- [x] Migrate off `FastMCP` to the mcp 2.0 `MCPServer` API deliberately, then drop the `<2.0.0` pin
- [x] Better error when an arch binary is missing: list which qemu-system-* binaries WERE found
- [x] `char_to_keys` silently accepted multi-char strings (`str.islower()`/`isdigit()`/`isupper()` match whole strings, not just one char) and returned a nonsense key combo instead of raising

## Quality
- [x] `vm.stop()` never removed the per-VM `tempfile.mkdtemp()` workdir (serial log + screendump/snapshot scratch files)

- [x] `vm.boot()`'s two QMPError failure branches (QEMU exits immediately / QMP never connects) left the per-VM `tempfile.mkdtemp()` workdir behind on the way out

## Quality
- [x] README's "Tests" section documented a `pytest` command that omitted `tests/test_screen.py` and `tests/test_snapshot.py`

## Quality
- [x] `qemu_list` gave no way to tell which arch/machine a running VM was booted with

## Quality
- [x] `vm.boot()`'s `name` param had no validation

## Quality
- [x] `QMPClient` left socket-level failures unwrapped

## Follow-ups discovered (not started)
- [x] A VM that exits on its own outside of `qemu_stop` (guest kernel panic that also kills the QEMU process, or `quit` sent via the `qemu_qmp` escape hatch) stayed in `qemu_list`'s registry as `exited(...)` forever, and its…

## Quality
- [x] `qemu_boot`'s `memory_mb` had no lower-bound validation

## Quality
- [x] `QMPClient`'s connect timeout (20s) and per-read timeout (15s) were hardcoded with no way to override them

## Quality
- [x] `qemu_serial` went through `get_vm`, which raises `RuntimeError` for any VM that isn't currently running

## Quality
- [x] `qemu_boot`'s `qmp_connect_timeout_s`/`qmp_read_timeout_s` had no validation

## Quality
- [x] `qemu_boot`'s `extra_args` had no validation

## Distribution
- [x] PyPI packaging: verify `python -m build` output, add publish workflow (trusted publishing)
- [ ] README: terminal-cast GIF of a full boot-type-screenshot loop — needs a real QEMU boot and a terminal-recording tool (asciinema/ttyrec or similar) plus a human to review the recording; not attemptable in this environment (no QEMU, no display/recording tooling, no way to verify the result looks right). Left unstarted rather than faked.

## Quality
- [x] `vm.stop(name, force=False)` always waited up to 10 s (40 × 0.25 s) for a graceful shutdown after sending `system_powerdown`, even when the `system_powerdown` QMP command itself raised `QMPError` (e.g.

## Follow-ups discovered (not started)
- [x] `qemu_key`/`parse_combo`'s `"-"`-separated combo syntax couldn't express a combo containing the literal `-` character (e.g.
- [x] `qemu_screenshot`/`qemu_wait_screen` both wrote to a fixed per-VM filename (`shot.ppm`/`wait_screen.ppm`) in the VM's workdir
## Quality
- [x] `qemu_snapshot_save`/`qemu_snapshot_load` always reported success regardless of whether the snapshot actually happened

## Quality
- [x] `qemu_wait_screen`'s `poll_interval_s` had no validation

## Follow-ups discovered (not started)
- [ ] `qemu_qmp`'s raw escape hatch also reaches `human-monitor-command` (and any other QMP command whose semantics are "returns 200 with a string, real errors are inside the string") — unlike snapshot save/load, `qemu_qmp` already returns the full JSON result verbatim to the caller, so this isn't the same silent-success bug, just worth noting the same QEMU quirk applies there too if a future wrapper tool is built around it.
- [x] `find_qemu`'s Windows fallback (`_WINDOWS_QEMU_DIRS` / `QEMU_DIR`) only checked `qemu-system-{arch}.exe` directly under those directories

## Quality
- [x] `qemu_type`'s `delay_ms` had no lower-bound validation

## Follow-ups discovered (not started)
- [x] `qemu_wait_serial`'s inner poll loop used a hardcoded `time.sleep(0.25)` with no way to tune it, unlike `qemu_wait_screen`'s `poll_interval_s`
- [ ] Checked `qemu_mouse`'s `button` validation while looking at `delay_ms` above: `mousemod.click_events` already rejects an unknown button with a clear `ValueError` before any QMP call, so no fix needed there — noting it here only so a future pass doesn't re-check the same thing.
- [x] `serial.py`'s `SerialConsole.send()` reconnect-after-drop path (the existing `except OSError: ...
- [x] `qemu_list`'s per-VM uptime is computed from `VM.started_at`
- [x] `vm.boot()` calls `_free_port()` twice in a row (QMP port, then serial chardev port)

## Features
- [x] `qemu_snapshot_list` tool wrapping HMP `info snapshots`
- [x] `qemu_snapshot_delete` tool wrapping HMP `delvm <tag>`

## Quality
- [x] `.github/workflows/ci.yml`'s matrix only covers `ubuntu-latest`/`windows-latest`
- [x] No `.github/dependabot.yml`

## Quality
- [x] `tests/smoke_test.py`'s own docstring claimed it "exercises every tool," but of the 14 registered tools it only ever called 9

## Quality
- [x] `vm.boot()` opened `qemu_log` for writing and passed it as `Popen`'s `stdout`, but on the success path (the common case

## Quality
- [x] GitHub Actions in `ci.yml`/`publish.yml` were pinned to versions Dependabot had already flagged as outdated (`actions/checkout@v4`, `actions/setup-python@v5`, `actions/upload-artifact@v4`,…
- [x] `pyproject.toml` declares `requires-python = ">=3.10"` but `ci.yml` only ever ran the test job against Python 3.12

## Follow-ups discovered (not started)
- [x] Add a `qemu_version` MCP tool (or fold it into `qemu_boot`'s confirmation message) that runs `qemu-system-<arch> --version` via `find_qemu(arch)` and returns QEMU's own version string, without booting a VM.
- [x] `tests/smoke_test.py` never exercised `qemu_snapshot_delete` even though every other registered tool had a call site in it (noticed while AST-scanning for the `qemu_version` item just above).
- [x] `pyproject.toml`'s `classifiers` list has no `Programming Language :: Python :: 3.1x` trove classifiers (only the generic `Programming Language :: Python :: 3`) despite `requires-python = ">=3.10"` now being verified…
- [x] `qemu_boot`'s `extra_args` is documented as passed to QEMU "verbatim", but nothing stopped it from containing a flag that collides with one `vm.boot()` already sets unconditionally (`-name`, `-m`, `-display none`,…
- [x] Add a `CHANGELOG.md` (Keep a Changelog format) now that the "Distribution" section has a real PyPI publish workflow wired up.

## Quality
- [x] `_check_extra_args_conflicts()` in `vm.py` treated `-drive`, `-chardev`, and `-serial` the same way it treats single-instance flags like `-m`/`-M`: any occurrence of the bare flag token in `extra_args` was rejected as a…
  - [x] Follow-up: the `-chardev`/`-serial` half of the original note is now fixed too
- [x] `qemu_boot` has no first-class way to set CPU count (`-smp`)
- [x] `qemu_boot` always runs QEMU under TCG (software emulation) with no way to opt into hardware acceleration (`-accel kvm` on Linux, `-accel hvf` on macOS, `-accel whpx` on Windows) even when the host supports it
- [x] The README's "Non-x86 archs" section shows `qemu_boot(..., arch="aarch64", machine="virt")` as the way to boot aarch64/riscv64 kernels, but QEMU's aarch64 "virt" board has no default video/VGA device
- [x] `pyproject.toml`'s `version` and `src/qemu_mcp/__init__.py`'s `__version__` were two independent hardcoded `"0.1.0"` strings with nothing checking they agree

## Features
- [x] `qemu_boot` had no first-class way to set the emulated CPU model (`-cpu`), unlike the similarly QEMU-native `machine`/`smp`/`accel` params it already exposes

## Quality
- [x] `qemu_screenshot` sends `screendump` then polls up to 1s for the target `.ppm` file to become non-empty, but never checked whether the VM was still running once that poll loop gave up

## Follow-ups discovered (not started)
- [x] `qemu_wait_screen`'s stability tracker could be fed several consecutive *empty* frame hashes while the VM is dying mid-poll (same screendump-vs-file-write race as the `qemu_screenshot` fix above) and report `SETTLED`…
- [x] README's documented `pytest` command (the "Tests" section) omits `tests/test_version.py`, which `.github/workflows/ci.yml` has run since it was added

## Quality
- [x] `qemu_serial`'s `tail_lines` param (default 50, user-controllable) had no validation and was passed straight into `vm.tail(text, lines)`, which does `text.splitlines()[-lines:]`.

## Follow-ups discovered (not started)
- [x] No lock protects the global `_vms: dict[str, VM]` registry in `vm.py` from concurrent access
- [x] No CodeQL or dependency-vulnerability scanning workflow (e.g.
- [x] `qemu_qmp`'s `arguments: dict[str, Any] | None` is passed to `vm.qmp.command(command, **(arguments or {}))`
- [x] `qemu_stop`'s graceful-shutdown wait (`for _ in range(40): ...
- [x] `test_stdio_handshake.py`'s tool-list assertion was `EXPECTED_TOOLS <= names` (subset), not `==`
- [x] `qemu_boot`'s `arch` param (and `qemu_version`'s) was passed straight to `find_qemu(arch)`, which builds `f"qemu-system-{arch}"` and does a `shutil.which()` lookup

## Quality
- [x] `qemu_wait_serial`/`qemu_wait_screen` both used `while time.monotonic() < deadline: ...` with `deadline = time.monotonic() + timeout_s`

## Follow-ups discovered (not started)
- [x] `QMPClient.command()` (`qmp.py`) has no per-VM lock around the send+read round trip, and QMP has no request-id correlation
- [x] `vm.stop()` could close `vm.qmp`/`vm.serial_console` and `shutil.rmtree(vm.workdir)` while another thread was mid-poll inside `qemu_wait_screen`/`qemu_wait_serial`/a slow `qemu_screenshot` against the same VM
- [x] `qemu_qmp` (the raw QMP escape-hatch tool) had zero unit-test coverage run by CI
- [x] `VM.serial_text()` (`vm.py`) does a full `f.read()` + decode of `serial.log` on every call, and `qemu_wait_serial`'s poll loop called it once per `poll_interval_s` (default 0.25s) for up to `timeout_s`

## Follow-ups discovered (not started)
- [x] `_windows_search_dirs()`'s docstring in `vm.py` contains a raw `\q` inside a plain (non-raw) triple-quoted string (`` `...\qemu\qemu-system-x86_64.exe` ``), which Python warns about as an invalid escape sequence…

## Quality
- [x] `QMPClient.close()` (`qmp.py`) and `SerialConsole.close()` (`serial.py`) mutated/closed their socket without holding the same lock `command()`/`send()` use

## Quality
- [x] `qemu_wait_serial(text="")` reported `FOUND` on its very first poll regardless of the VM's actual serial output

## Follow-ups discovered (not started)
- [x] `vm.version()` (`vm.py`) ran `subprocess.run([qemu, "--version"], ..., timeout=10, check=False)` with no `except` around it
- [x] `vm.stop()`'s kill-timeout branch (`vm.proc.wait(timeout=kill_timeout_s)` raising `subprocess.TimeoutExpired`) called `vm.proc.kill()` but never followed it with a `proc.wait()` to reap the now-dead process
- [x] `SerialConsole.send()`'s reconnect-after-drop path (`serial.py`) leaked the freshly-opened socket on a double failure: if the initial `sendall` failed, `self._sock` was closed and cleared, then `_connect()` opened a…
- [x] `qemu_serial_send` and the raw `qemu_qmp` escape hatch never held `vm.in_use()` while their call was in flight, unlike `qemu_wait_serial`/`qemu_wait_screen`/`qemu_screenshot`

## Follow-ups discovered (not started)
- [x] README's documented `pytest` command (the "Tests" section, line ~204) omits `tests/test_tool_hints.py`, which `.github/workflows/ci.yml` already runs (and lists before `test_version.py`)

## Quality
- [x] Package shipped no PEP 561 `py.typed` marker, even though `mypy --strict src` has been a CI gate on this project's own source for most of this backlog's history

## Quality
- [x] `QMPClient.close()`/`SerialConsole.close()`'s own comments (added when the lock around `close()` was introduced) claimed `qemu_qmp`/`qemu_serial_send` were "the one qemu_* tool that doesn't mark itself in_use()"

## Follow-ups discovered (not started)
- [x] `reap_dead()` (`vm.py`, called from `qemu_list` and the top of `boot()`) closed an exited VM's `qmp`/`serial_console` and `rmtree`d its workdir with **no** wait on `_in_use` at all
- [ ] `server.py` has grown to ~26KB (18 `@mcp.tool()` functions plus shared helpers like `_hmp_result`) in one file - still navigable today, but worth watching; if more tools land, consider splitting tool groups (boot/lifecycle, input, display/serial, snapshot) into separate modules that `server.py` just registers, rather than letting one file become the de facto index of every capability. Not urgent, noted for whoever picks up the next feature-sized item.
- [x] `qemu_boot`'s `hostfwd` host port had no upper-bound check
- [x] No `CONTRIBUTING.md`
- [ ] `vm.py` (~23KB) is now the largest module by a wide margin - registry locking (`_vms_lock`/`_booting`/`_in_use`), port allocation/retry, the `VM` dataclass, `boot()`/`stop()`, and the `extra_args` conflict-checking logic are all in one file. Same "not urgent, worth watching" shape as the `server.py` note above - if a future item touches concurrency or boot-arg validation again, consider whether splitting registry/concurrency bookkeeping out from command-line-building would make either half easier to review in isolation.
- [x] `qemu_boot`'s `kernel`/`initrd`/`cdrom`/`disk` params

## Quality
- [x] `SerialConsole.send()`'s reconnect-after-drop path (`serial.py`) closed the dead socket (`self._sock.close()`) with no `try`/`except` around it, unlike every other socket-close call in this file (its own `close()`…

## Quality
- [x] `screen.py`'s `hash_file()` (SHA-256 of a screendump PPM) was dead production code

- [x] `CHANGELOG.md`'s `### Fixed` list had gone stale

## Features (not started)
- [x] `qemu_mouse`'s `button` only accepted `left`/`right`/`middle` (`mousemod._BUTTONS`)
- [x] `qemu_boot`'s `smp` param only sets a flat vCPU count (`-smp <n>`)
- [x] No dedicated way to reach a guest service (SSH, a web server under test) from the host
- [x] `.github/workflows/ci.yml` only runs on `ubuntu-latest`/`windows-latest` (this note's own premise)
- [x] `keys.py`'s `_NAMED` table had no entry for the Linux "Magic SysRq" key, which is exactly the kind of key an OS-dev/kernel-test guest would want to send (`alt-sysrq-<letter>` to dump kernel state, force a crash dump, or…

## Features (not started)
- [x] No way to create a fresh disk image for `qemu_boot`'s `disk` param
- [x] `qemu_boot`'s `hostfwd` host port has no pre-flight collision check
- [x] No way to swap a running VM's inserted CD-ROM/disk media without a full `qemu_stop`+`qemu_boot` cycle
- [x] `qemu_list`/the `VM` dataclass don't surface the `hostfwd` rule (if any) a running VM was booted with, unlike `arch`/`machine`, which were added to `qemu_list`'s output for exactly this reason by an earlier backlog…
- [x] `qemu_boot`'s `append`/`initrd` params have no validation requiring `kernel` to also be given

## Quality
- [x] `tests/smoke_test.py` (the real-QEMU end-to-end script, as opposed to the mocked unit tests) exercised every tool *except* the two most recently added ones, `qemu_disk_create` and `qemu_change_media`

## Quality
- [x] `qemu_type`/`qemu_key`/`qemu_mouse`/`qemu_snapshot_save`/`qemu_snapshot_load`/`qemu_snapshot_delete`/`qemu_snapshot_list` never held `vm.in_use()` while their QMP call was in flight

## Features
- [x] No dedicated way to pause/resume a VM's execution

## Follow-ups discovered (not started)
- [x] `qemu_qmp`'s docstring example list ("query-status, system_reset, memsave, device_add") could now mention `qemu_pause`/`qemu_resume` exist as dedicated wrappers for `stop`/`cont` specifically, the way…
- [x] No dedicated way to read whether a VM is currently paused or running without going through the raw `qemu_qmp(name, "query-status")` escape hatch

## Features
- [x] No way for an agent to discover valid `qemu_boot` `machine`/`cpu` values without a shell

## Follow-ups discovered (not started)
- [x] `vm.py`'s `_DISK_SIZE_RE` (`^[0-9]+(\.[0-9]+)?[kKMGTPE]?$`) accepted `k`/`K` case-insensitively but only uppercase `M`/`G`/`T`/`P`/`E`
- [x] `qemu_boot`'s `hostfwd` only accepted a single forwarding rule (`_HOSTFWD_RE`/`boot()` built exactly one `-netdev user,...,hostfwd=<value>`), but QEMU's `-netdev user` accepts `hostfwd=` repeated multiple times on one…

## Quality
- [x] `qemu_disk_create`'s `size` regex (`_DISK_SIZE_RE`) matched the number-plus-unit grammar but never checked the number itself was positive, so `size="0"`/`"0G"`/`"0.00K"` passed validation and would have reached…

## Audit
- Before finding the zero-size gap above, reread `server.py`/`vm.py`/`qmp.py`/`screen.py`/`serial.py`/`mouse.py`/`keys.py` end to end looking for one more real, finishable item.

## Quality
- [x] `qemu_qmp`'s `arguments` dict, forwarded as `vm.qmp.command(command, **(arguments or {}))`, crashed with a raw, uncaught `TypeError: command() got multiple values for argument 'name'` whenever `arguments` contained a…

## Quality
- [x] `qemu_boot`'s multi-rule `hostfwd` (`hostfwd="tcp::2222-:22,tcp::8080-:80"`) had no cross-rule duplicate-port check

## Quality
- [x] `qemu_screenshot`/`qemu_wait_screen` both poll a freshly-issued screendump's `.ppm` file for up to 1s (20 x 0.05s) waiting for QEMU to finish writing it, since QMP's `screendump` command returns before that write is…

## Audit (2026-11-18)
- Re-read `server.py`, `vm.py`, `qmp.py`, `serial.py`, `screen.py`, `mouse.py`, `keys.py`, `snapshot.py` end to end plus every unchecked backlog item, looking for one more real, finishable slice.

## Features (not started)
- [x] `qemu_boot` has no `no_reboot`/`no_shutdown` params for QEMU's `-no-reboot`/`-no-shutdown` flags
- [x] No way for an agent to see the exact QEMU command line or QEMU's own stdout/stderr log for a booted VM

## Quality
- [x] No `SECURITY.md`

## Follow-ups discovered (not started)
- [x] `QMPClient._read_msg()` (`qmp.py`) called `json.loads(line)` with no `try`/`except` around it

## Follow-ups discovered (not started)
- [ ] `tests/test_vm.py` has grown to ~3400 lines (by far the largest file in the repo, source included) covering boot/stop/concurrency/hostfwd/disk-create/screenshot/etc. all in one module - same "not urgent, worth watching" shape as the `server.py`/`vm.py` size notes above, just on the test side. If it keeps growing, consider splitting by feature area (e.g. `test_boot.py`, `test_concurrency.py`, `test_hostfwd.py`) the way every other module already has its own dedicated test file, rather than letting this one file become unnavigable. Not urgent, noted for whoever next adds a sizeable chunk of `vm.py` test coverage.

## Quality
- [x] `qemu_wait_serial`'s per-VM reading cursor (`VM.serial_mark`, "only see output after the last match") was read then written back with no lock guarding it, unlike every other piece of shared VM state this backlog has…
- [x] `_HOSTFWD_RE`'s `hostaddr` group (`[\w.]*`) can't express an IPv6 host address (which needs `:` and usually brackets, e.g.

## Audit (2026-11-25)
- Reread `server.py`/`vm.py`/`qmp.py`/`serial.py`/`screen.py`/`mouse.py`/`keys.py`/`snapshot.py` end to end, cross-checked `README.md`'s tools table and pytest command, `.github/workflows/ci.yml`'s test list,…

## Quality
- [x] `tests/smoke_test.py`'s own docstring claims it "exercises every tool", but `qemu_machines`, `qemu_cpu_models`, and `qemu_inspect`

## Follow-ups discovered (not started)
- [x] `pyproject.toml`'s classifiers/CI matrix stopped at Python 3.13 (`ci.yml`'s `python-version` list).

## Quality
- [x] `parse_hostfwd`'s `_HOSTFWD_RE` validated the host port against 0-65535 (an earlier fix in this backlog) but never applied the same check to the guest port on the other side of the `-`

## Quality
- [x] `keys.py`'s `_split_combo` (the `qemu_key` combo parser) silently dropped a stray leading or trailing `-` instead of raising

## Audit (2026-12-01)
- [x] No way to resize a disk after `qemu_disk_create` made it

## Audit (2026-12-02)
- [x] `qemu_disk_resize` (added in the previous audit entry above) validated `path`/`size` before running `qemu-img resize`, but never checked whether `path` was the disk of a currently *running* VM

## Audit (2026-12-03)
- [x] `qemu_disk_resize`'s running-VM check (added in the previous audit entry above) only looked at `vm._vms` via `list_vms()`, which doesn't register a VM until `boot()`'s QMP handshake finishes

## Audit (2026-12-04)
- Re-read `server.py`, `vm.py`, `qmp.py`, `serial.py`, `screen.py`, `mouse.py`, `keys.py`, `snapshot.py` end to end plus every unchecked backlog item below this point, looking for one more real, finishable slice (same…

## Features (not started)
- [x] `qemu_boot`'s `hostfwd` host port is a literal the caller must pick, unlike the QMP/serial ports `vm.boot()` already allocates itself via `_free_port()`
- [x] No VNC display option
- [x] `qemu_boot` has no safety net for a VM an agent boots and then simply never calls `qemu_stop` on

## Quality
- [x] No MCP resources (`@mcp.resource()`), only tools
- [ ] No QEMU Guest Agent (QGA) integration - every way to interact with *inside* the guest today is either `qemu_serial_send`/`qemu_wait_serial` (fragile shell-prompt scraping over the serial console `serial.py` already wires up) or QMP commands that only see the guest from the outside (`qemu_screenshot`, `qemu_key`/`qemu_mouse` input injection). QEMU's guest agent protocol - a *separate* virtio-serial/isa channel from the one this project already uses for the console, requiring `qemu-ga` actually running inside the guest - supports `guest-exec`/`guest-exec-status`/`guest-file-open`/`guest-file-read`/`guest-file-write` over its own JSON-RPC-shaped wire protocol, giving a structured exit code/stdout/stderr for a guest command and real file copy in/out instead of scraping a TTY. This is feature-sized, not a slice: needs a new chardev (`-chardev socket,...` plus `-device virtio-serial-pci -device virtserialport,chardev=...,name=org.qemu.guest_agent.0`, confirm the exact device/channel-name convention against QEMU's own docs rather than from memory) and a small new client module mirroring `qmp.py`'s shape for the QGA wire protocol specifically (it's JSON but not QMP - no `qmp_capabilities` handshake, a different command/response shape). Flagging to scope, not sized to ship in one sitting.

## Audit (2026-12-14)
- [x] `screenshot_resource`'s "VM has exited" `ResourceError` message (`server.py`) built its text from an f-string concatenated with a *plain* string literal

## Follow-ups discovered (not started)
- [x] `screenshot://<vm-name>` MCP resource (the image-resource half of the "no MCP resources" item above, which only shipped `serial://<vm-name>`)

## Audit (2026-12-15)
- [x] `vm.stop()`'s final registry removal (`with _vms_lock: _vms.pop(name, None)`) had no check that the VM it had just finished stopping was still the one registered under `name`

## Audit (2026-12-16)
- [x] `qemu_wait_serial`'s `from_start=True` path could rewind its own "last match" cursor (`vm.serial_mark`) backward, breaking the "only see output after the last match" guarantee for whichever ordinary wait came next.

## Audit (2026-12-17)
- [x] `qemu_disk_resize`'s running-VM safety check (`vm._running_vm_using_disk`) only ever scanned a VM's boot-time command line (`VM.cmdline`'s `-drive` flags) for which disk it has open
## Quality
- [x] `BACKLOG.md` had grown to ~256KB of verbose per-entry verification prose across 18+ audit passes, making it expensive for every daily session to read in full just to find the handful of still-open items — confirmed directly: reading it start to finish this session, before picking today's item, used a large fraction of this run's own budget. Moved every finished entry's full text to a new `BACKLOG_ARCHIVE.md` (verbatim, same order, nothing lost) and replaced each one here with a short one-line title; the small number of genuinely unchecked/live items (the terminal-cast GIF, the `server.py`/`vm.py`/`tests/test_vm.py` size notes, the QGA-integration scope note, two "not a bug" notes) were left untouched since they're the only things a future session actually needs to act on. Also added a short note to this file's intro asking future entries to stay terse — `CHANGELOG.md` and each commit's own message already carry the verification detail, so restating it here on top of them is what let this file balloon in the first place. Docs-only change, no source touched. Verified: `python -m compileall src tests`, and the full non-QEMU pytest suite (the exact ten files CI runs) pass unchanged in a clean venv, since nothing under `src/`/`tests/` was touched; also diffed the archived text against the original file to confirm byte-for-byte preservation of every finished entry. Not verified: nothing QEMU-specific here — pure documentation reorganization, no runtime behavior changed.

## Audit (2026-12-19)
- Re-read `server.py`, `vm.py`, `qmp.py`, `serial.py`, `screen.py`, `mouse.py`, `keys.py`, `snapshot.py` end to end plus every unchecked item below this point; ran ruff/mypy --strict/the full non-QEMU pytest suite in a clean venv, all clean. No new source bug found.
- [x] `tests/smoke_test.py` never called the `serial://`/`screenshot://` MCP resource handlers, so a real boot never confirmed them end-to-end (only `tests/test_vm.py`'s mocks did) — now exercises both.

## Audit (2026-12-20)
- Re-read every module end to end plus every unchecked item below this point; ran ruff/mypy --strict/the full non-QEMU pytest suite (all 587 passing) plus a coverage run in a clean venv. No new source bug found, but coverage flagged `qmp.py` at only 81% (lowest of any module) — its connect-retry timeout and `command()`'s `QMPError`-on-`{"error":...}` path (the mechanism every `qemu_*` tool's error surfacing for a rejected QMP command depends on) had zero direct tests.
- [x] Added three `test_qmp.py` tests for that gap (connect timeout with nothing listening; `command()` raising with the error's `desc`; the no-`desc` dict-fallback branch) — `qmp.py` coverage now 90%.

## Audit (2026-12-21)
- Remaining unchecked items (GIF, `server.py`/`vm.py`/`tests/test_vm.py` size notes, QGA scope note) are all genuinely not completable in one session — not re-litigated, not touched.
- [x] `vm._run_qemu_flag()` (backs `qemu_version`/`qemu_machines`/`qemu_cpu_models`) hardcoded `timeout=10` on its `subprocess.run` with no override, unlike every other QEMU-adjacent timeout in this project (QMP connect/read, `qemu_stop`'s graceful/kill, wait-loop poll intervals). Added `timeout_s: float = 10.0` through `_run_qemu_flag`/`version`/`machines`/`cpu_models` and the three MCP tools, with the same `must be positive` `ValueError` validation used everywhere else.

## Audit (2026-12-22)
- Re-read every module end to end plus every unchecked item below this point (GIF, `server.py`/`vm.py`/`tests/test_vm.py` size notes, QGA scope note) - still genuinely not completable in one session, not touched. Ran ruff/mypy --strict/the full non-QEMU pytest suite plus a coverage run in a clean venv, all clean; no new source bug found.
- [x] Coverage flagged `server.py` at only 87% (lowest of any module). The biggest single gap: `qemu_boot`'s own confirmation-message formatting (the `-M`/`-smp`/`-accel`/`-cpu`/`hostfwd=`/`-no-reboot`/`-no-shutdown`/`auto-stops`/`VNC on` notes) had zero coverage from this suite - every `test_boot_*` test calls `vm.boot()` directly to check the QEMU command line, never `server.qemu_boot` itself, and `smoke_test.py` (which does call it) needs a real QEMU this environment doesn't have. Added two tests in `test_vm.py` that monkeypatch `vm.boot` to skip QEMU entirely and assert on the returned message's notes (all-present and all-absent cases); confirmed each assertion actually fails if its corresponding note is removed from `server.py` before reverting that check. Not a behavior fix - this was a test-coverage gap, not a found bug - and not a full fix for `server.py`'s 87%: most of its remaining gap is other `qemu_*` tool wrappers that also skip straight to a fake-QMP VM in existing tests, each its own similarly-sized slice for a future session.

## Audit (2026-12-23)
- Re-read every module end to end plus every unchecked item below this point (GIF, `server.py`/`vm.py`/`tests/test_vm.py` size notes, QGA scope note) - still genuinely not completable in one session, not touched. Ran ruff/mypy --strict/the full non-QEMU pytest suite plus a coverage run in a clean venv; no new source bug found, but coverage pointed at a real gap on `vm.py`'s own `boot()`.
- [x] `vm.boot()`'s argv-building for `machine` (the `-M` flag) and the `kernel`/`append`/`initrd` trio (`-kernel`/`-append`/`-initrd`) had zero test coverage of the actual command line it builds, unlike every sibling param (`smp`/`accel`/`cpu`/`hostfwd`/`vnc_display`/`no_reboot`/`no_shutdown`), each of which has its own `test_boot_passes_X_onto_the_qemu_command_line` pair. The existing `machine=`/`kernel=` tests either register a `VM` directly (bypassing `boot()`'s argv code entirely) or deliberately mock `find_qemu`/the file-existence check to fail *before* argv is built, so a broken `-M`/`-kernel`/`-append`/`-initrd` emission would have shipped silently. Added the missing four tests (`test_boot_passes_machine_onto_the_qemu_command_line`, `test_boot_omits_machine_flag_when_not_given`, `test_boot_passes_kernel_append_initrd_onto_the_qemu_command_line`, `test_boot_omits_kernel_append_initrd_flags_when_not_given`) using the same fake-qemu-script + `_RecordingQMPClient` pattern the sibling tests already use; confirmed each assertion fails if its corresponding `args +=`/`args.append` line is removed from `vm.py` before reverting that check. Not a behavior fix - this was a coverage gap on already-shipped, already-working flags, not a found bug. Verified: `python -m compileall src tests`, `ruff check`, `mypy --strict src/` all clean; full non-QEMU pytest suite (603 tests, up from 599) passes; `vm.py` coverage 96% -> 97%. Not verified: nothing QEMU-specific - no QEMU binary in this environment to actually boot a kernel/machine against.

## Audit (2026-12-24)
- Re-read every module end to end plus every unchecked item below this point (GIF, `server.py`/`vm.py`/`tests/test_vm.py` size notes, QGA scope note) - still genuinely not completable in one session, not touched. Ran ruff/mypy --strict/the full non-QEMU pytest suite plus a coverage run in a clean venv; all clean, no new source bug found. Coverage's uncovered-line list for `vm.py` pointed at line 1042 (`boot()`'s `"a VM named {name!r} is already running - stop it first"` RuntimeError) as unexercised.
- [x] Checking that line against the test suite found it had **no test anywhere**, despite being the very first guard `boot()` makes. The only existing coverage of booting a duplicate name was `test_boot_rejects_a_concurrent_boot_of_the_same_name` (the *concurrent*-boot race, a different branch two lines down) and `test_boot_reaps_a_stale_exited_vm_registered_under_the_same_name` (the opposite case, where the existing registration has already exited and gets reaped instead of rejected). The everyday sequential case - boot a name, then try to boot the same name again while the first VM is still running, no threads involved - had never been asserted on. Added `test_boot_rejects_rebooting_an_already_running_vm_of_the_same_name` in `tests/test_vm.py`, registering a fake VM with `_RunningFakeProc` (so `.running` is `True`) and asserting the second `boot()` call raises with that exact message, leaves the original registration/workdir untouched, and never marks the name in `_booting`. Confirmed the test fails (with the real unguarded code path's own `"QEMU exited immediately"` error instead) if the `stale.running` check is removed from `vm.py`, then reverted that check-removal before committing. Not a found bug - this is working, already-shipped behavior; the gap was purely in test coverage. Verified: `python -m compileall src tests`, `ruff check src tests`, `mypy --strict src/` all clean; full non-QEMU pytest suite (604 tests, up from 603) and the MCP stdio handshake test pass. Not verified: nothing QEMU-specific - no QEMU binary in this environment to boot a real duplicate-name VM against.

## Audit (2026-12-25)
- Re-read every module end to end plus every unchecked item below this point (GIF, `server.py`/`vm.py`/`tests/test_vm.py` size notes, QGA scope note) - still genuinely not completable in one session, not touched. Ran ruff/mypy --strict/the full non-QEMU pytest suite plus a coverage run in a clean venv; all clean, no new source bug found. Coverage's uncovered-line list for `vm.py` pointed at line 1248 (the `break` inside `stop()`'s graceful-shutdown poll loop) as unexercised.
- [x] Checking that line against the test suite found every existing `stop()` test's fake QEMU process either never exits on its own (`_QuitExitsProc`, used by every graceful-powerdown test, which only ever exercises the fallback-kill path after `system_powerdown` is sent) or has already exited before `stop()` is even called (`_FakeProc`'s default) - so the actual common case this whole code path exists for (`system_powerdown` reaches the guest, and the guest shuts itself down within `graceful_timeout_s`, no kill needed at all) had no test anywhere, and the poll loop's own early-exit `break` on `vm.running` turning `False` mid-wait was never covered. Added a `_GracefullyExitsProc` fake (reports running for N polls, then exits) and `test_stop_reports_acpi_powerdown_when_guest_shuts_down_gracefully` in `tests/test_vm.py`, asserting the outcome is `"ACPI powerdown"` (not a kill) and that `time.sleep` is called only as many times as needed before the loop notices the exit and stops polling. Confirmed the test fails (reporting `"ACPI ignored, killed"` instead) if the `break` is removed from `vm.py`'s poll loop, then reverted that removal before committing. Not a found bug - this is working, already-shipped behavior (the graceful-shutdown happy path other tests had always assumed worked); the gap was purely in test coverage. Verified: `python -m compileall src tests`, `ruff check src tests`, `mypy --strict src/` all clean; full non-QEMU pytest suite (605 tests, up from 604) and the MCP stdio handshake test pass; `vm.py` coverage line 1248 now covered. Not verified: nothing QEMU-specific - no QEMU binary in this environment to boot a real VM and send it a real ACPI powerdown.

## Audit (2026-12-26)
- Re-read every module end to end plus every unchecked item below this point (GIF, `server.py`/`vm.py`/`tests/test_vm.py` size notes, QGA scope note) - still genuinely not completable in one session, not touched. Ran ruff/mypy --strict/the full non-QEMU pytest suite plus a coverage run in a clean venv; all clean, no new source bug found. Coverage pointed at `qmp.py` as the lowest-covered module (89%), missing lines 46, 52-57, 93, 123-124.
- [x] `_read_msg()`'s `except (ConnectionResetError, ConnectionAbortedError)` branch - documented in its own comment as the Windows-specific case (QEMU closing its end reports as WinError 10053/10054, not a clean EOF) - and the adjacent catch-all `except OSError` branch had no test anywhere; every existing closed-connection test only ever triggered a real empty `recv()`. Added `test_read_msg_wraps_connection_reset_in_qmp_error` and `test_read_msg_wraps_a_generic_os_error_in_qmp_error` to `tests/test_qmp.py`, using a fake socket whose `recv()` raises the exception under test. Confirmed each test fails (wrong error message, since the other `except` clause still catches it with different wording) if its corresponding branch is removed from `qmp.py`, then reverted that removal before committing. Not a found bug - working, already-shipped behavior; the gap was purely in test coverage. Verified: `python -m compileall src tests`, `ruff check src tests`, `mypy --strict src/` all clean; full non-QEMU pytest suite (607 tests, up from 605) and the MCP stdio handshake test pass; `qmp.py` coverage 89% -> 95% (lines 46, 93, 123-124 - the `sock is None` guards and `close()`'s `OSError` swallow - remain uncovered, a smaller follow-up for a future session). Not verified: nothing QEMU-specific - no QEMU binary in this environment, and this module talks to QMP over a plain TCP socket with no QEMU involved either way.

## Audit (2026-12-27)
- Re-read every module end to end plus every unchecked item below this point (GIF, `server.py`/`vm.py`/`tests/test_vm.py` size notes, QGA scope note) - still genuinely not completable in one session, not touched. Also found the previous two days' commits (test_vm.py's ACPI-powerdown test, test_qmp.py's connection-reset/OSError tests) sitting on a detached `HEAD` in this container rather than on `main`; `git fetch origin main` confirmed `origin/main` already had both, so nothing was lost - just fast-forwarded this container's local `main` ref to match. Picked up the exact follow-up the 2026-12-26 entry above flagged: `qmp.py` lines 46, 93, 123-124 (the two `self.sock is None` guards in `_read_msg()`/`command()`, and `close()`'s `except OSError: pass` around `sock.close()`) still had no test.
- [x] Added `test_read_msg_raises_qmp_error_when_sock_is_already_none`, `test_command_raises_qmp_error_when_sock_is_already_none`, and `test_close_swallows_an_os_error_from_the_socket_itself` to `tests/test_qmp.py`. Confirmed each fails against the unguarded code (an `AttributeError`/raw `OSError` instead of the clean `QMPError`/silent no-op) by removing its corresponding guard, then reverted each removal before committing. Not a found bug - working, already-shipped behavior; the gap was purely in test coverage. Verified: `python -m compileall src tests`, `ruff check src tests`, `mypy --strict src/` all clean; full non-QEMU pytest suite (610 tests, up from 607) and the MCP stdio handshake test pass; `qmp.py` coverage 95% -> 100%. Not verified: nothing QEMU-specific - this module talks to QMP over a plain TCP socket, no QEMU binary involved either way.

## Audit (2026-12-28)
- Re-read every module end to end plus every unchecked item below this point (GIF, `server.py`/`vm.py`/`tests/test_vm.py` size notes, QGA scope note) - still genuinely not completable in one session, not touched. Ran ruff/mypy --strict/the full non-QEMU pytest suite plus a coverage run in a clean venv; all clean, no new source bug found. `qmp.py` is now at 100% (the previous audit's fix); `server.py` is the lowest-covered module (92%), and its three one-line delegations `qemu_version`/`qemu_machines`/`qemu_cpu_models` -> `vm.version`/`vm.machines`/`vm.cpu_models` (lines 764, 777, 789) had zero test coverage at the server layer: `vm.version`/`vm.machines`/`vm.cpu_models` themselves are thoroughly tested directly in `test_vm.py`, but nothing called the `server.qemu_version`/`qemu_machines`/`qemu_cpu_models` wrapper functions outside of `smoke_test.py` (real QEMU only, not run in this environment), so a swapped/dropped argument in the delegation (e.g. `vmmod.machines(timeout_s, arch)` instead of `vmmod.machines(arch, timeout_s)`) would have shipped silently.
- [x] Added `test_qemu_version_delegates_to_vm_version_with_arch_and_timeout_s`, `test_qemu_machines_delegates_to_vm_machines_with_arch_and_timeout_s`, and `test_qemu_cpu_models_delegates_to_vm_cpu_models_with_arch_and_timeout_s` to `tests/test_vm.py`, each monkeypatching the corresponding `vm.*` function to record its call args and asserting `server.qemu_*` forwards `arch`/`timeout_s` correctly and returns the result unchanged. Confirmed each test fails (arg mismatch) if its delegation line in `server.py` is mutated (timeout_s dropped, or arch/timeout_s swapped), then reverted each mutation before committing. Not a found bug - working, already-shipped behavior; the gap was purely in test coverage. Verified: `python -m compileall src tests`, `ruff check src tests`, `mypy --strict src/` all clean; full non-QEMU pytest suite (613 tests, up from 610) and the MCP stdio handshake test pass; `server.py` coverage 92% -> 93% (lines 64-69 remain "uncovered" only because they're exercised by `test_stdio_handshake.py`'s `test_instructive_errors_reach_the_agent` in a separate subprocess that coverage can't see into - genuinely tested, not a real gap). Not verified: nothing QEMU-specific - `qemu_version`/`qemu_machines`/`qemu_cpu_models`'s actual subprocess call to a real `qemu-system-*` binary is `vm.version`/`vm.machines`/`vm.cpu_models`'s own already-tested job; no QEMU binary in this environment either way.

## Audit (2026-12-29)
- Re-read every module end to end plus every unchecked item below this point (GIF, `server.py`/`vm.py`/`tests/test_vm.py` size notes, QGA scope note) - still genuinely not completable in one session, not touched. Ran ruff/mypy --strict/the full non-QEMU pytest suite plus a coverage run in a clean venv; all clean, no new source bug found. Coverage's module list pointed at `serial.py` as the only module below 100% besides `server.py`/`vm.py` (96%, missing lines 108-109).
- [x] Those lines are `SerialConsole.close()`'s `except OSError: pass` around `self._sock.close()` - the exact same "a socket can raise on close() itself" guard that `qmp.py`'s `QMPClient.close()` has (fixed on 2026-12-27) and that `SerialConsole.send()`'s own reconnect-after-drop path already has a test for (`test_send_closes_the_reconnected_socket_when_the_resend_also_fails`) - but the public `close()` method's own guard had never been exercised. Added `test_close_swallows_an_os_error_from_the_socket_itself` to `tests/test_serial.py`, reusing the existing `_FakeSocket(close_fails=True)` helper, asserting `close()` doesn't raise and clears `console._sock`. Confirmed the test fails with a raw `OSError` if the `try`/`except OSError: pass` is removed from `serial.py`'s `close()`, then reverted that removal before committing. Not a found bug - working, already-shipped behavior; the gap was purely in test coverage. Verified: `python -m compileall src tests`, `ruff check src tests`, `mypy --strict src/` all clean; full non-QEMU pytest suite (614 tests, up from 613) and the MCP stdio handshake test pass; `serial.py` coverage 96% -> 100%. Not verified: nothing QEMU-specific - this module talks to a plain TCP socket, no QEMU binary involved either way.

## Audit (2026-12-30)
- Re-read every module end to end plus every unchecked item below this point (GIF, `server.py`/`vm.py`/`tests/test_vm.py` size notes, QGA scope note) - still genuinely not completable in one session, not touched. Ran ruff/mypy --strict/the full non-QEMU pytest suite plus a coverage run in a clean venv; all clean, no new source bug found. Coverage's module list pointed at `server.py` as the lowest-covered module (93%, 23 missing lines); three of those lines (336-337, 751-752, 999-1000) turned out to be the exact same `except OSError: pass` tempfile-cleanup guard, duplicated across `qemu_screenshot`, `qemu_wait_screen`, and the `screenshot://{name}` resource handler - each one's `finally` block tolerates `os.remove(ppm)` failing because the file may already be gone (a racing `qemu_stop`'s bounded wait, or similar), but none of the three guards had ever been exercised; every existing test for these three only covers the case where `os.remove` succeeds.
- [x] Added `test_qemu_screenshot_tolerates_cleanup_failure_on_the_tempfile`, `test_qemu_wait_screen_tolerates_cleanup_failure_on_the_tempfile`, and `test_screenshot_resource_tolerates_cleanup_failure_on_the_tempfile` to `tests/test_vm.py`, each monkeypatching `server.os.remove` to raise `OSError` and asserting the tool still returns its normal successful result instead of propagating the error. Confirmed all three fail (the `OSError` escapes uncaught) if their corresponding `try`/`except OSError: pass` wrapper is stripped out in `server.py`, then reverted that change before committing. Not a found bug - working, already-shipped behavior; the gap was purely in test coverage. Verified: `python -m compileall src tests`, `ruff check src tests`, `mypy --strict src/` all clean; full non-QEMU pytest suite (617 tests, up from 614) and the MCP stdio handshake test pass; `server.py` coverage 93% -> 95%. Not verified: nothing QEMU-specific - these are pure tempfile-cleanup paths with a faked QMP/process, no QEMU binary involved either way.

## Audit (2026-12-31)
- Re-read every module end to end plus every unchecked item below this point (GIF, `server.py`/`vm.py`/`tests/test_vm.py` size notes, QGA scope note) - still genuinely not completable in one session, not touched. Ran ruff/mypy --strict/the full non-QEMU pytest suite plus a coverage run in a clean venv; all clean, no new source bug found. Coverage's module list pointed at `server.py` as the lowest-covered module (95%, 17 missing lines); two of those (811, 837) were the exact same "one-line delegation to `vm.*` with zero server-layer coverage" gap fixed for `qemu_version`/`qemu_machines`/`qemu_cpu_models` on 2026-12-28 - `qemu_disk_create`/`qemu_disk_resize`'s `vmmod.disk_create(path, size, format)`/`vmmod.disk_resize(path, size, shrink)` delegations had no test anywhere outside `smoke_test.py` (real QEMU only), even though `vm.disk_create`/`vm.disk_resize` themselves are thoroughly covered by direct calls in `test_vm.py`. A swapped or dropped argument in either delegation line would have shipped silently.
- [x] Added `test_qemu_disk_create_delegates_to_vm_disk_create_with_path_size_format` and `test_qemu_disk_resize_delegates_to_vm_disk_resize_with_path_size_shrink` to `tests/test_vm.py`, each monkeypatching the corresponding `vm.disk_create`/`vm.disk_resize` to record its call args and asserting `server.qemu_disk_create`/`qemu_disk_resize` forward `path`/`size`/`format` (resp. `path`/`size`/`shrink`) correctly and return the result unchanged. Confirmed both tests fail (arg mismatch) if their delegation line in `server.py` is mutated (args reordered), then reverted each mutation before committing. Not a found bug - working, already-shipped behavior; the gap was purely in test coverage. Verified: `python -m compileall src tests`, `ruff check src tests`, `mypy --strict src/` all clean; full non-QEMU pytest suite (619 tests, up from 617) and the MCP stdio handshake test pass; `server.py` coverage 95% -> 96%. Not verified: nothing QEMU-specific - `qemu_disk_create`/`qemu_disk_resize`'s actual `qemu-img` subprocess call is `vm.disk_create`/`vm.disk_resize`'s own already-tested job; no QEMU binary in this environment either way. Remaining `server.py` gaps worth a future pass: lines 554-555 (`qemu_change_media`'s `os.path.realpath` OSError fallback, untested), 574 (`qemu_serial`'s "no serial output yet" message), 688 (`qemu_wait_serial`'s "VM EXITED" branch - its `qemu_wait_screen` counterpart was covered on 2026-12-24, this one never was), and 742 (`qemu_wait_screen`'s normal "TIMEOUT" return - every existing test either settles or exits first).

## Audit (2027-01-01)
- Re-read `server.py`/`vm.py`/`qmp.py`/`serial.py`/`screen.py`/`mouse.py`/`keys.py`/`snapshot.py` end to end plus every unchecked item below this point (GIF, `server.py`/`vm.py`/`tests/test_vm.py` size notes, QGA scope note) - still genuinely not completable in one session, not touched. Picked up the first of the previous audit's four named `server.py` gaps.
- [x] `qemu_wait_serial`'s `if not vm.running: return "VM EXITED\n" + ...` branch (`server.py` line ~688) had zero test coverage - every existing `qemu_wait_serial` test's fake proc either stays running for the whole call (`_RunningFakeProc`) or has already exited before the call even starts (`_FakeProc`'s default), so the guest-dies-mid-wait case (the needle never appears, and the VM exits while the loop is still polling) had never been exercised, unlike its `qemu_wait_screen` counterpart (covered 2026-12-24). Added `test_qemu_wait_serial_reports_exited_when_vm_exits_before_the_text_appears` to `tests/test_vm.py`, reusing the existing `_GracefullyExitsProc` fake (reports running for N polls, then exits) with `polls_before_exit=1` - 1, not 0, because `qemu_wait_serial` calls `vmmod.get_vm(name)`, which itself checks `vm.running` and raises before the wait loop even starts, so the VM must still be running at call entry and only exit once the loop's own check runs. Confirmed the test fails (falls through to `TIMEOUT` instead) if the `if not vm.running` branch is removed from `server.py`, then reverted that removal before committing. Not a found bug - working, already-shipped behavior; the gap was purely in test coverage. Verified: `python -m compileall src tests`, `ruff check src tests`, `mypy --strict src/` all clean; full non-QEMU pytest suite (620 tests, up from 619) passes. Remaining named `server.py` gaps from the previous audit, still open: lines 554-555 (`qemu_change_media`'s `os.path.realpath` OSError fallback), 574 (`qemu_serial`'s "no serial output yet" message), 742 (`qemu_wait_screen`'s normal "TIMEOUT" return). Not verified: nothing QEMU-specific - `vm.running`'s own `proc.poll() is None` check and the serial-log file reads involved are pure Python/filesystem, no QEMU binary involved either way.
