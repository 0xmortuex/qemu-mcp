"""qemu-mcp: an MCP server that lets an AI agent boot and drive QEMU VMs."""

from __future__ import annotations

import functools
import io
import json
import os
import shlex
import tempfile
import time
from collections.abc import Callable
from typing import Any, TypeVar

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ResourceNotFoundError, ToolError
from mcp.types import ToolAnnotations

from . import keys as keymod
from . import mouse as mousemod
from . import screen as screenmod
from . import snapshot as snapmod
from . import vm as vmmod
from .qmp import QMPError
from .serial import SerialError

mcp = MCPServer(
    "qemu",
    instructions=(
        "Boot and drive QEMU virtual machines: boot an ISO/kernel/disk, "
        "type into the guest, take screenshots, read the serial console, "
        "and wait for boot markers. Typical loop: qemu_boot -> "
        "qemu_wait_serial or a short pause -> qemu_screenshot -> "
        "qemu_type / qemu_key -> qemu_screenshot -> qemu_stop. "
        "Screenshots show the guest's VGA display even though the VM "
        "runs headless."
    ),
)

F = TypeVar("F", bound=Callable[..., Any])

# Failures an agent can act on ("no VM named X", "VM has exited. Last serial
# output: ...", "qemu-system-foo not found. Found on this system: ..."). The
# MCP server only forwards a ToolError's message to the client - anything
# else arrives as a bare "Error executing tool X" - so these are re-raised as
# ToolError with their text intact. QMPError is a RuntimeError.
_EXPECTED = (KeyError, ValueError, FileNotFoundError, RuntimeError, SerialError, OSError)


def tool(*, read_only: bool, destructive: bool, idempotent: bool,
         open_world: bool) -> Callable[[F], F]:
    """Register fn as an MCP tool with all four behaviour hints stated.

    The hints are required so no tool can be added without saying what it
    does to the world: clients use them to decide when to ask the user
    first. tests/test_tool_hints.py pins every tool's values.
    """
    annotations = ToolAnnotations(read_only_hint=read_only, destructive_hint=destructive,
                                  idempotent_hint=idempotent, open_world_hint=open_world)

    def register(fn: F) -> F:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return fn(*args, **kwargs)
            except _EXPECTED as e:
                # KeyError's str() wraps the message in quotes; use the raw text.
                msg = e.args[0] if isinstance(e, KeyError) and e.args else str(e)
                raise ToolError(str(msg)) from e

        mcp.tool(annotations=annotations)(wrapper)
        return fn

    return register


