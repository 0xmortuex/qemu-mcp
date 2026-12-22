# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
This project has not yet made a versioned release, so everything so far is
listed under [Unreleased]; see `BACKLOG_ARCHIVE.md` (or `BACKLOG.md` for
anything still open) for verification detail (what was tested, what still
needs a real QEMU boot) behind each entry.

## [Unreleased]

### Added
- `qemu_boot`, `qemu_stop`, `qemu_list`, `qemu_qmp` — boot, stop, list, and
  send raw QMP commands to named VMs.
- `qemu_key` / `qemu_type` — send key combos and type strings into a guest.
- `qemu_screenshot` / `qemu_serial` / `qemu_wait_serial` — capture the
  display and read/wait on the serial console log.
- `machine` parameter on `qemu_boot`, for non-x86 targets that need
  `-M virt` (aarch64, riscv64).
- `qemu_mouse` — absolute pointer move and click via QMP `input-send-event`.
- `qemu_snapshot_save` / `qemu_snapshot_load` — qcow2 VM snapshots via HMP
  `savevm`/`loadvm`, with disk format auto-detected instead of assuming raw.
- `qemu_wait_screen` — poll screendumps until the framebuffer stops
  changing, for boot-settled detection on VGA-only guests.
- `qemu_serial_send` — write to a guest's serial console over a
  bidirectional chardev socket (the serial log file is still kept).
- `qemu_snapshot_list` / `qemu_snapshot_delete` — list and remove qcow2
  snapshot tags via HMP `info snapshots` / `delvm`.
- `qemu_version` — report the installed QEMU's `--version` for a given
  arch, without booting a VM.
- `arch` and `machine` shown per-VM in `qemu_list` output.
- `hostfwd` (if set at boot) shown per-VM in `qemu_list` output.
- Overridable QMP connect/read timeouts (`qmp_connect_timeout_s`,
  `qmp_read_timeout_s`) on `qemu_boot`.
- `poll_interval_s` parameter on `qemu_wait_serial` (already present on
  `qemu_wait_screen`).
- A `"--"` escape in `qemu_key` combo syntax to send a literal `-`.
- `accel` parameter on `qemu_boot`, to opt into hardware acceleration
  (`-accel kvm`/`hvf`/`whpx`, with a `:tcg` fallback) instead of the
  software-only TCG default.
- `cpu` parameter on `qemu_boot`, to select or customize the emulated CPU
  model (`-cpu qemu64,+avx`/`max`/`host`...) instead of QEMU's per-arch
  default.
- `graceful_timeout_s` / `kill_timeout_s` parameters on `qemu_stop`, to
  override the previously-hardcoded ~10s ACPI-shutdown wait and 3s
  post-`quit` process-exit wait.
- MCP tool annotations on every tool: `readOnlyHint`, `destructiveHint`,
  `idempotentHint` and `openWorldHint`, all stated explicitly, so clients
  can tell which calls to confirm with the user. `tests/test_tool_hints.py`
  pins every value.
- `smp_cores` / `smp_threads` / `smp_sockets` / `smp_maxcpus` parameters on
  `qemu_boot`, combined onto the same `-smp` flag as `smp` (e.g.
  `-smp 8,cores=4,threads=2,sockets=1`), for shaping a guest's CPU topology
  rather than just its total vCPU count.
- `hostfwd` parameter on `qemu_boot` (e.g. `"tcp::2222-:22"`), a convenience
  that builds the `-netdev user,id=net0,hostfwd=...` / `-device
  e1000,netdev=net0` pair for reaching a guest service (SSH, a web server
  under test) from the host, instead of needing QEMU's own NIC/chipset flags.
