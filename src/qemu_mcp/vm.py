"""VM lifecycle: find QEMU, launch it with QMP + file-backed serial, track it."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator

from .qmp import QMPClient, QMPError
from .serial import SerialConsole, chardev_args

_WINDOWS_QEMU_DIRS = [
    r"C:\Program Files\qemu",
    r"C:\Program Files (x86)\qemu",
]


def _windows_search_dirs() -> list[str]:
    r"""QEMU_DIR/_WINDOWS_QEMU_DIRS, plus one level of their subdirectories.

    Covers both a flat install (`...\qemu\qemu-system-x86_64.exe`) and one
    nested a version folder deeper (`...\qemu\qemu-8.2.0\qemu-system-x86_64.exe`),
    which some non-installer QEMU-for-Windows distributions (and manual
    extracts) use instead of a flat layout.
    """
    bases = [d for d in [os.environ.get("QEMU_DIR"), *_WINDOWS_QEMU_DIRS] if d]
    dirs = list(bases)
    for base in bases:
        try:
            entries = os.listdir(base)
        except OSError:
            continue
        for entry in entries:
            sub = os.path.join(base, entry)
            if os.path.isdir(sub):
                dirs.append(sub)
    return dirs


def _installed_arches() -> list[str]:
    """Scan PATH (and the Windows QEMU dirs) for other qemu-system-* binaries."""
    dirs = os.environ.get("PATH", "").split(os.pathsep)
    if sys.platform == "win32":
        dirs = [*_windows_search_dirs(), *dirs]
    found = set()
    for directory in dirs:
        if not directory:
            continue
        try:
            entries = os.listdir(directory)
        except OSError:
            continue
        for entry in entries:
            name = entry[:-4] if sys.platform == "win32" and entry.lower().endswith(".exe") else entry
            if name.startswith("qemu-system-"):
                found.add(name[len("qemu-system-"):])
    return sorted(found)


def find_qemu(arch: str) -> str:
    if not arch or "/" in arch or "\\" in arch or arch in (".", ".."):
        raise ValueError(
            f"invalid arch {arch!r}: must be non-empty with no path separators "
            "(it's built into the qemu-system-<arch> binary name looked up on PATH)"
        )
    exe = f"qemu-system-{arch}"
    path = shutil.which(exe)
    if path:
        return path
    if sys.platform == "win32":
        for base in _windows_search_dirs():
            if os.path.isfile(os.path.join(base, exe + ".exe")):
                return os.path.join(base, exe + ".exe")
    found = _installed_arches()
    hint = (
        f" Found on this system: {', '.join(found)}."
        if found
        else " No qemu-system-* binaries found anywhere on this system."
    )
    raise FileNotFoundError(
        f"{exe} not found. Install QEMU and put it on PATH "
        f"(or set QEMU_DIR on Windows).{hint}"
    )


def _run_qemu_flag(arch: str, flag: str, timeout_s: float = 10.0) -> str:
    """Run `qemu-system-<arch> <flag>` and return its stdout/stderr, without booting a VM."""
    if timeout_s <= 0:
        raise ValueError(f"invalid timeout_s {timeout_s!r}: must be positive")
    qemu = find_qemu(arch)
    try:
        result = subprocess.run(
            [qemu, flag], capture_output=True, text=True, timeout=timeout_s, check=False
        )
    except subprocess.SubprocessError as e:
        raise RuntimeError(f"running '{qemu} {flag}' failed: {e}") from e
    return (result.stdout or result.stderr).strip()


def version(arch: str, timeout_s: float = 10.0) -> str:
    """Run `qemu-system-<arch> --version` and return its output, without booting a VM.

    Lets a caller check what's actually installed (version, and therefore
    which QMP commands/machine types it supports) before committing to a
    qemu_boot call.
    """
    return _run_qemu_flag(arch, "--version", timeout_s)


def machines(arch: str, timeout_s: float = 10.0) -> str:
    """Run `qemu-system-<arch> -M help` and return its output, without booting a VM.

    Lists every `machine` value qemu_boot accepts for this arch - the same
    list the README otherwise tells a human to find by running this command
    themselves, which an agent driving this server has no shell to do.
    """
    return _run_qemu_flag(arch, "-M help", timeout_s)


def cpu_models(arch: str, timeout_s: float = 10.0) -> str:
    """Run `qemu-system-<arch> -cpu help` and return its output, without booting a VM.

    Lists every `cpu` value qemu_boot accepts for this arch - the same list
    the README otherwise tells a human to find by running this command
    themselves, which an agent driving this server has no shell to do.
    """
    return _run_qemu_flag(arch, "-cpu help", timeout_s)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


_MAX_PORT_CONFLICT_RETRIES = 3

# How long stop() waits for in-flight pollers (see _in_use below) to notice
# the VM has stopped and release it, before closing handles/removing the
# workdir anyway.
_STOP_IN_USE_WAIT_S = 5.0
_STOP_IN_USE_POLL_S = 0.05

_QCOW2_MAGIC = b"QFI\xfb"

# Flags vm.boot() always sets on the QEMU command line, plus the ones it
# only sets when the corresponding qemu_boot param is given. -M/-machine
# are QEMU synonyms for the same flag, so both are guarded together.
# -drive is deliberately NOT here even though `disk` sets one: unlike -m/-M/
# etc., QEMU natively supports repeated -drive flags for unrelated disks
# (e.g. a second data disk alongside the boot disk from `disk`), so a blanket
# token-membership ban blocked a legitimate, common use case instead of an
# actual collision. A second -drive pointed at the *same* file `disk` uses
# would still fail, but as a QEMU image-locking error at boot, surfaced
# through the existing "QEMU exited immediately" path rather than pre-flight.
# -chardev/-serial are also NOT here for the same reason: QEMU allows
# repeated -chardev/-serial for unrelated devices (a second COM port, a
# chardev backing something else) - only a token that reuses vm.boot()'s own
# id=serial0 chardev or its chardev:serial0 serial backend actually collides
# with the load-bearing pair qemu_serial/qemu_serial_send depend on. See
# _extra_args_serial_conflict below for that keyed comparison.
_ALWAYS_SET_FLAGS = frozenset({"-name", "-m", "-display", "-qmp"})
_CONDITIONAL_FLAGS: dict[str, frozenset[str]] = {
    "machine": frozenset({"-M", "-machine"}),
    "iso": frozenset({"-cdrom", "-boot"}),
    "kernel": frozenset({"-kernel"}),
    "append": frozenset({"-append"}),
    "initrd": frozenset({"-initrd"}),
    "smp": frozenset({"-smp"}),
    "accel": frozenset({"-accel"}),
    "cpu": frozenset({"-cpu"}),
    "no_reboot": frozenset({"-no-reboot"}),
    "no_shutdown": frozenset({"-no-shutdown"}),
    "vnc_display": frozenset({"-vnc"}),
}

# QEMU's "-vnc :N" listens on TCP port 5900+N (the VNC display-number
# convention every VNC server/client follows) - confirmed against QEMU's own
# qemu-options.hx/vnc.c, which document display N as "TCP port 5900+N".
_VNC_BASE_PORT = 5900

_SERIAL_CHARDEV_ID = "serial0"
_SERIAL_BACKEND = f"chardev:{_SERIAL_CHARDEV_ID}"

# -netdev/-device are NOT in _CONDITIONAL_FLAGS even though hostfwd sets both,
# for the same reason -chardev/-serial aren't: the README's own kernel-test
# example already uses an unrelated -netdev/-device pair in extra_args (a
# guest NIC driver test, nothing to do with host port-forwarding), and the
# aarch64 display note recommends adding another -device of its own. Only a
# token that reuses vm.boot()'s own id=net0 netdev or points a -device at
# netdev=net0 actually collides - see _extra_args_hostfwd_conflict below.
_HOSTFWD_NETDEV_ID = "net0"
_HOSTFWD_NIC_MODEL = "e1000"
_HOSTFWD_RE = re.compile(
    r"^(?:(?P<proto>tcp|udp):)?(?P<hostaddr>[\w.]*):(?P<hostport>\d+|auto)-[\w.]*:(?P<guestport>\d+)$"
)


def parse_hostfwd(hostfwd: str) -> list[str]:
    """Split a qemu_boot `hostfwd` string into its individual rules.

    QEMU's -netdev user accepts the hostfwd= option multiple times on one
    netdev (it's explicitly documented as repeatable, unlike most QemuOpts
    keys), so a caller forwarding more than one guest port needs more than
    one rule - qemu_boot takes that as a single comma-separated string
    (e.g. "tcp::2222-:22,tcp::8080-:80") rather than a list param, since MCP
    tool params are simple scalars. Each part must match _HOSTFWD_RE; this
    raises ValueError naming the exact bad part, not just the whole string.

    Also rejects two rules that claim the same (proto, hostaddr, hostport) -
    _check_hostfwd_port_free() probes each rule's port independently and
    releases the probe socket before moving to the next, so a same-string
    duplicate (e.g. "tcp::2222-:22,tcp::2222-:80") would otherwise pass that
    probe on both rules and only fail once QEMU itself tries to bind
    hostfwd= twice for the same host port, surfacing as the generic "QEMU
    exited immediately" dump this whole validation path exists to avoid.

    Also rejects a host port outside 0-65535 - _HOSTFWD_RE's \\d+ accepts any
    number of digits, and socket.bind() raises OverflowError (not OSError)
    for one out of range, which _check_hostfwd_port_free's later probe
    doesn't catch (only OSError is), so an out-of-range port used to escape
    uncaught past server.py's _EXPECTED tuple as a bare "Error executing
    tool qemu_boot" instead of a clear pre-flight error.

    Also rejects a guest port outside 0-65535, the same bound as the host
    port above - but for a different reason, since there's no bind() probe
    on the guest side to catch an out-of-range value by accident. Confirmed
    against QEMU's own net/slirp.c (slirp_hostfwd()): it reads the guest
    port with plain strtol()/atoi()-style parsing and no range check of its
    own, so e.g. "tcp::2222-:99999" would previously have reached the
    command line unrejected - what QEMU actually does with a port number
    that doesn't fit in 16 bits isn't verified here (no QEMU in this
    environment), but nothing well-defined comes from a port forward a
    caller didn't actually ask for, so this is rejected pre-flight the same
    way the equally out-of-range host port already is.

    No support for a bracketed IPv6 host address (e.g. "[::1]") - confirmed
    against QEMU's own net/slirp.c, whose hostfwd= rule parser
    (slirp_hostfwd()) only ever calls inet_aton() on the host/guest address
    with no bracket-stripping, so an IPv6 host address isn't meaningful to
    real QEMU here regardless of what this function accepts. _HOSTFWD_RE's
    hostaddr group ([\\w.]*) already can't match "[" or ":", so this already
    raises the same clear ValueError as any other malformed rule.

    The literal host port "auto" (e.g. "tcp::auto-:22") is accepted as sugar
    for "pick a free port the same way vm.boot() already does for the
    QMP/serial ports": boot() substitutes a real _free_port() result for it
    per rule, skips _check_hostfwd_port_free() for it (a freshly-bound-then-
    released ephemeral port is already confirmed free), and reports the
    chosen port back in qemu_boot's confirmation message and qemu_list
    instead of the literal string. An "auto" rule is exempt from the
    duplicate-port check below - each one resolves to its own port, so two
    "auto" rules are never actually a collision, unlike two rules naming the
    same literal port.
    """
    rules = [part.strip() for part in hostfwd.split(",")]
    seen: dict[tuple[str, str, str], str] = {}
    for rule in rules:
        if not rule or (match := _HOSTFWD_RE.match(rule)) is None:
            raise ValueError(
                f"invalid hostfwd rule {rule!r} in {hostfwd!r}: each comma-separated "
                "part must look like QEMU's hostfwd rule (e.g. \"tcp::2222-:22\"), "
                "i.e. [tcp|udp]:[hostaddr]:hostport-[guestaddr]:guestport "
                '(hostport may also be the literal "auto")'
            )
        guestport_num = int(match.group("guestport"))
        if guestport_num > 65535:
            raise ValueError(
                f"invalid hostfwd rule {rule!r} in {hostfwd!r}: guest port "
                f"{guestport_num} is out of range (must be 0-65535)"
            )
        if match.group("hostport") == "auto":
            continue
        hostport_num = int(match.group("hostport"))
        if hostport_num > 65535:
            raise ValueError(
                f"invalid hostfwd rule {rule!r} in {hostfwd!r}: host port "
                f"{hostport_num} is out of range (must be 0-65535)"
            )
        key = (
            match.group("proto") or "tcp",
            match.group("hostaddr") or "0.0.0.0",
            match.group("hostport"),
        )
        if key in seen:
            raise ValueError(
                f"invalid hostfwd {hostfwd!r}: rules {seen[key]!r} and {rule!r} both "
                f"claim host port {key[2]} ({key[0]}) on {key[1]!r}"
            )
        seen[key] = rule
    return rules


def _resolve_hostfwd_rule(rule: str) -> str:
    """Substitute a real free port for a literal "auto" host port.

    rule must already be one of parse_hostfwd()'s returned rules (so it's
    known to match _HOSTFWD_RE). A rule with a literal host port is
    returned unchanged.
    """
    match = _HOSTFWD_RE.match(rule)
    assert match is not None  # parse_hostfwd already validated every rule
    if match.group("hostport") != "auto":
        return rule
    return rule[: match.start("hostport")] + str(_free_port()) + rule[match.end("hostport") :]


def _check_hostfwd_port_free(hostfwd_match: re.Match[str]) -> None:
    """Pre-flight collision probe for one qemu_boot hostfwd rule's host port.

    Unlike the QMP/serial ports vm.boot() allocates itself (_free_port()
    binds an ephemeral socket to confirm the OS considers it free), the
    hostfwd host port is a literal value the caller supplies and goes
    straight onto the QEMU command line unchecked. Probing it the same way
    turns a collision (two VMs sharing a hostfwd port, or some unrelated
    process already bound to it) into a clear ValueError naming the port
    instead of QEMU's own bind-failure output surfacing through the
    generic "QEMU exited immediately" path. Called once per rule when
    hostfwd carries more than one.
    """
    proto = hostfwd_match.group("proto") or "tcp"
    hostaddr = hostfwd_match.group("hostaddr") or "0.0.0.0"
    hostport = int(hostfwd_match.group("hostport"))
    sock_type = socket.SOCK_DGRAM if proto == "udp" else socket.SOCK_STREAM
    try:
        with socket.socket(socket.AF_INET, sock_type) as s:
            s.bind((hostaddr, hostport))
    except OSError as e:
        raise ValueError(
            f"hostfwd host port {hostport} ({proto}) is not available on "
            f"{hostaddr!r}: {e}"
        ) from e


def _check_vnc_display_free(vnc_display: int) -> None:
    """Pre-flight collision probe for qemu_boot's vnc_display, mirroring
    _check_hostfwd_port_free above - "-vnc :N" is, like hostfwd's host port,
    a literal value the caller picks (unlike the QMP/serial ports vm.boot()
    allocates itself via _free_port()), so a collision (two VMs sharing a
    display number, or some unrelated VNC server already bound to it) is
    turned into a clear ValueError naming the port instead of QEMU's own
    bind-failure output surfacing through the generic "QEMU exited
    immediately" path. Probes TCP port 5900+vnc_display, the same port a
    VNC client would connect to.
    """
    port = _VNC_BASE_PORT + vnc_display
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("0.0.0.0", port))
    except OSError as e:
        raise ValueError(
            f"vnc_display {vnc_display} (TCP port {port}) is not available: {e}"
        ) from e


def _extra_args_hostfwd_conflict(extra_argv: list[str]) -> str | None:
    """Return the -netdev/-device token pair that collides with vm.boot()'s
    own hostfwd netdev (id=net0), or None if extra_argv adds none.

    Same keyed-comparison shape as _extra_args_serial_conflict: a bare
    "-netdev"/"-device" in extra_args isn't itself a collision, only one
    that names the exact id/netdev vm.boot() already uses when hostfwd is
    given is - an unrelated NIC (a guest driver test, a second user-mode
    network) is a legitimate addition, not a duplicate.
    """
    for flag, value in zip(extra_argv, extra_argv[1:]):
        if flag == "-netdev" and f"id={_HOSTFWD_NETDEV_ID}" in value.split(","):
            return f"-netdev {value}"
        if flag == "-device" and f"netdev={_HOSTFWD_NETDEV_ID}" in value.split(","):
            return f"-device {value}"
    return None


def _extra_args_serial_conflict(extra_argv: list[str]) -> str | None:
    """Return the -chardev/-serial token pair that collides with vm.boot()'s
    own serial chardev (id=serial0), or None if extra_argv adds none.

    Unlike -m/-M/etc., a bare "-chardev" or "-serial" in extra_argv isn't
    itself a collision - only one that names the exact id/backend vm.boot()
    already uses is: a second -chardev with an unrelated id=, or a second
    -serial pointed at a different backend (another chardev, a COM port,
    /dev/null, ...), is a legitimate additional device, not a duplicate.
    """
    for flag, value in zip(extra_argv, extra_argv[1:]):
        if flag == "-chardev" and f"id={_SERIAL_CHARDEV_ID}" in value.split(","):
            return f"-chardev {value}"
        if flag == "-serial" and value == _SERIAL_BACKEND:
            return f"-serial {value}"
    return None


def _check_extra_args_conflicts(
    extra_argv: list[str],
    *,
    machine: str | None,
    iso: str | None,
    kernel: str | None,
    append: str | None,
    initrd: str | None,
    disk: str | None,
    smp: int | None,
    smp_cores: int | None,
    smp_threads: int | None,
    smp_sockets: int | None,
    smp_maxcpus: int | None,
    accel: str | None,
    cpu: str | None,
    hostfwd: str | None,
    no_reboot: bool,
    no_shutdown: bool,
    vnc_display: int | None,
) -> None:
    """Reject an extra_args token that duplicates a flag vm.boot() already sets.

    QEMU's behavior on a duplicate flag varies (silently takes the last
    value, hard-errors, or combines in a surprising way), so this raises a
    clear ValueError before ever launching QEMU instead of letting a
    collision surface as a confusing boot failure.
    """
    controlled = set(_ALWAYS_SET_FLAGS)
    given = {
        "machine": machine, "iso": iso, "kernel": kernel, "append": append,
        "initrd": initrd, "disk": disk,
        # -smp is one combined flag (vm.boot() builds "-smp n,cores=...,...")
        # fed by five separate params - any one of them being set means -smp
        # will be on the command line, so all five must gate the same conflict.
        "smp": smp or smp_cores or smp_threads or smp_sockets or smp_maxcpus,
        "accel": accel, "cpu": cpu, "no_reboot": no_reboot, "no_shutdown": no_shutdown,
        # vnc_display=0 ("-vnc :0") is a legitimate display number but falsy -
        # compared against None, not truthiness, unlike every other entry
        # here, so it isn't mistaken for "not given".
        "vnc_display": vnc_display is not None,
    }
    for param, flags in _CONDITIONAL_FLAGS.items():
        if given[param]:
            controlled |= flags
    conflicts: list[str] = sorted(controlled & set(extra_argv))
    serial_conflict = _extra_args_serial_conflict(extra_argv)
    if serial_conflict is not None:
        conflicts.append(serial_conflict)
    if hostfwd:
        hostfwd_conflict = _extra_args_hostfwd_conflict(extra_argv)
        if hostfwd_conflict is not None:
            conflicts.append(hostfwd_conflict)
    if conflicts:
        raise ValueError(
            f"extra_args contains {conflicts!r}, which qemu-mcp already sets on the "
            "command line based on other qemu_boot parameters - remove it from "
            "extra_args, or unset the corresponding parameter"
        )


def disk_format(path: str) -> str:
    """"qcow2" if `path` starts with the qcow2 magic, else "raw".

    Snapshot save/load (savevm/loadvm) only works on qcow2 - if this always
    said "raw", qemu_boot would silently force every disk into raw mode and
    qemu_snapshot_save would fail on every qcow2 image passed to it.
    """
    try:
        with open(path, "rb") as f:
            magic = f.read(len(_QCOW2_MAGIC))
    except OSError:
        return "raw"
    return "qcow2" if magic == _QCOW2_MAGIC else "raw"


def find_qemu_img() -> str:
    """Locate the qemu-img binary on PATH (and the Windows QEMU dirs).

    Same search as find_qemu, minus the arch suffix - qemu-img is a single
    binary that handles every disk format, unlike qemu-system-<arch>.
    """
    exe = "qemu-img"
    path = shutil.which(exe)
    if path:
        return path
    if sys.platform == "win32":
        for base in _windows_search_dirs():
            if os.path.isfile(os.path.join(base, exe + ".exe")):
                return os.path.join(base, exe + ".exe")
    raise FileNotFoundError(
        f"{exe} not found. Install QEMU and put it on PATH "
        "(or set QEMU_DIR on Windows)."
    )


# disk_create() only creates formats disk_format() can tell apart from raw -
# anything else would silently round-trip through qemu_boot's -drive
# format=raw and fail to actually use the format it was created with.
_DISK_CREATE_FORMATS = ("qcow2", "raw")

# qemu-img's own size grammar (cvtnum -> qemu_strtosz -> do_strtosz in
# upstream util/cutils.c): an integer or decimal byte count, optionally
# suffixed with a k/m/g/t/p/e unit - e.g. "10G", "512M", "2048". Confirmed
# against that upstream source that the suffix switch runs on
# qemu_toupper(suffix), so all six unit letters are case-insensitive there,
# not just k/K - this regex must accept lowercase m/g/t/p/e too, not only
# uppercase, or qemu_disk_create would reject otherwise-valid input like
# size="512m".
_DISK_SIZE_RE = re.compile(r"^(?P<value>[0-9]+(?:\.[0-9]+)?)[kKmMgGtTpPeE]?$")


def disk_create(path: str, size: str, format: str = "qcow2") -> str:
    """Create a new disk image at `path` via `qemu-img create -f <format> <path> <size>`.

    Validates everything before running qemu-img: `format` must be one
    disk_format() can actually recognize later (qcow2/raw - anything else
    would silently be treated as raw by qemu_boot's -drive), `size` must
    look like a qemu-img size and be greater than 0 (e.g. "10G", "512M"),
    and `path` must not already exist (qemu-img create would otherwise
    either prompt to overwrite - hanging a non-interactive caller - or
    silently destroy an existing file).
    """
    if format not in _DISK_CREATE_FORMATS:
        raise ValueError(
            f"invalid format {format!r}: must be one of {_DISK_CREATE_FORMATS} "
            "(qemu_boot's disk_format() can only tell these two apart)"
        )
    size_match = _DISK_SIZE_RE.match(size)
    if not size_match:
        raise ValueError(
            f"invalid size {size!r}: expected a number optionally suffixed with "
            "a (case-insensitive) k/m/g/t/p/e unit, e.g. '10G' or '512m'"
        )
    if float(size_match.group("value")) <= 0:
        raise ValueError(f"invalid size {size!r}: must be greater than 0")
    if os.path.exists(path):
        raise FileExistsError(f"refusing to overwrite existing file: {path}")
    qemu_img = find_qemu_img()
    try:
        result = subprocess.run(
            [qemu_img, "create", "-f", format, path, size],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except subprocess.SubprocessError as e:
        raise RuntimeError(f"running '{qemu_img} create' failed: {e}") from e
    if result.returncode != 0:
        raise RuntimeError(
            f"'{qemu_img} create -f {format} {path} {size}' failed: "
            f"{(result.stderr or result.stdout).strip()}"
        )
    return (result.stdout or "").strip()


# Same grammar as _DISK_SIZE_RE, plus an optional leading +/- for qemu-img
# resize's own relative-size syntax ("+5G" grows by 5G, "-1G" shrinks by 1G;
# a bare "20G" sets the new absolute size instead).
_DISK_RESIZE_SIZE_RE = re.compile(
    r"^(?P<sign>[+-])?(?P<value>[0-9]+(?:\.[0-9]+)?)[kKmMgGtTpPeE]?$"
)


def _drive_file_realpaths(argv: list[str]) -> set[str]:
    """realpath() of every `file=` option on a `-drive` flag in `argv`.

    Shared between _running_vm_using_disk() (scanning a registered VM's
    stored cmdline) and boot() (scanning the argv it's about to Popen, before
    any VM is registered) so both recognize the same disk the same way.
    """
    paths: set[str] = set()
    for flag, value in zip(argv, argv[1:]):
        if flag != "-drive":
            continue
        for opt in value.split(","):
            if not opt.startswith("file="):
                continue
            file_val = opt[len("file="):]
            try:
                paths.add(os.path.realpath(file_val))
            except OSError:
                paths.add(file_val)
    return paths


def _running_vm_using_disk(path: str) -> str | None:
    """Name of a currently running VM with `path` attached via -drive, or None.

    qemu-img resize rewrites a qcow2 image's own metadata in place (or
    truncates/extends a raw image's file) - doing that while a running QEMU
    process still has the same file open corrupts it, since that process's
    own in-memory block-layer state (qcow2 header fields it cached at open
    time, its view of the raw file's length) goes stale out from under it
    instead of being updated through QEMU's block layer. QEMU has its own
    live QMP `block_resize` command for exactly this case, which is the
    pointer given in disk_resize()'s error instead of a flat refusal.

    Checks both what the VM was booted with (cmdline's -drive flags) and
    whatever qemu_change_media has since live-swapped into a device
    (VM.media_paths) - cmdline alone misses a medium attached only after
    boot, which QEMU has just as much open as one from -drive.
    """
    try:
        target = os.path.realpath(path)
    except OSError:
        target = path
    for candidate in list_vms():
        if not candidate.running:
            continue
        if target in _drive_file_realpaths(candidate.cmdline) or target in candidate.media_paths.values():
            return candidate.name
    return None


def _booting_vm_using_disk(path: str) -> str | None:
    """Name of a VM whose in-flight boot() call has already committed `path`
    to a -drive, or None.

    A VM isn't registered in _vms (so _running_vm_using_disk can't find it)
    until its QMP handshake finishes, but QEMU already has the disk file
    open from the moment boot()'s Popen() returns - well before that. See
    _booting_disk_paths.
    """
    try:
        target = os.path.realpath(path)
    except OSError:
        target = path
    with _vms_lock:
        return _booting_disk_paths.get(target)


def disk_resize(path: str, size: str, shrink: bool = False) -> str:
    """Resize an existing disk image via `qemu-img resize [--shrink] <path> <size>`.

    qemu_disk_create's image is a fixed size from the moment it's created,
    with no way back into this project to grow it later short of the raw
    `qemu-img` shell command this MCP server exists to avoid needing. size
    is qemu-img's own resize grammar: an absolute size (same grammar as
    qemu_disk_create's size, e.g. "20G") to set the new total size, or a
    signed relative size (e.g. "+5G" to grow, "-1G" to shrink) to adjust the
    current one. Validates path exists, is not the disk of a currently
    running VM (see below), and size is well-formed and nonzero before
    running qemu-img. shrink must be True to actually shrink a disk below
    its current size - qemu-img itself refuses otherwise, since shrinking
    can discard data stored past the new end of the image; this just
    forwards that same --shrink flag rather than re-implementing the safety
    check.

    Refuses to resize a disk that's attached (via qemu_boot's own `disk`, a
    `-drive` in `extra_args`, or a later qemu_change_media swap) to a
    currently running VM, or to one whose qemu_boot call is still in flight
    (QEMU already has the file open from the moment it launches, well
    before qemu_boot returns) - running
    qemu-img against the same file a live QEMU process has open can corrupt
    it, since QEMU's own block layer never sees the change. Stop the VM
    first, or use QEMU's live `block_resize` QMP command instead (via
    qemu_qmp) if the VM must stay running.
    """
    if not os.path.isfile(path):
        raise FileNotFoundError(f"path not found: {path}")
    running_vm = _running_vm_using_disk(path)
    if running_vm is not None:
        raise RuntimeError(
            f"refusing to resize {path!r}: VM {running_vm!r} is currently running "
            "with this disk attached - resizing a disk image out from under a live "
            "QEMU process can corrupt it. Stop the VM first (qemu_stop), or resize it "
            f"live instead via qemu_qmp({running_vm!r}, \"block_resize\", "
            '{"device": "<block-node-name>", "size": <new-size-in-bytes>}) '
            "(block-node name from qemu_qmp's query-block)."
        )
    booting_vm = _booting_vm_using_disk(path)
    if booting_vm is not None:
        raise RuntimeError(
            f"refusing to resize {path!r}: a qemu_boot call for VM {booting_vm!r} "
            "is already attaching this disk - QEMU may already have the file open. "
            "Wait for that boot to finish (or fail) and retry."
        )
    size_match = _DISK_RESIZE_SIZE_RE.match(size)
    if not size_match:
        raise ValueError(
            f"invalid size {size!r}: expected a number optionally suffixed with "
            "a (case-insensitive) k/m/g/t/p/e unit, and optionally signed "
            "('+'/'-' for a relative resize), e.g. '20G', '+5G', or '-1G'"
        )
    if float(size_match.group("value")) <= 0:
        raise ValueError(f"invalid size {size!r}: must be greater than 0")
    qemu_img = find_qemu_img()
    args = [qemu_img, "resize"]
    if shrink:
        args.append("--shrink")
    args += [path, size]
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, timeout=30, check=False,
        )
    except subprocess.SubprocessError as e:
        raise RuntimeError(f"running '{qemu_img} resize' failed: {e}") from e
    if result.returncode != 0:
        raise RuntimeError(
            f"'{' '.join(args)}' failed: {(result.stderr or result.stdout).strip()}"
        )
    return (result.stdout or "").strip() or f"resized {path!r} to {size!r}"


@dataclass
class VM:
    name: str
    proc: subprocess.Popen[bytes]
    qmp: QMPClient
    workdir: str
    serial_path: str
    serial_console: SerialConsole
    qemu_log: str
    cmdline: list[str]
    arch: str
    machine: str | None = None
    hostfwd: str | None = None
    vnc_display: int | None = None
    max_runtime_s: float | None = None
    # Background timer that force-stops this VM max_runtime_s after boot, or
    # None if max_runtime_s wasn't given. stop()/reap_dead() cancel it so an
    # explicitly-stopped (or already-reaped) VM doesn't get a second,
    # pointless stop() call once the deadline arrives.
    max_runtime_timer: threading.Timer | None = None
    started_at: float = field(default_factory=time.monotonic)
    # realpath() of whatever qemu_change_media last attached to a given
    # device id/QOM path, via QMP blockdev-change-medium - keyed by that
    # device string. cmdline only reflects what the VM was *booted* with,
    # so a live media swap changes what's actually attached without
    # updating it; _running_vm_using_disk checks this too, or a
    # qemu_disk_resize racing a VM that's had its media swapped since boot
    # could resize a disk QEMU still has open under the new medium. Only
    # devices swapped at least once appear here - one attached since boot
    # and never swapped is already covered by cmdline.
    media_paths: dict[str, str] = field(default_factory=dict)
    # Serial-log byte offset just past the last qemu_wait_serial match, so
    # the next wait only sees new output (e.g. the prompt after a command).
    serial_mark: int = 0
    # Guards serial_mark across a whole qemu_wait_serial call (read the
    # starting offset, poll, write the new mark) - two concurrent waits on
    # the same VM otherwise both read the same stale serial_mark, then race
    # to write it back, so whichever call's write lands last can move the
    # mark backward relative to the other call's already-consumed match,
    # corrupting "only see output after the last match" for whatever wait
    # comes next. Same whole-round-trip-under-one-lock shape as
    # QMPClient.command/SerialConsole.send use for their own shared state.
    serial_mark_lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def running(self) -> bool:
        return self.proc.poll() is None

    def serial_text(self) -> str:
        try:
            with open(self.serial_path, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    def qemu_log_text(self) -> str:
        try:
            with open(self.qemu_log, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    def serial_bytes_from(self, offset: int) -> tuple[bytes, int]:
        """Read serial.log bytes written at or after `offset`.

        For a poll loop that calls this repeatedly with the offset it last
        returned: only the bytes appended since the previous call are read
        off disk, instead of re-reading the whole (ever-growing) file on
        every poll. Returns (new_bytes, new_offset); new_offset == offset
        if nothing new was available (including when the file doesn't exist
        yet).
        """
        try:
            with open(self.serial_path, "rb") as f:
                f.seek(offset)
                data = f.read()
            return data, offset + len(data)
        except OSError:
            return b"", offset


_vms: dict[str, VM] = {}
# Sync tool functions (qemu_boot, qemu_stop, ...) each run on their own worker
# thread (the mcp SDK dispatches concurrent tool calls via anyio.to_thread.run_sync,
# and only `initialize` is handled inline on the read loop), so two of them can
# be inside boot()/stop() for the same VM name at once. Guards every read and
# write of _vms/_booting below; reap_dead() always acquires and releases it on
# its own rather than being called while a caller already holds it.
_vms_lock = threading.Lock()
# Names with a boot() call in flight (reserved before the slow Popen/QMP work
# starts, released when that call returns or raises) - closes the window where
# two concurrent boot() calls for the same name would both pass the "not
# already running" check and then race to overwrite _vms[name], leaking
# whichever QEMU process lost.
_booting: set[str] = set()
# realpath(file=...) of every -drive a boot() call has committed to (from just
# before its QEMU process is launched until that call returns or raises),
# mapped to the VM name booting it - closes a second window disk_resize()'s
# running-VM check alone can't see: a VM isn't in _vms (so list_vms() can't
# find it) until its QMP handshake finishes, but QEMU already has the disk
# file open from the moment Popen() returns, well before that.
_booting_disk_paths: dict[str, str] = {}
# Per-name count of in-flight long-running callers (qemu_wait_serial,
# qemu_wait_screen, qemu_screenshot, qemu_qmp, qemu_serial_send) currently
# using a VM's qmp/serial_console/workdir. stop() and reap_dead() each wait
# (briefly, via _wait_until_not_in_use) for this to drop to zero before
# closing those handles and removing the workdir, so a caller racing a
# concurrent qemu_stop or a VM that exited on its own sees a clean
# "VM EXITED"/timeout/QMPError result instead of a missing-file surprise
# from a handle that was closed out from under it.
_in_use: dict[str, int] = {}


def _wait_until_not_in_use(name: str) -> None:
    """Best-effort/bounded wait for a name's _in_use count to hit zero.

    Shared by stop() and reap_dead(): both close a VM's qmp/serial_console
    and remove its workdir, and both want to give an in-flight
    qemu_wait_serial/qemu_wait_screen/qemu_screenshot/qemu_qmp/
    qemu_serial_send caller a chance to notice the VM is gone on its own
    next poll/call first, rather than racing its handles out from under it.
    Not a guarantee - a caller parked on a poll_interval_s longer than
    _STOP_IN_USE_WAIT_S can still lose the race - but it narrows the window
    the same way in both places instead of only in one.
    """
    deadline = time.monotonic() + _STOP_IN_USE_WAIT_S
    while True:
        with _vms_lock:
            busy = _in_use.get(name, 0) > 0
        if not busy or time.monotonic() >= deadline:
            return
        time.sleep(_STOP_IN_USE_POLL_S)


@contextmanager
def in_use(name: str) -> Iterator[None]:
    """Mark a VM as having an in-flight caller, for the duration of `with`."""
    with _vms_lock:
        _in_use[name] = _in_use.get(name, 0) + 1
    try:
        yield
    finally:
        with _vms_lock:
            count = _in_use.get(name, 0) - 1
            if count <= 0:
                _in_use.pop(name, None)
            else:
                _in_use[name] = count


def _lookup(name: str) -> VM:
    with _vms_lock:
        vm = _vms.get(name)
        if vm is None:
            known = ", ".join(_vms) or "none"
            raise KeyError(f"no VM named {name!r} (running VMs: {known})")
        return vm


def get_vm(name: str) -> VM:
    vm = _lookup(name)
    if not vm.running:
        raise RuntimeError(
            f"VM {name!r} has exited (code {vm.proc.returncode}). "
            f"Last serial output:\n{tail(vm.serial_text(), 15)}"
        )
    return vm


def get_vm_any(name: str) -> VM:
    """Like get_vm, but returns an exited VM instead of raising.

    For read-only introspection that doesn't need a live QMP connection -
    qemu_serial reads a log file off disk, so it works just as well after
    the VM has died, and that's often exactly when it's needed most (to
    see what the guest printed right before a crash).
    """
    return _lookup(name)


def list_vms() -> list[VM]:
    with _vms_lock:
        return list(_vms.values())


def reap_dead() -> list[str]:
    """Drop exited VMs from the registry and free their resources.

    A VM that exits on its own (guest panic, or `quit` sent via the
    qemu_qmp escape hatch) has no `qemu_stop` call to trigger cleanup, so
    without this its qmp/serial_console handles and workdir leak until
    someone notices and stops it explicitly. Called opportunistically from
    boot() and qemu_list so dead entries get cleaned up on their own.

    Waits (briefly, best-effort/bounded - same as stop()) for each dead
    name's _in_use count to clear before closing its handles, so a
    qemu_qmp/qemu_serial_send/poll-loop caller that's still mid-flight
    against a VM that just exited on its own gets a clean error from its
    own next read/write instead of a raw AttributeError from a handle
    closed out from under it.
    """
    with _vms_lock:
        dead = [name for name, vm in _vms.items() if not vm.running]
        stale_vms = [(name, _vms.pop(name)) for name in dead]
    for name, stale in stale_vms:
        if stale.max_runtime_timer is not None:
            stale.max_runtime_timer.cancel()
        _wait_until_not_in_use(name)
        stale.qmp.close()
        stale.serial_console.close()
        shutil.rmtree(stale.workdir, ignore_errors=True)
    return dead


def tail(text: str, lines: int) -> str:
    return "\n".join(text.splitlines()[-lines:])


def _auto_stop_on_timeout(name: str, booted_vm: "VM") -> None:
    """max_runtime_s timer callback: force-stop booted_vm if it's still the
    VM registered under `name`.

    Runs on a background Timer thread, so it must not kill the wrong VM if
    this one was already stopped (and reaped) and a different VM later
    booted under the same name - stop()'s own identity check (passing
    _expected_vm) makes that atomic with the registry lookup it already
    does, instead of racing a separate check-then-act here.
    """
    try:
        stop(name, force=True, _expected_vm=booted_vm)
    except KeyError:
        # Already stopped/reaped (by qemu_stop, or reap_dead() noticing it
        # exited on its own) before the timer fired, or the name was reused
        # by a different VM in the meantime - both benign, nothing to do.
        pass


def boot(
    name: str,
    arch: str,
    memory_mb: int,
    iso: str | None,
    kernel: str | None,
    append: str | None,
    initrd: str | None,
    disk: str | None,
    extra_args: str | None,
    machine: str | None = None,
    smp: int | None = None,
    smp_cores: int | None = None,
    smp_threads: int | None = None,
    smp_sockets: int | None = None,
    smp_maxcpus: int | None = None,
    accel: str | None = None,
    cpu: str | None = None,
    hostfwd: str | None = None,
    no_reboot: bool = False,
    no_shutdown: bool = False,
    qmp_connect_timeout_s: float = 20.0,
    qmp_read_timeout_s: float = 15.0,
    max_runtime_s: float | None = None,
    vnc_display: int | None = None,
) -> VM:
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise ValueError(
            f"invalid VM name {name!r}: must be non-empty with no path separators "
            "(it names a temp directory and the QEMU -name flag)"
        )
    if memory_mb <= 0:
        raise ValueError(
            f"invalid memory_mb {memory_mb!r}: must be a positive number of megabytes"
        )
    if smp is not None and smp <= 0:
        raise ValueError(f"invalid smp {smp!r}: must be a positive number of CPUs")
    for _topology_name, _topology_val in (
        ("smp_cores", smp_cores), ("smp_threads", smp_threads),
        ("smp_sockets", smp_sockets), ("smp_maxcpus", smp_maxcpus),
    ):
        if _topology_val is not None and _topology_val <= 0:
            raise ValueError(
                f"invalid {_topology_name} {_topology_val!r}: must be a positive integer"
            )
    hostfwd_rules: list[str] = []
    if hostfwd is not None:
        hostfwd_rules = parse_hostfwd(hostfwd)
    if (append or initrd) and not kernel:
        culprit = "append" if append else "initrd"
        raise ValueError(
            f"invalid {culprit}: given without kernel - QEMU rejects "
            "-append/-initrd on the command line without -kernel"
        )
    if qmp_connect_timeout_s <= 0:
        raise ValueError(
            f"invalid qmp_connect_timeout_s {qmp_connect_timeout_s!r}: must be positive"
        )
    if qmp_read_timeout_s <= 0:
        raise ValueError(
            f"invalid qmp_read_timeout_s {qmp_read_timeout_s!r}: must be positive "
            "(socket.settimeout rejects non-positive values with a raw ValueError, "
            "which would otherwise escape uncaught after QEMU is already running)"
        )
    if max_runtime_s is not None and max_runtime_s <= 0:
        raise ValueError(
            f"invalid max_runtime_s {max_runtime_s!r}: must be a positive number of seconds"
        )
    if vnc_display is not None and not (0 <= vnc_display <= 65535 - _VNC_BASE_PORT):
        raise ValueError(
            f"invalid vnc_display {vnc_display!r}: must be a non-negative integer with "
            f"{_VNC_BASE_PORT} + vnc_display <= 65535 (QEMU's \"-vnc :N\" listens on "
            f"TCP port {_VNC_BASE_PORT}+N)"
        )
    extra_argv: list[str] = []
    if extra_args:
        try:
            extra_argv = shlex.split(extra_args, posix=(os.name != "nt"))
        except ValueError as e:
            raise ValueError(f"invalid extra_args {extra_args!r}: {e}") from None
    _check_extra_args_conflicts(
        extra_argv, machine=machine, iso=iso, kernel=kernel, append=append,
        initrd=initrd, disk=disk, smp=smp, smp_cores=smp_cores, smp_threads=smp_threads,
        smp_sockets=smp_sockets, smp_maxcpus=smp_maxcpus, accel=accel, cpu=cpu,
        hostfwd=hostfwd, no_reboot=no_reboot, no_shutdown=no_shutdown,
        vnc_display=vnc_display,
    )

    # Same -drive scan _running_vm_using_disk() does on a registered VM's
    # cmdline, run here on the argv this call is about to launch - see
    # _booting_disk_paths.
    boot_disk_paths = _drive_file_realpaths(
        (["-drive", f"file={disk}"] if disk else []) + extra_argv
    )

    reap_dead()
    with _vms_lock:
        stale = _vms.get(name)
        if stale is not None and stale.running:
            raise RuntimeError(f"a VM named {name!r} is already running - stop it first")
        if name in _booting:
            raise RuntimeError(
                f"a VM named {name!r} is already being booted by a concurrent call"
            )
        _booting.add(name)
        for drive_path in boot_disk_paths:
            _booting_disk_paths[drive_path] = name

    try:
        if not (iso or kernel or disk):
            raise ValueError("nothing to boot: give at least one of iso, kernel, disk")
        for label, p in (("iso", iso), ("kernel", kernel), ("initrd", initrd), ("disk", disk)):
            if p and not os.path.isfile(p):
                raise FileNotFoundError(f"{label} not found: {p}")

        qemu = find_qemu(arch)

        for rule in hostfwd_rules:
            match = _HOSTFWD_RE.match(rule)
            assert match is not None  # parse_hostfwd already validated every rule
            if match.group("hostport") != "auto":
                _check_hostfwd_port_free(match)
        if vnc_display is not None:
            _check_vnc_display_free(vnc_display)

        last_error: RuntimeError | None = None
        for _attempt in range(_MAX_PORT_CONFLICT_RETRIES):
            port = _free_port()
            serial_port = _free_port()
            # Resolved fresh every attempt, same as port/serial_port above -
            # an "auto" rule gets its own newly-bound-then-released free port
            # each retry rather than reusing one from a failed attempt.
            resolved_hostfwd_rules = [_resolve_hostfwd_rule(rule) for rule in hostfwd_rules]
            workdir = tempfile.mkdtemp(prefix=f"qemu-mcp-{name}-")
            serial_path = os.path.join(workdir, "serial.log")
            qemu_log = os.path.join(workdir, "qemu.log")

            args = [
                qemu,
                "-name", name,
                "-m", str(memory_mb),
                "-display", "none",
                "-qmp", f"tcp:127.0.0.1:{port},server,nowait",
                *chardev_args(serial_path, serial_port),
            ]
            if machine:
                args += ["-M", machine]
            if vnc_display is not None:
                # Independent of "-display none" above, not a replacement for
                # it - confirmed against QEMU's own system/vl.c: "-vnc" has
                # its own case in the option-parsing switch (vnc_parse() +
                # display_remote++), entirely separate from the -display
                # option's own parse_display()/dpy state, so the two coexist
                # rather than one overriding the other.
                args += ["-vnc", f":{vnc_display}"]
            smp_parts = []
            if smp:
                smp_parts.append(str(smp))
            if smp_cores:
                smp_parts.append(f"cores={smp_cores}")
            if smp_threads:
                smp_parts.append(f"threads={smp_threads}")
            if smp_sockets:
                smp_parts.append(f"sockets={smp_sockets}")
            if smp_maxcpus:
                smp_parts.append(f"maxcpus={smp_maxcpus}")
            if smp_parts:
                args += ["-smp", ",".join(smp_parts)]
            if accel:
                args += ["-accel", accel]
            if cpu:
                args += ["-cpu", cpu]
            if no_reboot:
                args += ["-no-reboot"]
            if no_shutdown:
                args += ["-no-shutdown"]
            if resolved_hostfwd_rules:
                hostfwd_opts = ",".join(f"hostfwd={rule}" for rule in resolved_hostfwd_rules)
                args += [
                    "-netdev", f"user,id={_HOSTFWD_NETDEV_ID},{hostfwd_opts}",
                    "-device", f"{_HOSTFWD_NIC_MODEL},netdev={_HOSTFWD_NETDEV_ID}",
                ]
            if iso:
                args += ["-cdrom", iso, "-boot", "d"]
            if kernel:
                args += ["-kernel", kernel]
            if append:
                args += ["-append", append]
            if initrd:
                args += ["-initrd", initrd]
            if disk:
                args += ["-drive", f"file={disk},format={disk_format(disk)}"]
            args += extra_argv

            with open(qemu_log, "w", encoding="utf-8") as log:
                proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            # subprocess.Popen dup2's the fd into the child before returning, so the
            # child keeps writing to qemu_log after this parent-side handle closes -
            # closing here (instead of leaving it open for the VM's whole lifetime,
            # unclosed even by vm.stop()) avoids leaking one fd per successful boot.

            try:
                qmp = QMPClient(port, connect_timeout=qmp_connect_timeout_s, read_timeout=qmp_read_timeout_s)
            except QMPError:
                if proc.poll() is not None:
                    with open(qemu_log, encoding="utf-8", errors="replace") as f:
                        detail = f.read().strip()
                    shutil.rmtree(workdir, ignore_errors=True)
                    last_error = RuntimeError(
                        f"QEMU exited immediately (code {proc.returncode}):\n{detail}"
                    )
                    if "address already in use" in detail.lower():
                        # _free_port() binds an ephemeral socket only to immediately
                        # close it and hand the now-freed port number to QEMU - between
                        # that close() and QEMU's own bind(), something else (another
                        # concurrent qemu_boot, or an unrelated process) can grab the
                        # same port first. Retry with a fresh pair of ports instead of
                        # surfacing what looks like a random, non-reproducible failure.
                        continue
                    raise last_error from None
                proc.kill()
                proc.wait()
                shutil.rmtree(workdir, ignore_errors=True)
                raise
            else:
                # Reports the resolved rules (real port numbers substituted for
                # any "auto") rather than echoing the caller's own hostfwd
                # string verbatim - a caller that asked for "auto" needs to see
                # which port was actually picked, in qemu_boot's confirmation
                # message and qemu_list, not the literal word "auto" back.
                resolved_hostfwd = ",".join(resolved_hostfwd_rules) if resolved_hostfwd_rules else None
                vm = VM(
                    name=name, proc=proc, qmp=qmp, workdir=workdir,
                    serial_path=serial_path, serial_console=SerialConsole(serial_port),
                    qemu_log=qemu_log, cmdline=args, arch=arch, machine=machine,
                    hostfwd=resolved_hostfwd, vnc_display=vnc_display,
                    max_runtime_s=max_runtime_s,
                )
                with _vms_lock:
                    _vms[name] = vm
                if max_runtime_s is not None:
                    timer = threading.Timer(max_runtime_s, _auto_stop_on_timeout, args=(name, vm))
                    timer.daemon = True
                    vm.max_runtime_timer = timer
                    timer.start()
                return vm

        assert last_error is not None
        raise last_error
    finally:
        with _vms_lock:
            _booting.discard(name)
            for drive_path in boot_disk_paths:
                if _booting_disk_paths.get(drive_path) == name:
                    del _booting_disk_paths[drive_path]


def stop(
    name: str,
    force: bool,
    graceful_timeout_s: float = 10.0,
    kill_timeout_s: float = 3.0,
    _expected_vm: "VM | None" = None,
) -> str:
    """Stop the VM registered as `name`.

    _expected_vm is for max_runtime_s's timer callback only: when given,
    stop() is a no-op (raises KeyError, same as an unknown name) unless
    _expected_vm is exactly the VM currently registered under `name` - so a
    stale timer from a VM that was already stopped (and whose name was
    reused by a later, unrelated boot()) can't kill that later VM instead.
    The lookup and identity check happen under the same _vms_lock acquisition,
    so there's no separate check-then-act window for a concurrent boot()/
    stop() to land in between.
    """
    if graceful_timeout_s <= 0:
        raise ValueError(
            f"invalid graceful_timeout_s {graceful_timeout_s!r}: must be positive"
        )
    if kill_timeout_s <= 0:
        raise ValueError(f"invalid kill_timeout_s {kill_timeout_s!r}: must be positive")
    with _vms_lock:
        vm = _vms.get(name)
        if vm is None or (_expected_vm is not None and vm is not _expected_vm):
            raise KeyError(f"no VM named {name!r}")
    if vm.max_runtime_timer is not None:
        vm.max_runtime_timer.cancel()
    outcome = "already exited"
    if vm.running:
        if not force:
            try:
                vm.qmp.command("system_powerdown")
                outcome = "ACPI powerdown"
            except QMPError:
                force = True
            else:
                # Only wait for a graceful shutdown if the powerdown request
                # actually reached the guest - if the QMP command itself
                # failed, the guest was never asked to shut down, so waiting
                # here just burns the full grace period before falling back
                # to a kill.
                poll_interval_s = 0.25
                polls = max(1, int(graceful_timeout_s / poll_interval_s))
                for _ in range(polls):
                    if not vm.running:
                        break
                    time.sleep(poll_interval_s)
        if vm.running:
            try:
                vm.qmp.command("quit")
            except QMPError:
                pass
            try:
                vm.proc.wait(timeout=kill_timeout_s)
            except subprocess.TimeoutExpired:
                vm.proc.kill()
                vm.proc.wait()
            outcome = "killed" if force else "ACPI ignored, killed"
    # By now the VM is no longer running (or never was), so any in-flight
    # qemu_wait_serial/qemu_wait_screen/qemu_screenshot/qemu_qmp/
    # qemu_serial_send call against it should notice on its own very next
    # poll/read/write and return cleanly. Wait briefly for that before
    # closing qmp/serial_console or removing workdir out from under it -
    # see _wait_until_not_in_use's own docstring for why this is
    # best-effort/bounded, not a guarantee.
    _wait_until_not_in_use(name)
    vm.qmp.close()
    vm.serial_console.close()
    with _vms_lock:
        # Identity-checked, not a bare pop(name, None): _wait_until_not_in_use
        # above can take a few seconds, long enough for a concurrent boot()
        # to reuse this same name in the meantime (reap_dead() or this very
        # call already made `name` look free the moment this VM stopped
        # running) and register its own, unrelated VM under it. A bare pop
        # would delete that new VM's registry entry out from under it -
        # still running, but now untracked by qemu_list/qemu_stop forever -
        # instead of only ever removing the VM this call actually stopped.
        if _vms.get(name) is vm:
            del _vms[name]
    shutil.rmtree(vm.workdir, ignore_errors=True)
    return outcome