# Destructive: boot() reaps VMs that already exited, deleting their workdir,
# serial log included. Open world: extra_args can attach anything QEMU can
# reach, and QEMU's default user-mode NIC gives the guest the network.
@tool(read_only=False, destructive=True, idempotent=False, open_world=True)
def qemu_boot(
    name: str,
    iso: str | None = None,
    kernel: str | None = None,
    append: str | None = None,
    initrd: str | None = None,
    disk: str | None = None,
    arch: str = "x86_64",
    memory_mb: int = 256,
    extra_args: str | None = None,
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
) -> str:
    """Boot a QEMU VM headless and register it under `name`.

    name identifies this VM in all later calls (qemu_screenshot, qemu_stop,
    etc.) - it must be non-empty and contain no "/" or "\\" (it also names a
    temp directory and is passed to QEMU's -name flag).
    Provide at least one of: iso (bootable CD image), kernel (multiboot/bzImage,
    optionally with append/initrd), or disk (raw or qcow2 disk image, auto-detected;
    qcow2 is required for qemu_snapshot_save/qemu_snapshot_load). append/initrd
    require kernel to also be given - QEMU itself rejects -append/-initrd
    without -kernel, so this is checked up front with a clear ValueError.
    Each of iso,
    kernel, initrd, and disk, if given, must already exist on disk - qemu_boot
    checks with a clear FileNotFoundError naming the param and path before any
    QEMU process starts, rather than letting a typo surface later as an opaque
    "QEMU exited immediately" failure; qemu_boot never creates a disk image for
    you, so disk must point at an existing image file. memory_mb must
    be positive. arch picks the
    qemu-system-<arch> binary (x86_64, i386, aarch64, riscv64...) and, like
    name, must contain no "/" or "\\" and not be "." or "..". machine is
    passed as QEMU's -M and is required on some archs - aarch64 and riscv64
    have no default machine and need e.g. machine="virt". smp sets the number
    of virtual CPUs (QEMU -smp), for testing SMP-aware guest code; must be
    positive when given. smp_cores/smp_threads/smp_sockets/smp_maxcpus add
    QEMU's -smp CPU-topology qualifiers (cores=/threads=/sockets=/maxcpus=)
    onto the same -smp flag instead of a flat count - for guest code that
    cares about socket/core/thread shape (ACPI MADT entries, CPUID topology
    leaves, per-socket vs. per-core scheduling), not just a total vCPU
    number. Each must be positive when given; any of them (with or without
    smp itself) causes -smp to be emitted. accel is passed as QEMU's -accel (e.g. "kvm",
    "kvm:tcg" to fall back to software emulation if KVM isn't available,
    "hvf"/"hvf:tcg" on macOS, "whpx:tcg" on Windows) to opt into hardware
    acceleration; left unset, QEMU defaults to TCG (software emulation),
    which is correct but slow for anything beyond a trivial kernel. There's
    no host-capability probe for this - if the requested accelerator isn't
    available, QEMU itself fails immediately and that failure (including
    QEMU's own explanation) is surfaced the same way any other immediate
    boot failure is, in the raised error. cpu is passed as QEMU's -cpu
    (e.g. "qemu64,+avx", "max", "host" when accel="kvm"/"hvf") to select or
    customize the emulated CPU model - useful for testing guest code against
    a specific feature set (SSE4, AVX, a particular vendor's quirks) rather
    than whatever QEMU defaults to for the arch. extra_args is passed
    to QEMU verbatim, e.g. "-netdev user,id=n0 -device rtl8139,netdev=n0"
    (must be valid shell-style quoting, e.g. no unbalanced quotes). extra_args
    may not contain a flag qemu_boot already sets itself: -name, -m, -display,
    -qmp always; -M/-machine, -cdrom/-boot, -kernel, -append, -initrd, -smp,
    -accel, -cpu, -no-reboot, -no-shutdown when the corresponding param above
    is also given (-smp collides when smp or any of the smp_* topology
    params is given).
    -drive is exempt from this check even when disk is given - QEMU allows
    repeated -drive flags, so extra_args can add further disks, e.g.
    extra_args="-drive file=data.img,format=raw" for a second drive alongside
    disk (pointing extra_args's -drive at the same file as disk will still
    fail, but as a QEMU image-locking error at boot, not a pre-flight one).
    -chardev/-serial are similarly exempt except for the exact chardev
    qemu_boot's own serial console uses (id=serial0 / chardev:serial0) -
    extra_args can add an unrelated -chardev or a second -serial (e.g. a
    COM2 backed by another chardev) freely, but reusing id=serial0 or
    pointing another -serial at chardev:serial0 is rejected, since that's
    the pair qemu_serial/qemu_serial_send depend on.
    hostfwd is a convenience for reaching a guest service (SSH, a web server
    under test) from the host, without needing QEMU-specific NIC/chipset
    knowledge: give it QEMU's hostfwd rule, e.g. hostfwd="tcp::2222-:22" to
    forward host port 2222 to guest port 22, and qemu_boot adds the
    "-netdev user,id=net0,hostfwd=..." / "-device e1000,netdev=net0" pair
    for you (the guest needs its own driver for an e1000 NIC - most
    general-purpose OSes, Linux included, have one built in). Must look
    like [tcp|udp]:[hostaddr]:hostport-[guestaddr]:guestport. To forward more
    than one port, give a comma-separated list of rules, e.g.
    hostfwd="tcp::2222-:22,tcp::8080-:80" - QEMU's -netdev user accepts
    hostfwd= multiple times on one netdev, so both land on the same
    net0/e1000 pair instead of needing a second NIC - two rules claiming the
    same host port (e.g. "tcp::2222-:22,tcp::2222-:80") are rejected up
    front rather than each passing the pre-flight port-free probe below.
    Each rule's host port and guest port must be 0-65535. A rule's host port
    may also be the literal "auto" (e.g. "tcp::auto-:22") to have qemu_boot
    pick a free port itself, the same way it already does for the QMP/
    serial ports - useful when the caller doesn't care which host port is
    used, just that it's free; multiple "auto" rules each get their own
    port. The port actually chosen is reported back in this tool's return
    value and in qemu_list's hostfwd= note, not the literal word "auto".
    no_reboot/no_shutdown map to QEMU's -no-reboot/-no-shutdown flags: without
    them, a guest kernel panic that triggers a triple fault or ACPI shutdown
    immediately restarts or exits the emulated machine, so by the time
    qemu_wait_serial/qemu_screenshot gets to look, the crash screen or last
    serial output is already gone. no_reboot halts QEMU instead of resetting
    on a triple fault or guest-initiated reboot; no_shutdown halts QEMU
    instead of exiting on a guest-initiated poweroff, leaving the VM frozen
    (still shown by qemu_list, still inspectable via qemu_screenshot/qemu_serial,
    then stoppable with qemu_stop) for a post-mortem look instead of
    disappearing. Both default to False (QEMU's own default behavior) and
    take no value - they're bare flags, no validation needed.
    -netdev/-device
    are similarly exempt from the extra_args conflict check except for the
    exact netdev hostfwd's own NIC uses (id=net0 / netdev=net0) - extra_args
    can add an unrelated NIC (e.g. for testing a guest driver) freely, but
    reusing id=net0 or pointing a -device at netdev=net0 is rejected.
    hostfwd's host port is probed pre-flight (a bind attempt on that exact
    port/address) so a collision - two VMs sharing a hostfwd port, or an
    unrelated process already bound to it - raises a clear ValueError
    naming the port instead of surfacing as QEMU's own confusing
    bind-failure output through the generic "QEMU exited immediately" path.
    qmp_connect_timeout_s bounds how long to retry connecting to QEMU's QMP
    socket after launch (raise it on a slow/loaded host where QEMU's first
    launch is slow, e.g. under AV scanning). qmp_read_timeout_s bounds how
    long any single QMP command (including ones issued by other qemu_* tools
    for this VM, like qemu_qmp or qemu_snapshot_save) waits for a response -
    raise it if you expect a command that can legitimately run long. Both
    timeouts must be positive.
    max_runtime_s, if given, force-stops the VM (same as qemu_stop(force=True))
    that many seconds after it boots - a safety net against a VM an agent
    boots and then forgets to qemu_stop, which otherwise keeps its QEMU
    process, QMP/serial ports, and workdir alive forever. Calling qemu_stop
    yourself before the deadline cancels it. Must be positive when given.
    The VM keeps running until qemu_stop; serial output is captured continuously.
    vnc_display, if given, adds QEMU's "-vnc :<n>" so a human (or another
    tool) can watch the guest live over VNC instead of polling qemu_screenshot/
    qemu_wait_screen's one-shot dumps - connect a VNC client to this host on
    TCP port 5900+vnc_display (e.g. vnc_display=5 -> port 5905). This runs
    alongside the headless "-display none" qemu_boot always sets, not instead
    of it - QEMU treats "-vnc" as an independent remote-display backend, so
    both are active at once. Must be a non-negative integer, with
    5900+vnc_display <= 65535. Like hostfwd's host port, vnc_display is
    probed pre-flight (a bind attempt on its TCP port) so a collision - two
    VMs sharing a display number, or an unrelated VNC server already bound
    to it - raises a clear ValueError instead of QEMU's own confusing
    bind-failure output.
    """
    vm = vmmod.boot(
        name, arch, memory_mb, iso, kernel, append, initrd, disk, extra_args, machine, smp,
        smp_cores=smp_cores, smp_threads=smp_threads, smp_sockets=smp_sockets,
        smp_maxcpus=smp_maxcpus, accel=accel, cpu=cpu, hostfwd=hostfwd,
        no_reboot=no_reboot, no_shutdown=no_shutdown,
        qmp_connect_timeout_s=qmp_connect_timeout_s, qmp_read_timeout_s=qmp_read_timeout_s,
        max_runtime_s=max_runtime_s, vnc_display=vnc_display,
    )
    machine_note = f", -M {machine}" if machine else ""
    smp_bits = [str(smp)] if smp else []
    smp_bits += [f"cores={smp_cores}"] if smp_cores else []
    smp_bits += [f"threads={smp_threads}"] if smp_threads else []
    smp_bits += [f"sockets={smp_sockets}"] if smp_sockets else []
    smp_bits += [f"maxcpus={smp_maxcpus}"] if smp_maxcpus else []
    smp_note = f", -smp {','.join(smp_bits)}" if smp_bits else ""
    accel_note = f", -accel {accel}" if accel else ""
    cpu_note = f", -cpu {cpu}" if cpu else ""
    hostfwd_note = f", hostfwd={vm.hostfwd}" if vm.hostfwd else ""
    no_reboot_note = ", -no-reboot" if no_reboot else ""
    no_shutdown_note = ", -no-shutdown" if no_shutdown else ""
    max_runtime_note = f", auto-stops in {max_runtime_s:g}s" if max_runtime_s else ""
    # 5900 here matches vm.py's own _VNC_BASE_PORT (QEMU's "-vnc :N" -> TCP
    # port 5900+N convention) - not imported since it's that module's
    # private constant, same as every other note above building its string
    # from this function's own params rather than reaching into vm.py state.
    vnc_note = f", VNC on :{vnc_display} (port {5900 + vnc_display})" if vnc_display is not None else ""
    return (
        f"VM {name!r} booted (pid {vm.proc.pid}, {arch}, {memory_mb} MB"
        f"{machine_note}{smp_note}{accel_note}{cpu_note}{hostfwd_note}"
        f"{no_reboot_note}{no_shutdown_note}{max_runtime_note}{vnc_note}).\n"
        f"Serial log: {vm.serial_path}\n"
        f"Next: qemu_wait_serial for a boot marker, or qemu_screenshot to see the display."
    )