- `qemu_mouse`'s `button` now also accepts `wheel-up`/`wheel-down`/
  `wheel-left`/`wheel-right` (scroll a widget under the pointer) and
  `side`/`extra` (a 5-button mouse's extra buttons), not just
  `left`/`right`/`middle`.
- `qemu_key` now accepts `sysrq` as a key name, to send the Linux Magic
  SysRq key (e.g. `alt-sysrq-s`/`alt-sysrq-c` to sync disks or force a
  crash dump on a guest kernel built with `CONFIG_MAGIC_SYSRQ`).
- `qemu_disk_create` — create a fresh disk image via `qemu-img create`
  (`format` `"qcow2"`/`"raw"`, `size` like `"10G"`/`"512M"`), ready for
  `qemu_boot`'s `disk` param, since `qemu_boot` never creates one itself.
- `qemu_change_media` — swap a removable drive's medium live via QMP
  `blockdev-change-medium`, without a `qemu_stop`+`qemu_boot` cycle. Needs
  the drive's block-backend id/QOM path (from `qemu_qmp(name,
  "query-block")`), since that id isn't guessable ahead of time.
- `qemu_pause` / `qemu_resume` — pause/resume a VM's execution via QMP
  `stop`/`cont`, without exiting QEMU. Previously only reachable through
  the raw `qemu_qmp` escape hatch; now a dedicated pair, same shape as
  `qemu_change_media` wrapping `blockdev-change-medium`.
- `qemu_list` now shows `running (paused)` for a VM paused via `qemu_pause`
  (sourced from a `query-status` QMP call per running VM), instead of
  being indistinguishable from a plain running VM.
- `qemu_machines` / `qemu_cpu_models` — report `qemu-system-<arch> -M help`
  / `-cpu help`'s own output, listing every valid `qemu_boot` `machine`/`cpu`
  value for an arch. Previously the README told a human to run these
  commands themselves; an agent driving this server has no shell to do that.
- `no_reboot` / `no_shutdown` parameters on `qemu_boot` (QEMU's
  `-no-reboot`/`-no-shutdown`), to freeze the VM on a guest kernel panic,
  triple fault, or ACPI shutdown instead of losing the crash screen or last
  serial output to an immediate restart/exit.
- `qemu_inspect` — report the exact QEMU command line a VM was booted with
  and a tail of QEMU's own stdout/stderr log (not the guest's — that's
  `qemu_serial`'s job), so a warning or silently-ignored flag QEMU itself
  printed is visible instead of only surfacing when a boot fails outright.
  Works after the VM has exited too, same as `qemu_serial`.
- `qemu_disk_resize` — grow or shrink an existing disk image via `qemu-img
  resize` (absolute size, e.g. `"20G"`, or relative, e.g. `"+5G"`/`"-1G"`;
  `shrink=true` required to actually shrink, since that can discard data
  past the new end), the way back to change a `qemu_disk_create`d image's
  size without needing the raw `qemu-img` shell command.
- `max_runtime_s` parameter on `qemu_boot` — force-stops the VM that many
  seconds after it boots, a safety net against a VM an agent forgets to
  `qemu_stop` that would otherwise keep its QEMU process, QMP/serial
  ports, and workdir alive forever; `qemu_stop` before the deadline cancels
  it. Remaining time shown per-VM in `qemu_list` as `auto-stops in Ns`.
- `qemu_boot`'s `hostfwd` rules accept the literal host port `"auto"` (e.g.
  `"tcp::auto-:22"`) as sugar for "pick a free port the same way qemu_boot
  already does for the QMP/serial ports" — useful when the caller doesn't
  care which host port is used, just that it's free. The port actually
  chosen is reported back in `qemu_boot`'s return value and `qemu_list`'s
  `hostfwd=` note instead of the literal word `auto`.
- `vnc_display` parameter on `qemu_boot` — adds QEMU's `-vnc :<n>` so a human
  can watch the guest live over VNC (TCP port `5900+n`) instead of polling
  `qemu_screenshot`/`qemu_wait_screen`'s one-shot dumps. Runs alongside the
  existing headless `-display none`, not instead of it. Like `hostfwd`'s
  host port, probed pre-flight for a collision; shown per-VM in `qemu_list`
  as `VNC on :n`.
- `serial://<vm-name>` — a read-only MCP resource exposing a VM's full COM1
  serial console log (the same data `qemu_serial` reads) for a client that
  can fetch resources directly, without a tool-call round trip.
- `screenshot://<vm-name>` — a read-only MCP resource exposing a VM's
  display as a PNG image (the same data `qemu_screenshot` captures), for a
  client that can fetch binary resources directly. Needs a live QMP
  connection, unlike `serial://<vm-name>`, so it only works while the VM
  is running.
- Overridable `timeout_s` (default 10, same as before) on `qemu_version`,
  `qemu_machines`, and `qemu_cpu_models` — previously hardcoded, unlike
  every other QEMU-adjacent timeout in this project; useful on a
  slow/loaded host.