# QMP returns before a screendump's file write is guaranteed visible, so
# every screendump-based tool polls os.path.getsize for up to this long
# before giving up.
_SCREENDUMP_POLLS = 20
_SCREENDUMP_POLL_INTERVAL_S = 0.05


def _await_screendump_write(ppm: str, vm: vmmod.VM, name: str) -> None:
    """Wait for a just-issued screendump to actually write `ppm`.

    Only raises when the guest is still running and the file is still
    empty after the full poll window - a VM that exited mid-screendump is
    left for the caller to handle (qemu_screenshot and qemu_wait_screen
    report that differently), same as before this helper existed. Without
    this, a screendump that's simply slow to land (heavy guest load, slow
    host disk I/O) left an empty .ppm that load_frame/PIL.Image.open then
    failed on with an opaque "cannot identify image file" error instead of
    a clear one naming what actually happened.
    """
    for _ in range(_SCREENDUMP_POLLS):
        if os.path.getsize(ppm) > 0:
            return
        time.sleep(_SCREENDUMP_POLL_INTERVAL_S)
    if vm.running:
        raise RuntimeError(
            f"screendump for VM {name!r} produced no data within "
            f"{_SCREENDUMP_POLLS * _SCREENDUMP_POLL_INTERVAL_S:.1f}s - the guest "
            "may be under heavy load, or this host's disk I/O may be unusually slow"
        )


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def qemu_screenshot(name: str) -> Image:
    """Capture the VM's display as a PNG image.

    Works headless - the guest's VGA framebuffer is captured via QMP
    screendump. Use it to see boot screens, kernel panics, GUIs, or a
    text console that doesn't write to serial. Raises a clear error
    (instead of an opaque image-decoding failure) if the VM exits while
    the screendump is in flight, or if the screendump simply never
    produces data in time.
    """
    from PIL import Image as PILImage

    vm = vmmod.get_vm(name)
    with vmmod.in_use(name):
        fd, ppm = tempfile.mkstemp(suffix=".ppm", dir=vm.workdir)
        os.close(fd)
        try:
            vm.qmp.command("screendump", filename=ppm)
            _await_screendump_write(ppm, vm, name)
            if not vm.running:
                raise RuntimeError(
                    f"VM {name!r} exited while taking a screenshot "
                    f"(code {vm.proc.returncode})"
                )
            with PILImage.open(ppm) as im:
                buf = io.BytesIO()
                im.save(buf, format="PNG")
            return Image(data=buf.getvalue(), format="png")
        finally:
            # Normally still there - vmmod.in_use above makes qemu_stop wait
            # for this block to finish before it rmtree's the workdir - but
            # that wait is best-effort/bounded, so tolerate it already being
            # gone rather than masking the real result with a FileNotFoundError.
            try:
                os.remove(ppm)
            except OSError:
                pass


# Keystrokes can do anything the guest allows, including deleting its files.
@tool(read_only=False, destructive=True, idempotent=False, open_world=False)
def qemu_type(name: str, text: str, delay_ms: int = 35) -> str:
    """Type text into the guest as keyboard input. "\\n" presses Enter.

    Handles US-layout characters including shifted symbols. delay_ms is the
    gap between keystrokes - raise it (e.g. 80) if the guest drops
    characters during early boot. Must be non-negative.
    """
    if delay_ms < 0:
        raise ValueError(f"invalid delay_ms {delay_ms!r}: must be non-negative")
    vm = vmmod.get_vm(name)
    # Translate everything first: failing on character 7 after sending 6
    # would leave a half-typed command in the guest.
    keystrokes = [keymod.char_to_keys(ch) for ch in text]
    with vmmod.in_use(name):
        for qcodes in keystrokes:
            vm.qmp.command(
                "send-key",
                keys=[{"type": "qcode", "data": q} for q in qcodes],
            )
            time.sleep(delay_ms / 1000)
    return f"typed {len(text)} characters into {name!r}"


@tool(read_only=False, destructive=True, idempotent=False, open_world=False)
def qemu_key(name: str, combo: str) -> str:
    """Press a key or chord: "enter", "esc", "f12", "ctrl-alt-f2", "ctrl-c"...

    Parts are joined with "-" and pressed together. A literal "-" key is
    written "--" (e.g. "ctrl--" for ctrl + minus); a stray leading or
    trailing "-" ("-ctrl", "ctrl-") raises instead of being silently
    dropped. Use qemu_type for plain text. "sysrq" sends the Linux Magic
    SysRq key (e.g. "alt-sysrq-s" to sync disks, "alt-sysrq-c" to force a
    crash dump on a guest kernel built with CONFIG_MAGIC_SYSRQ).
    """
    vm = vmmod.get_vm(name)
    qcodes = keymod.parse_combo(combo)
    with vmmod.in_use(name):
        vm.qmp.command("send-key", keys=[{"type": "qcode", "data": q} for q in qcodes])
    return f"pressed {combo} in {name!r}"


@tool(read_only=False, destructive=True, idempotent=False, open_world=False)
def qemu_mouse(name: str, x: float, y: float, button: str | None = None) -> str:
    """Move the absolute pointer and optionally click.

    x and y are fractions of the screen width/height (0.0 = left/top, 1.0 =
    right/bottom) - read them off a qemu_screenshot. button is "left",
    "right", or "middle" for a full click at that position; "wheel-up",
    "wheel-down", "wheel-left", or "wheel-right" to scroll a scrollable
    widget under the pointer instead; or "side"/"extra" for a 5-button
    mouse's extra side buttons (needs the guest's PS/2 mouse driver in IMEX
    mode to see them). Omit button to just move the pointer. Needs the
    guest to have an absolute pointer (USB tablet or PS/2 mouse) to track
    it - most GUIs have one by default.
    """
    vm = vmmod.get_vm(name)
    events = mousemod.click_events(x, y, button) if button else mousemod.move_events(x, y)
    with vmmod.in_use(name):
        vm.qmp.command("input-send-event", events=events)
    action = f"clicked {button}" if button else "moved"
    return f"{action} at ({x:.2f}, {y:.2f}) in {name!r}"


# Pausing/resuming doesn't lose guest state (unlike qemu_stop) and ends in
# the same place if called again, so neither is destructive.
@tool(read_only=False, destructive=False, idempotent=True, open_world=False)
def qemu_pause(name: str) -> str:
    """Pause the VM's execution (QMP `stop`) without exiting QEMU.

    The guest's CPUs stop running - RAM and device state stay exactly as
    they are until qemu_resume. Useful for inspecting a VM (qemu_screenshot,
    qemu_qmp query-*) without guest time advancing while you look, or for
    pairing with qemu_snapshot_save to get a guaranteed-consistent
    snapshot instead of one taken mid-instruction. qemu_stop still works
    on a paused VM.
    """
    vm = vmmod.get_vm(name)
    with vmmod.in_use(name):
        vm.qmp.command("stop")
    return f"paused {name!r}"


@tool(read_only=False, destructive=False, idempotent=True, open_world=False)
def qemu_resume(name: str) -> str:
    """Resume a VM previously paused with qemu_pause (QMP `cont`).

    A no-op (still returns success) if the VM wasn't paused.
    """
    vm = vmmod.get_vm(name)
    with vmmod.in_use(name):
        vm.qmp.command("cont")
    return f"resumed {name!r}"


def _hmp_result(success_message: str, output: Any) -> str:
    """Turn a human-monitor-command reply into a tool result.

    QMP's human-monitor-command always returns 200 OK with whatever the HMP
    command would have printed to the monitor as its return string - it does
    not raise a QMP error for a failure like "Device does not support
    snapshots" or "not enough space", so a caller that ignores the return
    value reports success even when QEMU didn't do anything. savevm/loadvm
    print nothing on success, so any non-empty output is treated as an
    error/warning and surfaced instead of the success message.
    """
    text = str(output).strip() if output else ""
    if text:
        return f"{success_message} may have FAILED - QEMU said: {text}"
    return success_message


# Saving again under an existing tag overwrites that snapshot.
@tool(read_only=False, destructive=True, idempotent=False, open_world=False)
def qemu_snapshot_save(name: str, tag: str) -> str:
    """Save a full VM snapshot (RAM + device state) under `tag`.

    Uses QEMU's internal savevm mechanism, which stores the snapshot inside
    the disk image itself - the VM's disk must be qcow2 (raw images do not
    support internal snapshots). Saving again with the same tag overwrites
    it. tag may only contain letters, digits, '.', '_', '-'.
    """
    vm = vmmod.get_vm(name)
    with vmmod.in_use(name):
        output = vm.qmp.command(
            "human-monitor-command", **{"command-line": snapmod.save_command_line(tag)}
        )
    return _hmp_result(f"saved snapshot {tag!r} for VM {name!r}", output)