### Changed
- `qemu_wait_serial` now searches only output after the previous successful wait's match
  (per VM), so waiting for a prompt after typing a command finds the new prompt instead
  of returning instantly on the old one. The first wait still searches from the start of
  the log; `from_start=True` restores the whole-log search.
- `qemu_wait_screen` settles when consecutive frames differ by at most
  `max_changed_pixels` (default 64) instead of requiring byte-identical frames: a
  blinking text-mode cursor flips ~18 pixels forever, so text consoles never settled.
- Migrated from `FastMCP` to the `mcp` 2.0 `MCPServer` API and dropped the
  temporary `mcp<2.0.0` pin put in place when 2.0 first broke the import.
- CI now runs ruff, `mypy --strict`, the unit tests, and a real stdio MCP
  handshake on ubuntu/windows/macos across Python 3.10-3.13, with
  Dependabot watching both the `pip` and `github-actions` ecosystems.
- Added a PyPI trusted-publishing (OIDC) release workflow and verified
  `python -m build`/`twine check` output; the package is not yet published.
- Added a `py.typed` marker (PEP 561) so type checkers recognize that
  `qemu_mcp` ships inline types, instead of treating it as untyped.
- Bumped CI/`CONTRIBUTING.md`'s pinned `ruff`/`mypy` versions from
  `0.16.0`/`2.3.0` to `0.17.6`/`2.4.1` after verifying both pass cleanly
  against this project's `src`/`tests` with zero new findings.
- Added Python 3.14 to CI's ubuntu-only extra-version lane and the
  `pyproject.toml` classifiers, after verifying ruff, `mypy --strict`, and
  the full non-QEMU test suite all pass unchanged against a real CPython
  3.14.6 install.
- `tests/smoke_test.py` (the real-QEMU end-to-end script) now also calls the
  `serial://`/`screenshot://` MCP resource handlers directly, both while the
  VM is running and (for `serial://`) after it has exited - previously
  nothing in that script ever invoked them, so a real boot never actually
  confirmed they work; they were only covered by `tests/test_vm.py`'s mocked
  unit tests.
- `qmp.py`'s `QMPClient` connect-retry timeout and `command()`'s `QMPError`
  on a QEMU-reported `{"error": ...}` response - the exact mechanism every
  `qemu_*` tool's error reporting for a rejected QMP command (or a QEMU
  that never opens its QMP socket at all) depends on - had no direct test
  anywhere; every existing `test_qmp.py` test only ever saw `{"return":
  ...}` responses from its fake QMP server. Added three tests, raising
  `qmp.py`'s own test coverage from 81% to 90%.
- `server.qemu_boot`'s own confirmation-message formatting (the `-M`/`-smp`/
  `-accel`/`-cpu`/`hostfwd=`/`-no-reboot`/`-no-shutdown`/`auto-stops`/`VNC on`
  notes it builds from its params, plus `vm.proc.pid` and `vm.serial_path`)
  had no test anywhere this suite runs - every `test_boot_*` test calls
  `vm.boot()` directly to check the QEMU command line, not `server.qemu_boot`
  itself, and `smoke_test.py` (which does call it) needs a real QEMU this
  environment doesn't have. Added two tests that monkeypatch `vm.boot` to
  skip QEMU entirely and check the returned message's notes directly, for
  both every-note-present and every-note-absent.

### Fixed
- `qemu_type` translated characters while sending, so an untypeable character left a
  partial string in the guest; the whole string is now validated first.
- On Windows, QEMU closing its QMP socket surfaced as `QMP connection error: [WinError
  10053] ...` instead of `QMP connection closed by QEMU`; connection aborts/resets are
  now reported as a close on every OS. Two tests were also made OS-independent (a TCP
  read that assumed both sends arrive together; a serial log written in text mode).
- Tool errors now reach the agent. mcp 2's `MCPServer` replaces any exception
  that isn't a `ToolError` with a bare "Error executing tool X", so every
  instructive message (`no VM named ...`, `VM has exited. Last serial output: ...`,
  `qemu-system-foo not found. Found on this system: ...`) was invisible to the
  agent. Expected failures are now re-raised as `ToolError` at the tool boundary;
  a new stdio test asserts the text arrives.