# Discards the VM's current state. Loading the same tag twice ends in the
# same state, so it's idempotent.
@tool(read_only=False, destructive=True, idempotent=True, open_world=False)
def qemu_snapshot_load(name: str, tag: str) -> str:
    """Restore a VM to a snapshot previously saved with qemu_snapshot_save.

    Requires the same qcow2 disk the snapshot was taken on.
    """
    vm = vmmod.get_vm(name)
    with vmmod.in_use(name):
        output = vm.qmp.command(
            "human-monitor-command", **{"command-line": snapmod.load_command_line(tag)}
        )
    return _hmp_result(f"loaded snapshot {tag!r} for VM {name!r}", output)


@tool(read_only=False, destructive=True, idempotent=True, open_world=False)
def qemu_snapshot_delete(name: str, tag: str) -> str:
    """Delete a snapshot previously saved with qemu_snapshot_save.

    Frees the space it used inside the qcow2 disk. Reports failure if QEMU's
    delvm rejects it (e.g. an unknown tag) instead of claiming success.
    """
    vm = vmmod.get_vm(name)
    with vmmod.in_use(name):
        output = vm.qmp.command(
            "human-monitor-command", **{"command-line": snapmod.delete_command_line(tag)}
        )
    return _hmp_result(f"deleted snapshot {tag!r} for VM {name!r}", output)


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def qemu_snapshot_list(name: str) -> str:
    """List internal snapshots saved on the VM's qcow2 disk.

    Wraps QEMU's HMP `info snapshots` so you can see what tags already exist
    before calling qemu_snapshot_load or qemu_snapshot_delete, instead of
    finding out only from a failure afterward. Returns QEMU's raw table
    output as-is (its exact column layout isn't parsed here).
    """
    vm = vmmod.get_vm(name)
    with vmmod.in_use(name):
        output = vm.qmp.command(
            "human-monitor-command", **{"command-line": snapmod.list_command_line()}
        )
    text = str(output).strip() if output else ""
    return text if text else "(no snapshot info returned)"


# Ejecting/inserting media is a real state change, but doing it again with
# the same path leaves the drive in the same end state either way.
@tool(read_only=False, destructive=True, idempotent=True, open_world=False)
def qemu_change_media(
    name: str, device: str, path: str, format: str | None = None, force: bool = False,
) -> str:
    """Swap the medium in a removable drive (e.g. a CD-ROM) without rebooting.

    device is the block backend's id or QOM path, as shown by
    qemu_qmp(name, "query-block")'s "qdev" field - qemu-mcp can't guess it
    for you, since it depends on the machine type/QEMU version and whether
    the drive was given an explicit id (qemu_boot's iso/disk params don't
    set one). path must already exist. format defaults to auto-probing the
    new image. force=True ejects even a drive the guest has locked (its
    tray "closed" on the medium); the default refuses in that case instead
    of surprising the guest. Wraps QMP blockdev-change-medium.

    Remembers `path` as attached to `device` for this VM, so a later
    qemu_disk_resize call on it is refused the same way one on a disk given
    at qemu_boot time already is - without this, qemu_disk_resize's
    running-VM check (which otherwise only looks at the VM's boot-time
    command line) would miss a medium that was only ever attached by a
    qemu_change_media call like this one.
    """
    if not os.path.isfile(path):
        raise FileNotFoundError(f"path not found: {path}")
    vm = vmmod.get_vm(name)
    arguments: dict[str, Any] = {"id": device, "filename": path, "force": force}
    if format:
        arguments["format"] = format
    with vmmod.in_use(name):
        vm.qmp.command("blockdev-change-medium", **arguments)
    try:
        vm.media_paths[device] = os.path.realpath(path)
    except OSError:
        vm.media_paths[device] = path
    return f"changed media on {device!r} (VM {name!r}) to {path!r}"


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def qemu_serial(name: str, tail_lines: int = 50) -> str:
    """Read the tail of the VM's serial console output (COM1).

    Works even after the VM has exited (guest crash, or `quit` via
    qemu_qmp) so you can see what it printed right before dying - the
    exited VM stays visible here until qemu_list's next call reaps it.
    tail_lines must be positive.
    """
    if tail_lines <= 0:
        raise ValueError(f"invalid tail_lines {tail_lines!r}: must be positive")
    vm = vmmod.get_vm_any(name)
    note = f"(VM exited, code {vm.proc.returncode})\n" if not vm.running else ""
    text = vm.serial_text()
    if not text:
        return note + "(no serial output yet)"
    return note + vmmod.tail(text, tail_lines)


@tool(read_only=False, destructive=True, idempotent=False, open_world=False)
def qemu_serial_send(name: str, text: str) -> str:
    """Write text to the guest's serial console (COM1).

    For guests that only expose a shell over serial (no VGA console, or a
    kernel with a serial-only debug shell) - the bidirectional counterpart
    to qemu_serial's read-only tail. Sent exactly as given; include "\\n"
    yourself for Enter. Kept on one persistent connection for the VM's
    lifetime - disconnecting and reconnecting would hang up the serial line.
    If the connection drops (e.g. the guest is mid-reboot) this reconnects
    once automatically; if that also fails, raises with a message saying so
    - retry the call once the guest's serial socket is back up.
    """
    vm = vmmod.get_vm(name)
    with vmmod.in_use(name):
        vm.serial_console.send(text)
    return f"sent {len(text)} bytes to {name!r}'s serial console"


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def qemu_inspect(name: str, log_tail_lines: int = 50) -> str:
    """Show the exact QEMU command line used to boot the VM, plus a tail of QEMU's own stdout/stderr.

    This is QEMU's own log (a deprecated flag warning, an unimplemented
    device stub, a silently-ignored extra_args option) - not the guest's,
    which is qemu_serial's job. Works even after the VM has exited (same
    as qemu_serial), since both the command line and the log are just
    stored/on-disk data, not a live QMP query. log_tail_lines must be
    positive.
    """
    if log_tail_lines <= 0:
        raise ValueError(f"invalid log_tail_lines {log_tail_lines!r}: must be positive")
    vm = vmmod.get_vm_any(name)
    note = f"(VM exited, code {vm.proc.returncode})\n" if not vm.running else ""
    log_text = vm.qemu_log_text()
    log_tail = vmmod.tail(log_text, log_tail_lines) if log_text else "(no QEMU log output)"
    return (
        f"{note}command line:\n{shlex.join(vm.cmdline)}\n\n"
        f"QEMU log (last {log_tail_lines} lines):\n{log_tail}"
    )


# Doesn't touch the VM, but advances this server's serial mark: the same
# call made twice waits for a new occurrence, so not idempotent.
@tool(read_only=True, destructive=False, idempotent=False, open_world=False)
def qemu_wait_serial(
    name: str, text: str, timeout_s: int = 30, poll_interval_s: float = 0.25,
    from_start: bool = False,
) -> str:
    """Block until `text` appears on the serial console, or time out.

    The reliable way to know a guest reached a boot stage ("login:",
    "kernel ready", a shell prompt) before typing or screenshotting.
    Each wait searches only output after the previous successful wait's
    match, so waiting for "$ " after typing a command finds the NEW prompt,
    not the one already on screen. The first wait searches from the start
    of the log (so a marker printed before the call is still found);
    from_start=True searches the whole log again, without rewinding later
    default (from_start=False) waits - an earlier-than-the-current-mark
    match found this way never moves the mark backward, so the next
    from_start=False wait still only sees output after the furthest match
    found so far.
    Returns the serial tail either way, prefixed FOUND or TIMEOUT. Always
    checks at least once, even if timeout_s is 0 or negative. Two calls for
    the same VM made concurrently are serialized (the second blocks until
    the first returns) rather than racing on the shared "last match"
    position - this feature's own per-VM reading cursor has no sane
    concurrent semantics, so it's treated the same as a human typing a
    command and waiting for the next prompt, one step at a time.
    poll_interval_s (default 0.25s) must be positive. Each poll reads only
    the serial log bytes written since the previous poll, not the whole
    file, so a long wait against a chatty guest doesn't cost ever-more I/O
    per poll. text must be non-empty.
    """
    if not text:
        raise ValueError("invalid text '': must be non-empty (an empty needle always matches)")
    if poll_interval_s <= 0:
        raise ValueError(
            f"invalid poll_interval_s {poll_interval_s!r}: must be positive "
            "(time.sleep rejects a negative value with a raw ValueError, and 0 "
            "would busy-loop serial reads against the VM)"
        )
    vm = vmmod.get_vm(name)
    with vmmod.in_use(name), vm.serial_mark_lock:
        deadline = time.monotonic() + timeout_s
        raw = b""
        start = 0 if from_start else vm.serial_mark
        offset = start
        needle = text.encode("utf-8")
        while True:
            new_bytes, offset = vm.serial_bytes_from(offset)
            raw += new_bytes
            out = raw.decode("utf-8", errors="replace")
            hit = raw.find(needle)
            if hit >= 0:
                # max(), not a plain assignment: from_start=True searches
                # from position 0 regardless of how far vm.serial_mark has
                # already advanced, so a match it finds can sit *before*
                # the current mark. Without max(), that would rewind the
                # mark - the very next default (from_start=False) wait
                # would then start its search from that earlier position
                # and could immediately re-match output a previous wait
                # already consumed, instead of blocking for genuinely new
                # output as its own docstring promises. A normal
                # (from_start=False) wait already always moves the mark
                # forward on its own (start IS the current mark, and
                # hit + len(needle) >= 1), so max() changes nothing there.
                vm.serial_mark = max(vm.serial_mark, start + hit + len(needle))
                return "FOUND\n" + vmmod.tail(out, 20)
            if not vm.running:
                return "VM EXITED\n" + vmmod.tail(out, 20)
            if time.monotonic() >= deadline:
                return "TIMEOUT\n" + vmmod.tail(out, 20)
            time.sleep(poll_interval_s)


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def qemu_wait_screen(
    name: str, timeout_s: int = 30, poll_interval_s: float = 1.0, stable_polls: int = 3,
    max_changed_pixels: int = 64,
) -> str:
    """Block until the VM's display stops changing, or time out.

    Polls screendumps every poll_interval_s and waits for `stable_polls`
    consecutive frames that each differ from the previous one by at most
    max_changed_pixels pixels (default 64: a blinking text-mode cursor flips
    about 18, so identical frames never happen on a text console, while boot
    output changes hundreds; use 0 to require identical frames) - the
    reliable way to know a VGA-only
    guest (no serial output) has finished a BIOS splash or boot animation
    before you screenshot or type. For guests with serial output, prefer
    qemu_wait_serial - it doesn't need a fixed number of polls to decide.
    Always polls at least once, even if timeout_s is 0 or negative. Raises
    a clear error (instead of an opaque image-decoding failure) if a single
    screendump produces no data at all within 1s while the VM is still
    running - a guest under heavy load or an unusually slow host disk,
    rather than a VM exit, which is reported as VM EXITED instead.
    poll_interval_s must be positive.
    """
    if poll_interval_s <= 0:
        raise ValueError(
            f"invalid poll_interval_s {poll_interval_s!r}: must be positive "
            "(time.sleep rejects a negative value with a raw ValueError, and 0 "
            "would busy-loop screendump calls against the VM)"
        )
    tracker = screenmod.StabilityTracker(stable_polls, max_changed_pixels)
    vm = vmmod.get_vm(name)
    with vmmod.in_use(name):
        fd, ppm = tempfile.mkstemp(suffix=".ppm", dir=vm.workdir)
        os.close(fd)
        try:
            deadline = time.monotonic() + timeout_s
            polls = 0
            while True:
                vm.qmp.command("screendump", filename=ppm)
                _await_screendump_write(ppm, vm, name)
                polls += 1
                if not vm.running:
                    return f"VM EXITED after {polls} polls"
                if tracker.update(screenmod.load_frame(ppm)):
                    return (f"SETTLED after {polls} polls ({stable_polls} frames in a row with "
                            f"<= {max_changed_pixels} changed pixels; last change: "
                            f"{tracker.last_changed} px)")
                if time.monotonic() >= deadline:
                    return (f"TIMEOUT after {timeout_s}s ({polls} polls; last change: "
                            f"{tracker.last_changed} px, threshold {max_changed_pixels})")
                time.sleep(poll_interval_s)
        finally:
            # See qemu_screenshot's matching comment: vmmod.in_use makes
            # qemu_stop wait for this loop to exit before rmtree'ing the
            # workdir, but that wait is best-effort/bounded.
            try:
                os.remove(ppm)
            except OSError:
                pass


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def qemu_version(arch: str = "x86_64", timeout_s: float = 10.0) -> str:
    """Report `qemu-system-<arch> --version`'s own output, without booting a VM.

    Useful when a QMP command or machine type behaves unexpectedly and you
    need to know what's actually installed - arch picks the same
    qemu-system-<arch> binary qemu_boot would use. timeout_s (default 10)
    bounds how long to wait for the subprocess; raise it on a slow/loaded host.
    """
    return vmmod.version(arch, timeout_s)


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def qemu_machines(arch: str = "x86_64", timeout_s: float = 10.0) -> str:
    """Report `qemu-system-<arch> -M help`'s own output: every valid qemu_boot `machine` value.

    Non-x86 archs (aarch64, riscv64...) have no default machine and need
    `machine` set explicitly on qemu_boot - this is the full list for a
    given arch, without needing a shell to run the command yourself.
    timeout_s (default 10) bounds how long to wait for the subprocess; raise
    it on a slow/loaded host.
    """
    return vmmod.machines(arch, timeout_s)


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def qemu_cpu_models(arch: str = "x86_64", timeout_s: float = 10.0) -> str:
    """Report `qemu-system-<arch> -cpu help`'s own output: every valid qemu_boot `cpu` value.

    Lists the models/features qemu_boot's `cpu` param accepts for a given
    arch, without needing a shell to run the command yourself. timeout_s
    (default 10) bounds how long to wait for the subprocess; raise it on a
    slow/loaded host.
    """
    return vmmod.cpu_models(arch, timeout_s)