- `qemu_boot`'s `disk` param was hardcoded to raw format, silently
  corrupting qcow2 disks passed to it; format is now auto-detected.
- VM temp workdirs (serial log, screendump/snapshot scratch files) leaked
  on every stop and on failed boots; both paths now clean up.
- Dead VM registry entries (guest crash, external `quit`) stayed listed
  forever with their workdir never reclaimed; they're now reaped.
- `qemu_serial` required a running VM, so it couldn't be used right after
  the crash it was meant to diagnose; it now reads the log for exited VMs
  too, noting the exit code.
- QMP socket `recv`/`send` failures (timeout, broken pipe) surfaced as raw
  `TimeoutError`/`OSError` instead of the module's own `QMPError`.
- Serial console reconnect-after-drop had no handling for the reconnect
  itself failing, and left a stale socket for the next call to hit first;
  both now raise a clear `SerialError` and reset cleanly.
- `qemu_snapshot_save`/`qemu_snapshot_load` always reported success even
  when QEMU's HMP output indicated the snapshot didn't actually happen.
- `qemu_screenshot`/`qemu_wait_screen` shared a fixed per-VM filename,
  risking a read/write race between concurrent calls; each call now gets
  its own temp file, cleaned up afterward.
- `qemu_stop` waited out the full graceful-shutdown timeout even when the
  `system_powerdown` QMP command itself had failed to send.
- `qemu_wait_serial`/`qemu_wait_screen` with `timeout_s<=0` skipped their
  check/poll loop entirely and reported `TIMEOUT` unconditionally, even
  when the text was already present or the display had already settled;
  both now always check at least once regardless of `timeout_s`.