# Not destructive: refuses to overwrite an existing path instead of
# clobbering it. Not idempotent: a second call with the same path fails
# (the file now exists) rather than being a no-op.
@tool(read_only=False, destructive=False, idempotent=False, open_world=False)
def qemu_disk_create(path: str, size: str, format: str = "qcow2") -> str:
    """Create a fresh disk image via `qemu-img create`, ready for qemu_boot's `disk` param.

    qemu_boot never creates a disk image itself - `disk` must already
    point at an existing file. This closes that gap: create one here,
    then boot straight into it.

    size looks like qemu-img's own size grammar: a number greater than 0,
    optionally suffixed with a (case-insensitive) k/m/g/t/p/e unit, e.g.
    "10G" or "512m". format must be
    "qcow2" (default - needed for qemu_snapshot_save/qemu_snapshot_load)
    or "raw" - qemu_boot's disk_format() auto-detection only tells these
    two apart, so any other qemu-img format would silently be treated as
    raw. Fails if path already exists, rather than overwriting it.
    """
    return vmmod.disk_create(path, size, format)


# Destructive: shrink=True can discard data stored past the new end of the
# image. Not idempotent: a relative size ("+5G") compounds on a second call,
# and a repeated absolute size may be rejected by qemu-img as a no-op resize
# depending on version, so this isn't claimed as a safe repeat either way.
@tool(read_only=False, destructive=True, idempotent=False, open_world=False)
def qemu_disk_resize(path: str, size: str, shrink: bool = False) -> str:
    """Resize an existing disk image via `qemu-img resize`.

    qemu_disk_create's image is a fixed size from creation - this is the way
    back to grow (or shrink) one later without needing the qemu-img shell
    command directly. size is either an absolute size (same grammar as
    qemu_disk_create's size, e.g. "20G") to set the new total size, or a
    signed relative size ("+5G" to grow, "-1G" to shrink) to adjust the
    current one. shrink must be True to actually shrink a disk below its
    current size - qemu-img refuses otherwise, since shrinking can discard
    any data stored past the new end of the image. path must already exist
    (use qemu_disk_create for a new image). Refuses to run if path is
    currently attached to a VM that's still running - whether given to
    qemu_boot directly or swapped in later via qemu_change_media - since
    resizing a live VM's disk file out from under it can corrupt it; stop
    that VM first, or use QEMU's live block_resize QMP command (via
    qemu_qmp) if it must stay running.
    """
    return vmmod.disk_resize(path, size, shrink)


# Not read-only: it reaps VMs that exited on their own, deleting their
# workdir and serial log (see qemu_serial).
@tool(read_only=False, destructive=True, idempotent=True, open_world=False)
def qemu_list() -> str:
    """List all VMs managed by this server, with arch, machine, hostfwd, pid, uptime, and state.

    A VM that exited on its own (guest panic, or `quit` via qemu_qmp) is
    shown here once as exited(...), then reaped - its workdir and handles
    are freed before this call returns, so it won't reappear next time.
    A VM paused with qemu_pause (QMP `stop`, not a `qemu_stop` shutdown)
    shows as "running (paused)" instead of plain "running" - sourced from
    a `query-status` QMP call per running VM, so a VM whose QMP connection
    can't answer right now (mid-command, or a connection that just dropped)
    falls back to plain "running" rather than failing the whole listing.
    A VM booted with max_runtime_s shows "auto-stops in Ns" (clamped at 0,
    for the brief window between the deadline passing and the timer
    actually reaping it). A VM booted with vnc_display shows "VNC on :<n>".
    """
    vms = vmmod.list_vms()
    if not vms:
        return "no VMs"
    rows = []
    for vm in vms:
        if vm.running:
            state = "running"
            try:
                status = vm.qmp.command("query-status")
                if isinstance(status, dict) and status.get("status") == "paused":
                    state = "running (paused)"
            except QMPError:
                pass
        else:
            state = f"exited({vm.proc.returncode})"
        machine_note = f" -M {vm.machine}" if vm.machine else ""
        hostfwd_note = f", hostfwd={vm.hostfwd}" if vm.hostfwd else ""
        max_runtime_note = ""
        if vm.max_runtime_s is not None:
            remaining = max(0, int(vm.started_at + vm.max_runtime_s - time.monotonic()))
            max_runtime_note = f", auto-stops in {remaining}s"
        vnc_note = f", VNC on :{vm.vnc_display}" if vm.vnc_display is not None else ""
        rows.append(
            f"{vm.name}: {state}, {vm.arch}{machine_note}{hostfwd_note}{max_runtime_note}"
            f"{vnc_note}, "
            f"pid {vm.proc.pid}, "
            f"up {int(time.monotonic() - vm.started_at)}s, "
            f"serial {os.path.getsize(vm.serial_path) if os.path.isfile(vm.serial_path) else 0} bytes"
        )
    vmmod.reap_dead()
    return "\n".join(rows)


# Idempotent in MCP's sense: a second stop changes nothing (it errors).
@tool(read_only=False, destructive=True, idempotent=True, open_world=False)
def qemu_stop(
    name: str,
    force: bool = False,
    graceful_timeout_s: float = 10.0,
    kill_timeout_s: float = 3.0,
) -> str:
    """Stop a VM. Tries graceful ACPI powerdown first; force=True kills it.

    Guests without ACPI handling (most hobby kernels) will need force=True
    or will be killed after the graceful_timeout_s grace period anyway.
    graceful_timeout_s (default 10 s) bounds how long to wait for the guest
    to shut down after ACPI powerdown before falling back to a kill; raise
    it for a guest that legitimately needs longer (large RAM, a slow ACPI
    handler). kill_timeout_s (default 3 s) bounds how long to wait for the
    QEMU process to exit after `quit`/kill before it's force-killed. Both
    must be positive.
    """
    outcome = vmmod.stop(name, force, graceful_timeout_s, kill_timeout_s)
    return f"VM {name!r} stopped ({outcome})"


# Raw QMP can do anything QEMU can, including reaching other hosts.
@tool(read_only=False, destructive=True, idempotent=False, open_world=True)
def qemu_qmp(name: str, command: str, arguments: dict[str, Any] | None = None) -> str:
    """Escape hatch: run a raw QMP command on the VM.

    Examples: query-status, system_reset, memsave, device_add. For `stop`/
    `cont` specifically, prefer the dedicated qemu_pause/qemu_resume wrappers
    instead of calling them here. See the QEMU QMP reference for commands
    and their arguments.
    """
    vm = vmmod.get_vm(name)
    with vmmod.in_use(name):
        result = vm.qmp.command(command, **(arguments or {}))
    return json.dumps(result, indent=2, default=str)


@mcp.resource(
    "serial://{name}",
    name="VM serial console",
    description=(
        "Full COM1 serial console log for a VM - the same data qemu_serial "
        "reads - as a plain-text MCP resource a client can fetch directly "
        "without a tool-call round trip. Works after the VM has exited too, "
        "same as qemu_serial."
    ),
    mime_type="text/plain",
)
def serial_resource(name: str) -> str:
    """Resource handler for serial://{name}. See qemu_serial for the tool form."""
    try:
        vm = vmmod.get_vm_any(name)
    except KeyError as e:
        raise ResourceNotFoundError(str(e.args[0]) if e.args else str(e)) from e
    note = f"(VM exited, code {vm.proc.returncode})\n" if not vm.running else ""
    return note + (vm.serial_text() or "(no serial output yet)")


@mcp.resource(
    "screenshot://{name}",
    name="VM display screenshot",
    description=(
        "The VM's display as a PNG image - the same data qemu_screenshot "
        "captures, as a binary MCP resource a client can fetch directly "
        "without a tool-call round trip. Unlike serial://{name}, this needs "
        "a live QMP connection, so it only works while the VM is running."
    ),
    mime_type="image/png",
)
def screenshot_resource(name: str) -> bytes:
    """Resource handler for screenshot://{name}. See qemu_screenshot for the tool form."""
    from PIL import Image as PILImage

    try:
        vm = vmmod.get_vm_any(name)
    except KeyError as e:
        raise ResourceNotFoundError(str(e.args[0]) if e.args else str(e)) from e
    if not vm.running:
        raise ResourceError(
            f"VM {name!r} has exited (code {vm.proc.returncode}) - a screenshot "
            f"needs a live QMP connection, unlike serial://{name}"
        )
    with vmmod.in_use(name):
        fd, ppm = tempfile.mkstemp(suffix=".ppm", dir=vm.workdir)
        os.close(fd)
        try:
            vm.qmp.command("screendump", filename=ppm)
            try:
                _await_screendump_write(ppm, vm, name)
            except RuntimeError as e:
                raise ResourceError(str(e)) from e
            if not vm.running:
                raise ResourceError(
                    f"VM {name!r} exited while taking a screenshot "
                    f"(code {vm.proc.returncode})"
                )
            with PILImage.open(ppm) as im:
                buf = io.BytesIO()
                im.save(buf, format="PNG")
            return buf.getvalue()
        finally:
            # Same best-effort tolerance as qemu_screenshot's matching finally:
            # vmmod.in_use above makes qemu_stop wait for this block, but that
            # wait is bounded, so don't mask the real result if it's already gone.
            try:
                os.remove(ppm)
            except OSError:
                pass


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