- `vm.boot()` leaked one open file descriptor per successful boot (the
  parent's own handle to the QEMU log file was never closed).
- `vm.boot()` could hand two concurrent boots the same ephemeral port; it
  now retries with fresh ports on an address-already-in-use failure.
- `find_qemu`'s Windows fallback missed QEMU installs nested one directory
  level down (e.g. a version-named folder), a common manual-extract layout.
- `QMPClient.command()` and `SerialConsole.send()` shared one socket across
  concurrent tool calls against the same VM with no lock; two calls could
  cross-talk (reading each other's QMP reply) or race on the serial
  socket's own state. Both now hold a lock for the whole round trip.
- `qemu_wait_serial` re-read and re-decoded the entire serial log on every
  poll; it now tracks a byte offset and only reads what's new since the
  last poll, so a long wait against a chatty guest doesn't get slower
  per-poll as the log grows.
- Input validation added ahead of any side effects, so bad input fails
  clean instead of after a workdir/process is already created: invalid VM
  `name`s (path separators, empty, `.`/`..`); invalid `arch` values on
  `qemu_boot`/`qemu_version` (same path-separator/empty/`.`/`..` check as
  `name`, since `find_qemu` interpolates `arch` into a binary name looked
  up via `shutil.which`); non-positive `memory_mb`; non-positive
  QMP/`qemu_wait_screen`/`qemu_wait_serial` timeouts and poll intervals;
  malformed `extra_args` shell quoting; `extra_args` flags that collide
  with flags `qemu_boot` already sets; negative `qemu_type` `delay_ms`;
  `char_to_keys` silently accepting multi-character strings.
- `qemu_stop` could close a VM's QMP/serial connections and remove its temp
  directory while a concurrent `qemu_wait_serial`/`qemu_wait_screen`/
  `qemu_screenshot` call was still polling it, surfacing a confusing error
  instead of that call's own clean result; `qemu_stop` now waits briefly
  for any such in-flight call to finish first.
- `vm.py` raised a `DeprecationWarning: invalid escape sequence '\q'` on
  every import, from an unescaped `\q` in a non-raw docstring.
- `qemu_wait_serial(text="")` reported `FOUND` on its very first poll
  regardless of the VM's actual serial output, since an empty search
  string always matches at position 0; `text` is now required to be
  non-empty.
- `QMPClient.close()`/`SerialConsole.close()` could null out the socket
  while a `command()`/`send()` call was still in flight on another thread,
  turning a clean `QMPError`/`SerialError` into a raw `AttributeError`;
  both `close()` methods now hold the same lock the round trip does.
- `vm.version()` let a hung/killed `qemu-system-* --version` raise a raw
  `subprocess.TimeoutExpired` instead of the module's own clear error.
- `vm.stop()`'s kill-timeout branch killed the process but never reaped it
  afterward, unlike the equivalent `vm.boot()` failure path.
- `SerialConsole.send()`'s reconnect-after-drop path leaked the freshly
  opened socket if the resend on it also failed.
- `qemu_serial_send`/`qemu_qmp` didn't mark themselves in-use the way
  `qemu_wait_serial`/`qemu_wait_screen`/`qemu_screenshot` already did, so a
  concurrent `qemu_stop` could close their connection out from under them.
- `reap_dead()` (called from `qemu_list` and `qemu_boot`) closed a dead
  VM's connections and removed its workdir with no wait at all for an
  in-flight caller, unlike `qemu_stop`'s own brief wait; it now waits the
  same way.
- `SerialConsole.send()`'s reconnect path closed the dead socket without
  guarding against `close()` itself raising `OSError`, which could escape
  uncaught and skip clearing the stale socket reference for the next call.
- `qemu_boot`'s `hostfwd` host port had no pre-flight collision check,
  unlike the QMP/serial ports `vm.boot()` allocates itself; a port already
  in use (by another VM's `hostfwd` or an unrelated process) surfaced only
  as QEMU's own confusing bind-failure buried in "QEMU exited immediately"
  output. The port is now probed with a bind attempt before QEMU is
  launched, raising a clear `ValueError` naming the port instead.
- `qemu_type`/`qemu_key`/`qemu_mouse`/`qemu_snapshot_save`/
  `qemu_snapshot_load`/`qemu_snapshot_delete`/`qemu_snapshot_list` never
  marked themselves in-use, unlike `qemu_wait_serial`/`qemu_wait_screen`/
  `qemu_screenshot`/`qemu_serial_send`/`qemu_qmp`/`qemu_change_media`; a
  concurrent `qemu_stop` could close their connection out from under them
  instead of waiting, the same gap already fixed for those other tools.
- `qemu_disk_create`'s `size` grammar check accepted `"0"`/`"0G"`/etc as a
  well-formed (but meaningless) size, which would have reached `qemu-img
  create` itself instead of a clear pre-flight error; `size` must now be
  greater than 0.
- `qemu_disk_create`'s `size` only accepted its unit suffix as uppercase
  `M`/`G`/`T`/`P`/`E` (`k`/`K` already worked either way), rejecting
  otherwise-valid input like `size="512m"`; confirmed against QEMU's own
  upstream `do_strtosz` (`util/cutils.c`), which matches all six unit
  letters case-insensitively, and widened the regex to match.
- `qemu_qmp`'s `arguments` dict crashed with a raw, uncaught `TypeError`
  instead of a clean error whenever it contained a key literally called
  `"name"` (e.g. QEMU's own `query-rx-filter` command's optional net-client
  name) - `QMPClient.command()`'s `name` parameter is now positional-only
  so it can't collide with a same-named QMP argument.
- `qemu_boot`'s multi-rule `hostfwd` let two rules claim the same host port
  (e.g. `hostfwd="tcp::2222-:22,tcp::2222-:80"`); the per-rule port-free
  probe checked each one independently and released its probe socket
  before the next, so the duplicate passed pre-flight and only failed once
  QEMU itself tried to bind `hostfwd=` twice, surfacing as the generic
  "QEMU exited immediately" dump this whole check exists to avoid.
  `parse_hostfwd()` now rejects a same-port duplicate up front.
- `qemu_screenshot`/`qemu_wait_screen` left an opaque `PIL.UnidentifiedImageError:
  cannot identify image file` to escape if a screendump was simply slow to
  land (heavy guest load, slow host disk I/O) rather than the VM exiting -
  both tools polled for the screendump file to become non-empty but only
  raised a clear error for the "VM exited" case, silently handing PIL an
  empty file otherwise. A new shared `_await_screendump_write()` helper now
  raises a clear `RuntimeError` naming what happened in that case too.
- `qemu_boot`'s `hostfwd` host port had no upper bound, so a port above
  65535 (e.g. `"tcp::999999-:22"`) reached `socket.bind()`'s own
  `OverflowError` - a type the pre-flight port-free probe (and the tool
  boundary's exception wrapping) didn't catch, since both only handle
  `OSError` - crashing `qemu_boot` with a bare "Error executing tool
  qemu_boot" instead of a clear validation error. `parse_hostfwd()` now
  rejects an out-of-range host port before any probing happens.
- `qemu_wait_serial`'s per-VM "only see output after the last match"
  cursor (`VM.serial_mark`) was read then written with no lock - two
  concurrent `qemu_wait_serial` calls for the same VM could both read the
  same stale value and race to write it back, moving the cursor backward
  relative to whichever call's match it should have followed. Calls for
  the same VM are now serialized via a new per-VM `serial_mark_lock`
  (same whole-round-trip-under-one-lock shape as `QMPClient.command`/
  `SerialConsole.send`), instead of racing.
- `qemu_boot`'s `hostfwd` validated the host port against 0-65535 but not
  the guest port on the other side of the rule (e.g.
  `"tcp::2222-:99999"`), which would have reached the QEMU command line
  unrejected since there's no `bind()` probe on the guest side to catch it
  by accident; the guest port is now checked the same way the host port
  already was.
- A malformed line on the QMP socket raised a raw `json.JSONDecodeError`
  instead of `QMPError` - since it's a `ValueError`, not an `OSError`, it
  escaped every other QMPClient exception-wrapping path, including
  `vm.boot()`'s `except QMPError` cleanup handler, which would have leaked
  the just-launched QEMU process and its workdir instead of cleaning them
  up. `_read_msg()` now wraps `json.JSONDecodeError` as `QMPError` too.
- `qemu_key`'s combo parser silently dropped a stray leading or trailing
  `-` instead of raising - `"ctrl-"` and `"-ctrl"` both parsed to just
  `["ctrl"]`, the same result as leaving the extra `-` off entirely,
  hiding a likely typo instead of flagging it. A plain `-` delimiter now
  requires a key name on both sides.
- `qemu_disk_resize` had no check against the disk being currently attached
  to a running VM - running `qemu-img resize` against a file a live QEMU
  process still has open can corrupt it, since that process's own
  block-layer state goes stale out from under it. It now refuses with a
  clear error naming the running VM, pointing at `qemu_stop` or QEMU's live
  `block_resize` QMP command (via `qemu_qmp`) instead.
- `qemu_disk_resize`'s running-VM check only looked at `_vms`, but a VM
  isn't registered there until its `qemu_boot` call's QMP handshake
  finishes - QEMU already has the disk file open from the moment its
  process launches, well before that. A `qemu_disk_resize` racing a
  `qemu_boot` call for the same disk in that window slipped past the
  running-VM check entirely. `qemu_disk_resize` now also refuses while a
  `qemu_boot` call for that disk is still in flight.
- `screenshot://{name}`'s "VM has exited" error message used a plain string
  (not an f-string) for its second half, so it printed the literal text
  `unlike serial://{name}` instead of the real VM name.
- `qemu_stop`'s final registry removal was a bare `pop(name, None)` with no
  check that the VM it just finished stopping was still the one
  registered - its wait for in-flight callers can take real time, long
  enough for a concurrent `qemu_boot` of the same name to register its own
  VM in the meantime. The old `stop()` call would then delete that newer
  VM's entry, leaving it running but untracked by `qemu_list`/`qemu_stop`
  forever. The removal is now identity-checked, the same pattern already
  used for `max_runtime_s`'s timer callback.
- `qemu_wait_serial`'s `from_start=True` could rewind its own "last match"
  cursor backward when the match it found sat earlier in the log than the
  cursor had already advanced to - the very next default
  (`from_start=False`) wait would then start searching from that earlier
  position and could immediately re-match output a previous wait had
  already consumed, instead of blocking for genuinely new output as its
  own docstring promises. The cursor now only ever moves forward.
- `qemu_disk_resize`'s running-VM check only scanned a VM's boot-time
  command line for `-drive` flags, so a disk attached only afterward via
  `qemu_change_media`'s live `blockdev-change-medium` swap - never on the
  command line at all - went completely undetected, letting
  `qemu_disk_resize` run `qemu-img resize` against a file QEMU still had
  open under that device. `qemu_change_media` now records what it last
  attached to a device, and the running-VM check looks there too.
