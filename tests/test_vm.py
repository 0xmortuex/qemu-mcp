"""Unit tests for vm.find_qemu's missing-binary error and vm.disk_format. No QEMU needed."""

import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from qemu_mcp import vm  # noqa: E402


def _make_fake_binary(directory, name):
    # shutil.which() only recognizes PATHEXT-suffixed files on Windows, unlike
    # POSIX where the executable bit alone is enough - match real qemu installs.
    if sys.platform == "win32" and not name.lower().endswith(".exe"):
        name += ".exe"
    path = os.path.join(directory, name)
    with open(path, "w") as f:
        f.write("#!/bin/sh\n")
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path


def test_find_qemu_missing_lists_other_installed_arches(tmp_path, monkeypatch):
    _make_fake_binary(tmp_path, "qemu-system-aarch64")
    _make_fake_binary(tmp_path, "qemu-system-riscv64")
    monkeypatch.setenv("PATH", str(tmp_path))

    try:
        vm.find_qemu("x86_64")
        assert False, "expected FileNotFoundError"
    except FileNotFoundError as e:
        message = str(e)
        assert "qemu-system-x86_64" in message
        assert "aarch64" in message
        assert "riscv64" in message


def test_find_qemu_missing_reports_none_found(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))

    try:
        vm.find_qemu("x86_64")
        assert False, "expected FileNotFoundError"
    except FileNotFoundError as e:
        assert "No qemu-system-* binaries found" in str(e)


def test_find_qemu_finds_exact_match_on_path(tmp_path, monkeypatch):
    path = _make_fake_binary(tmp_path, "qemu-system-x86_64")
    monkeypatch.setenv("PATH", str(tmp_path))

    # normcase: shutil.which() resolves the PATHEXT suffix itself on Windows
    # and may return it in a different case (".EXE") than the file we made.
    assert os.path.normcase(vm.find_qemu("x86_64")) == os.path.normcase(path)


@pytest.mark.parametrize("arch", ["", "x86_64/../../evil", "x86_64\\..\\evil", ".", ".."])
def test_find_qemu_rejects_invalid_arch(arch):
    try:
        vm.find_qemu(arch)
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(arch) in str(e)


def test_find_qemu_falls_back_to_flat_windows_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(vm.sys, "platform", "win32")
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("QEMU_DIR", str(tmp_path))
    exe = tmp_path / "qemu-system-x86_64.exe"
    exe.write_text("")

    assert vm.find_qemu("x86_64") == str(exe)


def test_find_qemu_falls_back_to_versioned_windows_subdir(tmp_path, monkeypatch):
    # Some non-installer QEMU-for-Windows layouts nest the binary one level
    # down in a version-named folder instead of directly under QEMU_DIR.
    monkeypatch.setattr(vm.sys, "platform", "win32")
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("QEMU_DIR", str(tmp_path))
    versioned = tmp_path / "qemu-8.2.0"
    versioned.mkdir()
    exe = versioned / "qemu-system-x86_64.exe"
    exe.write_text("")

    assert vm.find_qemu("x86_64") == str(exe)


def test_installed_arches_finds_versioned_windows_subdir(tmp_path, monkeypatch):
    monkeypatch.setattr(vm.sys, "platform", "win32")
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("QEMU_DIR", str(tmp_path))
    versioned = tmp_path / "qemu-8.2.0"
    versioned.mkdir()
    (versioned / "qemu-system-aarch64.exe").write_text("")

    assert vm._installed_arches() == ["aarch64"]


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_version_returns_qemu_version_output(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, 'echo "QEMU emulator version 8.2.1 (Debian)"')
    monkeypatch.setenv("PATH", str(tmp_path))
    assert vm.version("x86_64") == "QEMU emulator version 8.2.1 (Debian)"


def test_version_raises_when_binary_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        vm.version("x86_64")


def test_version_wraps_a_timeout_as_runtime_error(tmp_path, monkeypatch):
    _make_fake_binary(tmp_path, "qemu-system-x86_64")
    monkeypatch.setenv("PATH", str(tmp_path))

    def _timing_out(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs.get("timeout", 10))

    monkeypatch.setattr(vm.subprocess, "run", _timing_out)
    with pytest.raises(RuntimeError, match="--version"):
        vm.version("x86_64")


def test_version_passes_custom_timeout_s_to_subprocess_run(tmp_path, monkeypatch):
    _make_fake_binary(tmp_path, "qemu-system-x86_64")
    monkeypatch.setenv("PATH", str(tmp_path))
    seen_timeout = {}

    def _fake_run(*args, **kwargs):
        seen_timeout["timeout"] = kwargs.get("timeout")
        return subprocess.CompletedProcess(args[0], 0, stdout="ok", stderr="")

    monkeypatch.setattr(vm.subprocess, "run", _fake_run)
    vm.version("x86_64", timeout_s=42.0)
    assert seen_timeout["timeout"] == 42.0


@pytest.mark.parametrize("timeout_s", [0, -1.0])
def test_version_rejects_non_positive_timeout_s(timeout_s):
    with pytest.raises(ValueError, match="timeout_s"):
        vm.version("x86_64", timeout_s=timeout_s)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_machines_returns_dash_m_help_output(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, 'echo "Supported machines are:\\nq35 ...\\npc ..."')
    monkeypatch.setenv("PATH", str(tmp_path))
    assert "q35" in vm.machines("x86_64")


def test_machines_raises_when_binary_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        vm.machines("x86_64")


def test_machines_wraps_a_timeout_as_runtime_error(tmp_path, monkeypatch):
    _make_fake_binary(tmp_path, "qemu-system-x86_64")
    monkeypatch.setenv("PATH", str(tmp_path))

    def _timing_out(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs.get("timeout", 10))

    monkeypatch.setattr(vm.subprocess, "run", _timing_out)
    with pytest.raises(RuntimeError, match="-M help"):
        vm.machines("x86_64")


@pytest.mark.parametrize("timeout_s", [0, -1.0])
def test_machines_rejects_non_positive_timeout_s(timeout_s):
    with pytest.raises(ValueError, match="timeout_s"):
        vm.machines("x86_64", timeout_s=timeout_s)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_cpu_models_returns_dash_cpu_help_output(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, 'echo "x86 Qemu64 ...\\nx86 max ..."')
    monkeypatch.setenv("PATH", str(tmp_path))
    assert "max" in vm.cpu_models("x86_64")


def test_cpu_models_raises_when_binary_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        vm.cpu_models("x86_64")


def test_cpu_models_wraps_a_timeout_as_runtime_error(tmp_path, monkeypatch):
    _make_fake_binary(tmp_path, "qemu-system-x86_64")
    monkeypatch.setenv("PATH", str(tmp_path))

    def _timing_out(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs.get("timeout", 10))

    monkeypatch.setattr(vm.subprocess, "run", _timing_out)
    with pytest.raises(RuntimeError, match="-cpu help"):
        vm.cpu_models("x86_64")


@pytest.mark.parametrize("timeout_s", [0, -1.0])
def test_cpu_models_rejects_non_positive_timeout_s(timeout_s):
    with pytest.raises(ValueError, match="timeout_s"):
        vm.cpu_models("x86_64", timeout_s=timeout_s)


def test_qemu_version_delegates_to_vm_version_with_arch_and_timeout_s(monkeypatch):
    from qemu_mcp import server

    seen = {}

    def fake_version(arch, timeout_s=10.0):
        seen["arch"], seen["timeout_s"] = arch, timeout_s
        return "fake version output"

    monkeypatch.setattr(vm, "version", fake_version)
    assert server.qemu_version(arch="riscv64", timeout_s=5.0) == "fake version output"
    assert seen == {"arch": "riscv64", "timeout_s": 5.0}


def test_qemu_machines_delegates_to_vm_machines_with_arch_and_timeout_s(monkeypatch):
    from qemu_mcp import server

    seen = {}

    def fake_machines(arch, timeout_s=10.0):
        seen["arch"], seen["timeout_s"] = arch, timeout_s
        return "fake machines output"

    monkeypatch.setattr(vm, "machines", fake_machines)
    assert server.qemu_machines(arch="aarch64", timeout_s=7.0) == "fake machines output"
    assert seen == {"arch": "aarch64", "timeout_s": 7.0}


def test_qemu_cpu_models_delegates_to_vm_cpu_models_with_arch_and_timeout_s(monkeypatch):
    from qemu_mcp import server

    seen = {}

    def fake_cpu_models(arch, timeout_s=10.0):
        seen["arch"], seen["timeout_s"] = arch, timeout_s
        return "fake cpu models output"

    monkeypatch.setattr(vm, "cpu_models", fake_cpu_models)
    assert server.qemu_cpu_models(arch="x86_64", timeout_s=3.0) == "fake cpu models output"
    assert seen == {"arch": "x86_64", "timeout_s": 3.0}


def test_disk_format_detects_qcow2_magic(tmp_path):
    path = tmp_path / "disk.img"
    path.write_bytes(b"QFI\xfbsomeqcow2headerbytes...")
    assert vm.disk_format(str(path)) == "qcow2"


def test_disk_format_defaults_to_raw(tmp_path):
    path = tmp_path / "disk.img"
    path.write_bytes(b"\x00" * 512)
    assert vm.disk_format(str(path)) == "raw"


def test_disk_format_missing_file_defaults_to_raw(tmp_path):
    assert vm.disk_format(str(tmp_path / "does-not-exist.img")) == "raw"


def test_find_qemu_img_finds_exact_match_on_path(tmp_path, monkeypatch):
    path = _make_fake_binary(tmp_path, "qemu-img")
    monkeypatch.setenv("PATH", str(tmp_path))

    assert os.path.normcase(vm.find_qemu_img()) == os.path.normcase(path)


def test_find_qemu_img_missing_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(FileNotFoundError, match="qemu-img"):
        vm.find_qemu_img()


def test_find_qemu_img_falls_back_to_windows_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(vm.sys, "platform", "win32")
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("QEMU_DIR", str(tmp_path))
    exe = tmp_path / "qemu-img.exe"
    exe.write_text("")

    assert vm.find_qemu_img() == str(exe)


@pytest.mark.parametrize("bad_format", ["vmdk", "vdi", "qed", "", "QCOW2"])
def test_disk_create_rejects_invalid_format(tmp_path, bad_format):
    with pytest.raises(ValueError, match="format"):
        vm.disk_create(str(tmp_path / "disk.img"), "1G", format=bad_format)


@pytest.mark.parametrize("bad_size", ["", "ten gigs", "-5G", "5X", "1.2.3G"])
def test_disk_create_rejects_invalid_size(tmp_path, bad_size):
    with pytest.raises(ValueError, match="size"):
        vm.disk_create(str(tmp_path / "disk.img"), bad_size)


@pytest.mark.parametrize("zero_size", ["0", "0.0", "0G", "0.00K"])
def test_disk_create_rejects_zero_size(tmp_path, zero_size):
    # Matches the size grammar but is a meaningless disk - reject before
    # find_qemu_img() is even called, same as the other bad sizes above.
    with pytest.raises(ValueError, match="greater than 0"):
        vm.disk_create(str(tmp_path / "disk.img"), zero_size)


@pytest.mark.parametrize(
    "good_size",
    ["1024", "512M", "10G", "2.5G", "1T", "512m", "10g", "2.5t", "1p", "1e", "1k"],
)
def test_disk_create_accepts_well_formed_sizes(tmp_path, monkeypatch, good_size):
    # Format/size validation happens before find_qemu_img() is ever called -
    # an empty PATH proves these sizes get past the regex, not that a real
    # image was created.
    monkeypatch.setenv("PATH", "")
    with pytest.raises(FileNotFoundError, match="qemu-img"):
        vm.disk_create(str(tmp_path / "disk.img"), good_size)


def test_disk_create_refuses_to_overwrite_existing_path(tmp_path):
    existing = tmp_path / "disk.img"
    existing.write_bytes(b"not a real disk")

    with pytest.raises(FileExistsError, match=re.escape(str(existing))):
        vm.disk_create(str(existing), "1G")


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_disk_create_runs_qemu_img_and_returns_its_output(tmp_path, monkeypatch):
    _make_fake_qemu_img_script(tmp_path, 'echo "fmt=$3 size=$5"; : > "$4"')
    monkeypatch.setenv("PATH", str(tmp_path))
    disk = tmp_path / "new.qcow2"

    out = vm.disk_create(str(disk), "2G", format="qcow2")

    assert out == "fmt=qcow2 size=2G"
    assert disk.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_disk_create_wraps_a_qemu_img_failure(tmp_path, monkeypatch):
    _make_fake_qemu_img_script(tmp_path, 'echo "qemu-img: error: disk full" >&2; exit 1')
    monkeypatch.setenv("PATH", str(tmp_path))
    disk = tmp_path / "new.qcow2"

    with pytest.raises(RuntimeError, match="disk full"):
        vm.disk_create(str(disk), "2G")
    assert not disk.exists()


def test_disk_resize_rejects_missing_path(tmp_path):
    with pytest.raises(FileNotFoundError, match="path not found"):
        vm.disk_resize(str(tmp_path / "does-not-exist.qcow2"), "20G")


@pytest.mark.parametrize("bad_size", ["", "ten gigs", "5X", "1.2.3G", "+", "-"])
def test_disk_resize_rejects_invalid_size(tmp_path, bad_size):
    existing = tmp_path / "disk.qcow2"
    existing.write_bytes(b"not a real disk")

    with pytest.raises(ValueError, match="size"):
        vm.disk_resize(str(existing), bad_size)


@pytest.mark.parametrize("zero_size", ["0", "0.0", "0G", "+0", "-0G"])
def test_disk_resize_rejects_zero_size(tmp_path, zero_size):
    existing = tmp_path / "disk.qcow2"
    existing.write_bytes(b"not a real disk")

    with pytest.raises(ValueError, match="greater than 0"):
        vm.disk_resize(str(existing), zero_size)


@pytest.mark.parametrize("good_size", ["20G", "512M", "+5G", "-1G", "+2.5t", "10g"])
def test_disk_resize_accepts_well_formed_sizes(tmp_path, monkeypatch, good_size):
    # Size validation happens before find_qemu_img() is ever called - an
    # empty PATH proves these sizes get past the regex, not that a real
    # resize happened.
    existing = tmp_path / "disk.qcow2"
    existing.write_bytes(b"not a real disk")
    monkeypatch.setenv("PATH", "")

    with pytest.raises(FileNotFoundError, match="qemu-img"):
        vm.disk_resize(str(existing), good_size)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_disk_resize_runs_qemu_img_and_returns_its_output(tmp_path, monkeypatch):
    _make_fake_qemu_img_script(tmp_path, 'echo "args: $*"')
    monkeypatch.setenv("PATH", str(tmp_path))
    disk = tmp_path / "existing.qcow2"
    disk.write_bytes(b"not a real disk")

    out = vm.disk_resize(str(disk), "20G")

    assert out == f"args: resize {disk} 20G"


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_disk_resize_shrink_passes_the_shrink_flag(tmp_path, monkeypatch):
    _make_fake_qemu_img_script(tmp_path, 'echo "args: $*"')
    monkeypatch.setenv("PATH", str(tmp_path))
    disk = tmp_path / "existing.qcow2"
    disk.write_bytes(b"not a real disk")

    out = vm.disk_resize(str(disk), "-1G", shrink=True)

    assert out == f"args: resize --shrink {disk} -1G"


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_disk_resize_wraps_a_qemu_img_failure(tmp_path, monkeypatch):
    _make_fake_qemu_img_script(
        tmp_path, 'echo "qemu-img: error: use the --shrink option" >&2; exit 1'
    )
    monkeypatch.setenv("PATH", str(tmp_path))
    disk = tmp_path / "existing.qcow2"
    disk.write_bytes(b"not a real disk")

    with pytest.raises(RuntimeError, match="shrink"):
        vm.disk_resize(str(disk), "-1G")


def test_disk_resize_refuses_a_disk_attached_to_a_running_vm(tmp_path):
    disk = tmp_path / "attached.qcow2"
    disk.write_bytes(b"not a real disk")
    workdir = tmp_path / "running-vm-workdir"
    workdir.mkdir()
    running = _register_fake_vm("disk-in-use", workdir)
    running.proc = _RunningFakeProc()
    running.cmdline = ["qemu-system-x86_64", "-drive", f"file={disk},format=qcow2"]

    try:
        with pytest.raises(RuntimeError, match="disk-in-use"):
            vm.disk_resize(str(disk), "20G")
    finally:
        vm._vms.pop("disk-in-use", None)


def test_disk_resize_allows_a_disk_not_attached_to_any_running_vm(tmp_path, monkeypatch):
    # A VM is running, but its own -drive points at a *different* file -
    # proves the check looks at which disk is attached, not just whether
    # anything is running at all.
    disk = tmp_path / "unattached.qcow2"
    disk.write_bytes(b"not a real disk")
    other_disk = tmp_path / "other.qcow2"
    workdir = tmp_path / "running-vm-workdir2"
    workdir.mkdir()
    running = _register_fake_vm("other-vm", workdir)
    running.proc = _RunningFakeProc()
    running.cmdline = ["qemu-system-x86_64", "-drive", f"file={other_disk},format=qcow2"]
    monkeypatch.setenv("PATH", "")

    try:
        # Past the running-VM check, size validation happens before
        # find_qemu_img() is ever called - an empty PATH proves that.
        with pytest.raises(FileNotFoundError, match="qemu-img"):
            vm.disk_resize(str(disk), "20G")
    finally:
        vm._vms.pop("other-vm", None)


def test_disk_resize_refuses_a_disk_live_swapped_in_via_change_media(tmp_path):
    # Regression test: _running_vm_using_disk used to only scan cmdline (the
    # VM's boot-time -drive flags), so a disk only ever attached later via
    # qemu_change_media's blockdev-change-medium - never on the command line
    # at all - went completely undetected, letting qemu_disk_resize corrupt
    # a disk QEMU still had open under that device.
    disk = tmp_path / "swapped-in.qcow2"
    disk.write_bytes(b"not a real disk")
    workdir = tmp_path / "running-vm-workdir-swap"
    workdir.mkdir()
    running = _register_fake_vm("disk-swapped-in", workdir)
    running.proc = _RunningFakeProc()
    running.cmdline = ["qemu-system-x86_64"]  # no -drive naming this disk at all
    running.media_paths["ide1-cd0"] = os.path.realpath(str(disk))

    try:
        with pytest.raises(RuntimeError, match="disk-swapped-in"):
            vm.disk_resize(str(disk), "20G")
    finally:
        vm._vms.pop("disk-swapped-in", None)


def test_disk_resize_allows_a_disk_change_media_swapped_back_out_of(tmp_path, monkeypatch):
    # The flip side: once a device's media is swapped again to a different
    # file, the previous one is no longer attached and should resize again.
    disk = tmp_path / "swapped-out.qcow2"
    disk.write_bytes(b"not a real disk")
    workdir = tmp_path / "running-vm-workdir-swap-out"
    workdir.mkdir()
    running = _register_fake_vm("disk-swapped-out", workdir)
    running.proc = _RunningFakeProc()
    running.cmdline = ["qemu-system-x86_64"]
    running.media_paths["ide1-cd0"] = os.path.realpath(str(tmp_path / "something-else.qcow2"))
    monkeypatch.setenv("PATH", "")

    try:
        with pytest.raises(FileNotFoundError, match="qemu-img"):
            vm.disk_resize(str(disk), "20G")
    finally:
        vm._vms.pop("disk-swapped-out", None)


def test_disk_resize_refuses_a_disk_a_boot_call_has_in_flight(tmp_path):
    # Simulates the window between boot()'s Popen() (QEMU already has the
    # disk file open) and its QMP handshake finishing (only then is the VM
    # registered in _vms, where the running-VM check above would catch it) -
    # _booting_disk_paths is what boot() itself uses to mark this window.
    disk = tmp_path / "booting.qcow2"
    disk.write_bytes(b"not a real disk")
    target = os.path.realpath(str(disk))

    try:
        vm._booting_disk_paths[target] = "booting-vm"
        with pytest.raises(RuntimeError, match="booting-vm"):
            vm.disk_resize(str(disk), "20G")
    finally:
        vm._booting_disk_paths.pop(target, None)


def test_disk_resize_allows_a_disk_no_boot_call_has_in_flight(tmp_path, monkeypatch):
    disk = tmp_path / "idle.qcow2"
    disk.write_bytes(b"not a real disk")
    monkeypatch.setenv("PATH", "")

    # Past both the running-VM and in-flight-boot checks, size validation
    # happens before find_qemu_img() is ever called - an empty PATH proves
    # that, same as test_disk_resize_allows_a_disk_not_attached_to_any_running_vm.
    with pytest.raises(FileNotFoundError, match="qemu-img"):
        vm.disk_resize(str(disk), "20G")


def test_qemu_disk_create_delegates_to_vm_disk_create_with_path_size_format(monkeypatch):
    from qemu_mcp import server

    seen = {}

    def fake_disk_create(path, size, format="qcow2"):
        seen["path"], seen["size"], seen["format"] = path, size, format
        return "fake disk_create output"

    monkeypatch.setattr(vm, "disk_create", fake_disk_create)
    assert server.qemu_disk_create(path="/tmp/x.img", size="5G", format="raw") == (
        "fake disk_create output"
    )
    assert seen == {"path": "/tmp/x.img", "size": "5G", "format": "raw"}


def test_qemu_disk_resize_delegates_to_vm_disk_resize_with_path_size_shrink(monkeypatch):
    from qemu_mcp import server

    seen = {}

    def fake_disk_resize(path, size, shrink=False):
        seen["path"], seen["size"], seen["shrink"] = path, size, shrink
        return "fake disk_resize output"

    monkeypatch.setattr(vm, "disk_resize", fake_disk_resize)
    assert server.qemu_disk_resize(path="/tmp/x.img", size="-1G", shrink=True) == (
        "fake disk_resize output"
    )
    assert seen == {"path": "/tmp/x.img", "size": "-1G", "shrink": True}


class _SnapshottingQMPClient:
    """Stands in for QMPClient: on construction, records a snapshot of
    vm._booting_disk_paths instead of actually connecting, so a test can see
    exactly what boot() had registered at the moment QEMU's process is
    already running but the VM isn't in _vms yet."""

    snapshot: dict[str, str] = {}

    def __init__(self, port, connect_timeout=20.0, read_timeout=15.0):
        _SnapshottingQMPClient.snapshot = dict(vm._booting_disk_paths)

    def command(self, name, **kwargs):
        return {}

    def close(self):
        pass


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_registers_and_clears_its_booting_disk_path(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setattr(vm, "QMPClient", _SnapshottingQMPClient)
    disk = tmp_path / "boot.img"
    disk.write_bytes(b"")
    target = os.path.realpath(str(disk))

    try:
        booted = vm.boot(
            name="boot-disk-path-tracking", arch="x86_64", memory_mb=64,
            iso=None, kernel=None, append=None, initrd=None, disk=str(disk),
            extra_args=None,
        )
        assert _SnapshottingQMPClient.snapshot.get(target) == "boot-disk-path-tracking"
    finally:
        booted = vm._vms.pop("boot-disk-path-tracking", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)
    assert target not in vm._booting_disk_paths


@pytest.mark.parametrize("name", ["", "foo/bar", "foo\\bar", ".", ".."])
def test_boot_rejects_invalid_names(name):
    try:
        vm.boot(
            name=name, arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(name) in str(e)


@pytest.mark.parametrize("arch", ["x86_64/../../evil", "x86_64\\..\\evil", ".", ".."])
def test_boot_rejects_invalid_arch(tmp_path, arch):
    iso = tmp_path / "disk.iso"
    iso.write_bytes(b"")
    try:
        vm.boot(
            name="valid-name", arch=arch, memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(arch) in str(e)


def test_boot_rejects_when_nothing_to_boot():
    # Regression test: vm.boot() already rejected this (iso/kernel/disk all
    # unset) before find_qemu/mkdtemp ever ran, but nothing locked the
    # behavior in - a future refactor of the iso-or-kernel-or-disk check
    # could silently regress it to a confusing "QEMU exited immediately"
    # failure instead of this clear pre-flight error.
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso=None, kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert "nothing to boot" in str(e)


@pytest.mark.parametrize("label", ["iso", "kernel", "initrd", "disk"])
def test_boot_rejects_a_missing_file_param(tmp_path, label):
    # Regression test: vm.boot() already checked os.path.isfile for each of
    # iso/kernel/initrd/disk before find_qemu/mkdtemp ever ran, surfacing a
    # clear FileNotFoundError naming the param and path instead of the
    # opaque "QEMU exited immediately" failure a bad path would otherwise
    # hit - but nothing tested it directly, so a future refactor could
    # silently drop the check. initrd is only validated when a sibling
    # param (kernel) is also given, since it's meaningless alone.
    missing = str(tmp_path / "does-not-exist")
    kwargs = {
        "name": "valid-name", "arch": "x86_64", "memory_mb": 64,
        "iso": None, "kernel": None, "append": None, "initrd": None,
        "disk": None, "extra_args": None,
    }
    kwargs[label] = missing
    if label == "initrd":
        # initrd is only checked alongside a real kernel - a bare initrd
        # with nothing else to boot from hits the earlier "nothing to
        # boot" check instead, and kernel is checked before initrd in
        # vm.boot()'s own loop, so kernel must point at a real file here
        # or its own (earlier-checked) FileNotFoundError would fire first.
        real_kernel = tmp_path / "kernel.elf"
        real_kernel.write_bytes(b"")
        kwargs["kernel"] = str(real_kernel)
    try:
        vm.boot(**kwargs)
        assert False, "expected FileNotFoundError"
    except FileNotFoundError as e:
        assert label in str(e)
        assert missing in str(e)


@pytest.mark.parametrize("label", ["iso", "kernel", "disk"])
def test_boot_does_not_create_workdir_for_a_missing_file_param(tmp_path, monkeypatch, label):
    created = _track_mkdtemp(monkeypatch)
    missing = str(tmp_path / "does-not-exist")
    kwargs = {
        "name": "valid-name", "arch": "x86_64", "memory_mb": 64,
        "iso": None, "kernel": None, "append": None, "initrd": None,
        "disk": None, "extra_args": None,
    }
    kwargs[label] = missing
    try:
        vm.boot(**kwargs)
        assert False, "expected FileNotFoundError"
    except FileNotFoundError:
        pass
    assert created == []


@pytest.mark.parametrize("memory_mb", [0, -1, -256])
def test_boot_rejects_non_positive_memory_mb(memory_mb):
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=memory_mb,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(memory_mb) in str(e)


@pytest.mark.parametrize("smp", [0, -1, -4])
def test_boot_rejects_non_positive_smp(smp):
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, smp=smp,
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(smp) in str(e)


@pytest.mark.parametrize("topology_param", ["smp_cores", "smp_threads", "smp_sockets", "smp_maxcpus"])
@pytest.mark.parametrize("value", [0, -1, -4])
def test_boot_rejects_non_positive_smp_topology_params(topology_param, value):
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, **{topology_param: value},
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert topology_param in str(e)
        assert repr(value) in str(e)


@pytest.mark.parametrize("qmp_connect_timeout_s", [0, -1.0, -5])
def test_boot_rejects_non_positive_qmp_connect_timeout(qmp_connect_timeout_s):
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
            qmp_connect_timeout_s=qmp_connect_timeout_s,
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(qmp_connect_timeout_s) in str(e)


@pytest.mark.parametrize("qmp_read_timeout_s", [0, -1.0, -5])
def test_boot_rejects_non_positive_qmp_read_timeout(qmp_read_timeout_s):
    # Regression test: socket.settimeout() raises a raw ValueError (not
    # QMPError) for non-positive values, which used to escape vm.boot()'s
    # `except QMPError` uncaught *after* QEMU was already launched - leaking
    # the process, its QMP socket, and the workdir. Confirmed directly:
    #   >>> socket.socket().settimeout(-1.0)
    #   ValueError: Timeout value out of range
    # Validating up front (before find_qemu/Popen) avoids ever reaching that
    # path, so this test only needs to check the early rejection.
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
            qmp_read_timeout_s=qmp_read_timeout_s,
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(qmp_read_timeout_s) in str(e)


@pytest.mark.parametrize("max_runtime_s", [0, -1, -30.5])
def test_boot_rejects_non_positive_max_runtime_s(max_runtime_s):
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
            max_runtime_s=max_runtime_s,
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(max_runtime_s) in str(e)


@pytest.mark.parametrize("vnc_display", [-1, -30, 59636])
def test_boot_rejects_out_of_range_vnc_display(vnc_display):
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
            vnc_display=vnc_display,
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(vnc_display) in str(e)


def test_boot_accepts_the_boundary_vnc_display_59635(monkeypatch, tmp_path):
    # 5900 + 59635 == 65535, the top of the valid TCP port range - must not
    # be rejected by the range check itself (a free-port probe on a real
    # port that high may still fail for unrelated reasons on some hosts,
    # so this only confirms the ValueError's wording doesn't fire, not that
    # boot() fully succeeds).
    monkeypatch.setattr(vm, "find_qemu", lambda arch: "/nonexistent/qemu-system-x86_64")
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
            vnc_display=59635,
        )
        assert False, "expected an error locating qemu, not a vnc_display ValueError"
    except ValueError as e:
        assert "vnc_display" not in str(e)
    except FileNotFoundError:
        pass


@pytest.mark.parametrize(
    "hostfwd", ["2222-22", "tcp:2222-22", "tcp::2222-22", "tcp::abc-:22", "::2222-", ""]
)
def test_boot_rejects_malformed_hostfwd(hostfwd):
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, hostfwd=hostfwd,
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(hostfwd) in str(e)


@pytest.mark.parametrize("hostfwd", ["tcp::2222-:22", "udp::5000-:5000", ":80-:80"])
def test_boot_accepts_well_formed_hostfwd(hostfwd, monkeypatch):
    # Confirms the format check doesn't reject valid QEMU hostfwd rules - it
    # still fails past that point (no qemu-mcp-* fake binary on PATH here),
    # the point is that failure isn't the hostfwd format error.
    monkeypatch.setattr(vm, "find_qemu", lambda arch: (_ for _ in ()).throw(FileNotFoundError("nope")))
    with pytest.raises(FileNotFoundError):
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, hostfwd=hostfwd,
        )


def test_boot_does_not_create_workdir_for_malformed_hostfwd(monkeypatch):
    created = _track_mkdtemp(monkeypatch)
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, hostfwd="not-a-hostfwd-rule",
        )
        assert False, "expected ValueError"
    except ValueError:
        pass
    assert created == []


def test_parse_hostfwd_splits_multiple_rules():
    assert vm.parse_hostfwd("tcp::2222-:22,tcp::8080-:80") == [
        "tcp::2222-:22", "tcp::8080-:80",
    ]


def test_parse_hostfwd_single_rule_is_a_one_item_list():
    assert vm.parse_hostfwd("tcp::2222-:22") == ["tcp::2222-:22"]


def test_parse_hostfwd_names_the_bad_rule_when_only_one_of_several_is_malformed():
    try:
        vm.parse_hostfwd("tcp::2222-:22,not-a-rule,tcp::8080-:80")
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr("not-a-rule") in str(e)
        # the whole string too, so it's clear which hostfwd= call this was
        assert repr("tcp::2222-:22,not-a-rule,tcp::8080-:80") in str(e)


def test_parse_hostfwd_rejects_two_rules_claiming_the_same_port():
    try:
        vm.parse_hostfwd("tcp::2222-:22,tcp::2222-:80")
        assert False, "expected ValueError"
    except ValueError as e:
        assert "2222" in str(e)
        assert repr("tcp::2222-:22") in str(e)
        assert repr("tcp::2222-:80") in str(e)


def test_parse_hostfwd_allows_same_port_on_different_protocols():
    # tcp and udp sockets don't share a namespace - a tcp/udp pair on the
    # same port number is not a real collision, unlike two tcp rules.
    assert vm.parse_hostfwd("tcp::53-:53,udp::53-:53") == ["tcp::53-:53", "udp::53-:53"]


def test_parse_hostfwd_treats_an_explicit_and_implicit_wildcard_hostaddr_as_the_same():
    # "" and "0.0.0.0" both mean "all interfaces" - _check_hostfwd_port_free
    # normalizes them the same way, so the duplicate check must too.
    try:
        vm.parse_hostfwd("tcp::2222-:22,tcp:0.0.0.0:2222-:80")
        assert False, "expected ValueError"
    except ValueError as e:
        assert "2222" in str(e)


def test_parse_hostfwd_rejects_a_host_port_above_65535():
    # _HOSTFWD_RE's hostport group is a bare \d+ with no upper bound, and
    # socket.bind() raises OverflowError (not OSError) for a port out of
    # range - _check_hostfwd_port_free only catches OSError, so an
    # out-of-range port used to escape as an uncaught OverflowError instead
    # of this clear ValueError.
    try:
        vm.parse_hostfwd("tcp::999999-:22")
        assert False, "expected ValueError"
    except ValueError as e:
        assert "999999" in str(e)


def test_parse_hostfwd_accepts_the_boundary_port_65535():
    assert vm.parse_hostfwd("tcp::65535-:22") == ["tcp::65535-:22"]


def test_parse_hostfwd_rejects_a_guest_port_above_65535():
    # Same shape as test_parse_hostfwd_rejects_a_host_port_above_65535, but
    # for the guest side: _HOSTFWD_RE's guestport group is also a bare \d+
    # with no upper bound, and nothing probes the guest port (there's no
    # bind() call to catch it by accident) - unlike the host port, this
    # used to reach the command line with no check at all.
    try:
        vm.parse_hostfwd("tcp::2222-:99999")
        assert False, "expected ValueError"
    except ValueError as e:
        assert "99999" in str(e)


def test_parse_hostfwd_accepts_the_boundary_guest_port_65535():
    assert vm.parse_hostfwd("tcp::2222-:65535") == ["tcp::2222-:65535"]


def test_parse_hostfwd_accepts_a_literal_auto_host_port():
    # "auto" is sugar resolved later by vm.boot() (via _resolve_hostfwd_rule)
    # - parse_hostfwd itself just accepts it as a valid hostport spelling
    # and passes it through unresolved.
    assert vm.parse_hostfwd("tcp::auto-:22") == ["tcp::auto-:22"]


def test_parse_hostfwd_allows_multiple_auto_rules_without_a_duplicate_error():
    # Two literal "auto" rules aren't a real collision - each resolves to
    # its own free port - unlike two rules naming the same literal port.
    assert vm.parse_hostfwd("tcp::auto-:22,tcp::auto-:80") == ["tcp::auto-:22", "tcp::auto-:80"]


def test_parse_hostfwd_still_validates_guest_port_for_an_auto_rule():
    try:
        vm.parse_hostfwd("tcp::auto-:99999")
        assert False, "expected ValueError"
    except ValueError as e:
        assert "99999" in str(e)


def test_parse_hostfwd_rejects_a_bracketed_ipv6_host_address():
    # QEMU's own hostfwd= rule parser (net/slirp.c's slirp_hostfwd()) only
    # ever calls inet_aton() on the host/guest address - confirmed directly
    # against the current upstream source, which has no bracket-stripping
    # for "[...]" and a "/* TODO: IPv6 */" comment on the guestfwd side -
    # so an IPv6 host address isn't meaningful to real QEMU here, unlike
    # the standalone qemu_boot hostfwd= rule this project builds. This just
    # locks in the resulting, already-correct behavior: _HOSTFWD_RE's
    # hostaddr group ([\w.]*) doesn't match "[" or ":", so a bracketed
    # IPv6 literal fails the same clear "invalid hostfwd rule" ValueError
    # as any other malformed rule, rather than reaching QEMU to fail there.
    try:
        vm.parse_hostfwd("tcp:[::1]:2222-:22")
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr("tcp:[::1]:2222-:22") in str(e)


def test_boot_rejects_hostfwd_port_above_65535_without_creating_a_workdir(monkeypatch):
    created = _track_mkdtemp(monkeypatch)
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, hostfwd="tcp::999999-:22",
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert "999999" in str(e)
    assert created == []


def test_boot_rejects_hostfwd_guest_port_above_65535_without_creating_a_workdir(monkeypatch):
    created = _track_mkdtemp(monkeypatch)
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, hostfwd="tcp::2222-:99999",
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert "99999" in str(e)
    assert created == []


def test_boot_rejects_hostfwd_duplicate_port_without_creating_a_workdir(monkeypatch):
    created = _track_mkdtemp(monkeypatch)
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, hostfwd="tcp::2222-:22,tcp::2222-:80",
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert "2222" in str(e)
    assert created == []


def test_boot_rejects_hostfwd_when_any_rule_in_a_list_is_malformed():
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, hostfwd="tcp::2222-:22,bogus",
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr("bogus") in str(e)


def test_check_hostfwd_port_free_passes_when_port_is_free():
    # Grab a definitely-free ephemeral port, then release it immediately -
    # same tiny TOCTOU window _free_port() itself already has.
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    match = vm._HOSTFWD_RE.match(f"tcp:127.0.0.1:{port}-:22")
    vm._check_hostfwd_port_free(match)  # must not raise


def test_check_hostfwd_port_free_rejects_tcp_port_in_use():
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        port = occupied.getsockname()[1]
        match = vm._HOSTFWD_RE.match(f"tcp:127.0.0.1:{port}-:22")
        try:
            vm._check_hostfwd_port_free(match)
            assert False, "expected ValueError"
        except ValueError as e:
            assert str(port) in str(e)


def test_check_hostfwd_port_free_rejects_udp_port_in_use():
    # proto defaults to tcp, so a udp collision must be checked against a
    # udp-bound socket, not tcp - confirms the proto group is actually used.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        port = occupied.getsockname()[1]
        match = vm._HOSTFWD_RE.match(f"udp:127.0.0.1:{port}-:53")
        try:
            vm._check_hostfwd_port_free(match)
            assert False, "expected ValueError"
        except ValueError as e:
            assert str(port) in str(e)


def test_check_vnc_display_free_passes_when_port_is_free():
    with socket.socket() as s:
        s.bind(("0.0.0.0", 0))
        port = s.getsockname()[1]
    assert port > vm._VNC_BASE_PORT  # ephemeral ports are always well above 5900
    vm._check_vnc_display_free(port - vm._VNC_BASE_PORT)  # must not raise


def test_check_vnc_display_free_rejects_port_in_use():
    with socket.socket() as occupied:
        occupied.bind(("0.0.0.0", 0))
        port = occupied.getsockname()[1]
        assert port > vm._VNC_BASE_PORT
        try:
            vm._check_vnc_display_free(port - vm._VNC_BASE_PORT)
            assert False, "expected ValueError"
        except ValueError as e:
            assert str(port) in str(e)


def test_resolve_hostfwd_rule_leaves_a_literal_port_unchanged():
    assert vm._resolve_hostfwd_rule("tcp::2222-:22") == "tcp::2222-:22"


def test_resolve_hostfwd_rule_substitutes_a_real_port_for_auto():
    resolved = vm._resolve_hostfwd_rule("tcp::auto-:22")
    assert resolved != "tcp::auto-:22"
    match = vm._HOSTFWD_RE.match(resolved)
    assert match is not None
    assert match.group("hostport").isdigit()
    assert match.group("guestport") == "22"
    # the resolved port must itself be free right after resolution - same
    # confirmation _free_port()'s own callers already rely on.
    with socket.socket() as s:
        s.bind(("127.0.0.1", int(match.group("hostport"))))


def test_resolve_hostfwd_rule_gives_each_auto_rule_a_different_port():
    rules = ["tcp::auto-:22", "tcp::auto-:80"]
    resolved = [vm._resolve_hostfwd_rule(r) for r in rules]
    assert resolved[0] != resolved[1]


def test_boot_rejects_hostfwd_port_collision_without_creating_a_workdir(monkeypatch, tmp_path):
    monkeypatch.setattr(vm, "find_qemu", lambda arch: "/nonexistent/qemu-system-x86_64")
    created = _track_mkdtemp(monkeypatch)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        port = occupied.getsockname()[1]
        try:
            vm.boot(
                name="valid-name", arch="x86_64", memory_mb=64,
                iso=str(iso), kernel=None, append=None, initrd=None,
                disk=None, extra_args=None, hostfwd=f"tcp:127.0.0.1:{port}-:22",
            )
            assert False, "expected ValueError"
        except ValueError as e:
            assert str(port) in str(e)
    assert created == []


@pytest.mark.parametrize("culprit", ["append", "initrd"])
def test_boot_rejects_append_or_initrd_without_kernel(culprit):
    # Regression test: QEMU itself rejects -append/-initrd on the command
    # line without -kernel ("-append only allowed with -kernel option"),
    # which used to surface as a confusing "QEMU exited immediately" dump
    # of QEMU's own stderr instead of a clear pre-flight error.
    kwargs = {"append": None, "initrd": None}
    kwargs[culprit] = "something"
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, disk=None, extra_args=None, **kwargs,
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert culprit in str(e)


def test_boot_accepts_append_and_initrd_with_kernel(monkeypatch):
    # Confirms the check doesn't reject the normal kernel+append+initrd
    # combo - it still fails past that point (no qemu-mcp-* fake binary on
    # PATH here), the point is that failure isn't this new check.
    monkeypatch.setattr(vm, "find_qemu", lambda arch: (_ for _ in ()).throw(FileNotFoundError("nope")))
    with pytest.raises(FileNotFoundError):
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso=None, kernel="whatever", append="console=ttyS0", initrd="whatever-initrd",
            disk=None, extra_args=None,
        )


def test_boot_does_not_create_workdir_for_append_without_kernel(monkeypatch):
    created = _track_mkdtemp(monkeypatch)
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append="console=ttyS0", initrd=None,
            disk=None, extra_args=None,
        )
        assert False, "expected ValueError"
    except ValueError:
        pass
    assert created == []


@pytest.mark.parametrize("extra_args", ['-device foo "bar', "'unterminated"])
def test_boot_rejects_malformed_extra_args(extra_args):
    # Regression test: shlex.split() raises a raw ValueError (not caught
    # anywhere) for unbalanced quotes, which used to happen *after*
    # tempfile.mkdtemp() had already created the VM's workdir - since
    # nothing on that path cleans up on failure, every malformed extra_args
    # call leaked a workdir. Validating up front (before mkdtemp is ever
    # called) avoids the leak entirely, so this test only needs to check
    # the early rejection; test_boot_does_not_create_workdir_for_bad_extra_args
    # below confirms mkdtemp is never reached.
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args=extra_args,
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(extra_args) in str(e)


def test_boot_does_not_create_workdir_for_bad_extra_args(monkeypatch):
    created = _track_mkdtemp(monkeypatch)
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args='-device foo "bar',
        )
        assert False, "expected ValueError"
    except ValueError:
        pass
    assert created == []


@pytest.mark.parametrize(
    "extra_args,kwargs",
    [
        # Always-controlled flags: conflict regardless of other params.
        ("-name evil", {}),
        ("-m 512", {}),
        ("-display gtk", {}),
        ("-qmp tcp:127.0.0.1:1234,server,nowait", {}),
        ("-chardev socket,id=serial0,host=127.0.0.1,port=1", {}),
        ("-serial chardev:serial0", {}),
        # Conditional flags: only conflict when the corresponding param is given.
        ("-M q35", {"machine": "virt"}),
        ("-machine q35", {"machine": "virt"}),
        ("-cdrom other.iso", {}),  # iso="whatever" is always given by this test
        ("-boot c", {}),
        ("-kernel other-kernel", {"kernel": "some-kernel"}),
        ("-append console=ttyS1", {"kernel": "some-kernel", "append": "console=ttyS0"}),
        ("-initrd other.img", {"kernel": "some-kernel", "initrd": "some.img"}),
        ("-smp 4", {"smp": 2}),
        # -smp also collides when only a topology param is given, no flat smp=.
        ("-smp 4", {"smp_cores": 2}),
        ("-accel tcg", {"accel": "kvm"}),
        ("-cpu qemu64", {"cpu": "max"}),
        ("-netdev user,id=net0", {"hostfwd": "tcp::2222-:22"}),
        ("-device e1000,netdev=net0", {"hostfwd": "tcp::2222-:22"}),
        ("-no-reboot", {"no_reboot": True}),
        ("-no-shutdown", {"no_shutdown": True}),
        ("-vnc :5", {"vnc_display": 5}),
        # vnc_display=0 is falsy but still "given" - must conflict the same
        # as any other display number, not be mistaken for "not given".
        ("-vnc :5", {"vnc_display": 0}),
    ],
)
def test_boot_rejects_extra_args_that_collide_with_controlled_flags(extra_args, kwargs):
    flag = extra_args.split()[0]
    boot_kwargs = dict(
        name="valid-name", arch="x86_64", memory_mb=64,
        iso="whatever", kernel=None, append=None, initrd=None,
        disk=None, extra_args=extra_args,
    )
    boot_kwargs.update(kwargs)
    try:
        vm.boot(**boot_kwargs)
        assert False, "expected ValueError"
    except ValueError as e:
        assert flag in str(e)


@pytest.mark.parametrize(
    "extra_args,kwargs",
    [
        # -M/-machine only conflict when machine= is actually given.
        ("-M virt", {"machine": None}),
        # -cdrom/-boot only conflict when iso= is actually given.
        ("-cdrom other.iso", {"iso": None, "disk": "some.img"}),
        # -kernel/-append/-initrd only conflict when their own param is given.
        ("-kernel other-kernel", {"kernel": None}),
        # -drive never conflicts, whether or not disk= is given - see
        # test_boot_allows_a_second_drive_in_extra_args_alongside_disk below
        # for the disk= given case, which is the one that used to be rejected.
        ("-drive file=other.img", {"disk": None}),
        # -smp only conflicts when smp= is actually given (and none of the
        # smp_* topology params are given either - all default to None).
        ("-smp 4", {"smp": None}),
        # -accel only conflicts when accel= is actually given.
        ("-accel tcg", {"accel": None}),
        # -cpu only conflicts when cpu= is actually given.
        ("-cpu max", {"cpu": None}),
        # -chardev/-serial never conflict unless they reuse qemu-mcp's own
        # id=serial0 chardev or chardev:serial0 backend - see
        # test_boot_allows_unrelated_chardev_and_serial_in_extra_args below
        # for more cases, this one just confirms it's not a blanket ban.
        ("-chardev socket,id=mon1,path=/tmp/mon1", {}),
        # -netdev/-device never conflict unless hostfwd is actually given (and
        # even then, only when they reuse qemu-mcp's own id=net0/netdev=net0 -
        # see test_boot_allows_unrelated_netdev_and_device_in_extra_args below).
        ("-netdev user,id=net0", {"hostfwd": None}),
        # -no-reboot/-no-shutdown only conflict when their own param is True.
        ("-no-reboot", {"no_reboot": False}),
        ("-no-shutdown", {"no_shutdown": False}),
        # -vnc only conflicts when vnc_display is actually given.
        ("-vnc :5", {"vnc_display": None}),
    ],
)
def test_boot_allows_extra_args_flag_when_its_own_param_is_not_given(extra_args, kwargs):
    # Confirms the check is conditional, not a blanket ban on these flags -
    # only reject a collision when qemu-mcp itself would also set the flag.
    # It still fails past that point (missing qemu binary, nonexistent
    # disk/iso file) - the point is that failure isn't the conflict error.
    boot_kwargs = dict(
        name="valid-name", arch="x86_64", memory_mb=64,
        iso="whatever", kernel=None, append=None, initrd=None,
        disk=None, extra_args=extra_args,
    )
    boot_kwargs.update(kwargs)
    with pytest.raises((ValueError, FileNotFoundError)) as excinfo:
        vm.boot(**boot_kwargs)
    assert "extra_args contains" not in str(excinfo.value)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_allows_a_second_drive_in_extra_args_alongside_disk(tmp_path, monkeypatch):
    # QEMU allows repeated -drive flags for unrelated disks (a boot disk plus
    # a scratch/data disk is a common osdev test pattern) - a second -drive
    # in extra_args pointed at a *different* file from disk= should boot,
    # not be rejected as a pre-flight "collision" the way -m/-M etc. are.
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    disk = tmp_path / "boot.img"
    disk.write_bytes(b"")
    data_disk = tmp_path / "data.img"
    data_disk.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-second-drive", arch="x86_64", memory_mb=64,
            iso=None, kernel=None, append=None, initrd=None,
            disk=str(disk), extra_args=f"-drive file={data_disk},format=raw",
        )
        assert booted.cmdline.count("-drive") == 2
        assert f"file={disk},format=raw" in booted.cmdline
        assert f"file={data_disk},format=raw" in booted.cmdline
    finally:
        booted = vm._vms.pop("boot-with-second-drive", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_allows_unrelated_chardev_and_serial_in_extra_args(tmp_path, monkeypatch):
    # QEMU allows repeated -chardev/-serial for unrelated devices (a second
    # COM port, a chardev backing something else) - only reusing vm.boot()'s
    # own id=serial0 chardev or chardev:serial0 backend should be rejected
    # (test_boot_rejects_extra_args_that_collide_with_controlled_flags above
    # covers that case); an unrelated id/backend should boot fine.
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    disk = tmp_path / "boot.img"
    disk.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-second-serial", arch="x86_64", memory_mb=64,
            iso=None, kernel=None, append=None, initrd=None,
            disk=str(disk),
            extra_args="-chardev socket,id=mon1,path=/tmp/mon1 -serial /dev/null",
        )
        assert booted.cmdline.count("-chardev") == 2
        assert booted.cmdline.count("-serial") == 2
        assert "socket,id=mon1,path=/tmp/mon1" in booted.cmdline
        assert "/dev/null" in booted.cmdline
    finally:
        booted = vm._vms.pop("boot-with-second-serial", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_allows_unrelated_netdev_and_device_in_extra_args(tmp_path, monkeypatch):
    # QEMU allows repeated -netdev/-device for unrelated NICs (the README's
    # own kernel-test example already does this for a guest driver test) -
    # only reusing vm.boot()'s own id=net0 netdev or a -device pointed at
    # netdev=net0 should be rejected when hostfwd is given (covered by
    # test_boot_rejects_extra_args_that_collide_with_controlled_flags above);
    # an unrelated id/netdev should boot fine alongside hostfwd.
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-second-netdev", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, hostfwd="tcp::2222-:22",
            extra_args="-netdev user,id=n1 -device rtl8139,netdev=n1",
        )
        assert booted.cmdline.count("-netdev") == 2
        assert booted.cmdline.count("-device") == 2
        assert "user,id=n1" in booted.cmdline
        assert "rtl8139,netdev=n1" in booted.cmdline
    finally:
        booted = vm._vms.pop("boot-with-second-netdev", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


def test_extra_args_hostfwd_conflict_ignores_unrelated_netdev_and_device():
    # Direct unit coverage of the keyed comparison itself, without going
    # through a full boot() - a bare -netdev/-device with a different
    # id/netdev from qemu-mcp's own id=net0 is never a conflict.
    assert vm._extra_args_hostfwd_conflict(["-netdev", "user,id=n1"]) is None
    assert vm._extra_args_hostfwd_conflict(["-device", "rtl8139,netdev=n1"]) is None


def test_extra_args_hostfwd_conflict_catches_id_and_netdev_reuse():
    assert vm._extra_args_hostfwd_conflict(["-netdev", "user,id=net0,hostfwd=tcp::1-:1"]) == (
        "-netdev user,id=net0,hostfwd=tcp::1-:1"
    )
    assert vm._extra_args_hostfwd_conflict(["-device", "e1000,netdev=net0"]) == (
        "-device e1000,netdev=net0"
    )


def test_extra_args_serial_conflict_ignores_unrelated_chardev_and_serial():
    # Direct unit coverage of the keyed comparison itself, without going
    # through a full boot() - a bare -chardev/-serial with a different
    # id/backend from qemu-mcp's own id=serial0 is never a conflict.
    assert vm._extra_args_serial_conflict(["-chardev", "socket,id=mon1,path=/tmp/x"]) is None
    assert vm._extra_args_serial_conflict(["-serial", "/dev/null"]) is None
    assert vm._extra_args_serial_conflict(["-serial", "chardev:other"]) is None


def test_extra_args_serial_conflict_catches_id_and_backend_reuse():
    assert vm._extra_args_serial_conflict(
        ["-chardev", "socket,id=serial0,host=127.0.0.1,port=1"]
    ) == "-chardev socket,id=serial0,host=127.0.0.1,port=1"
    assert vm._extra_args_serial_conflict(["-serial", "chardev:serial0"]) == "-serial chardev:serial0"


def test_boot_does_not_create_workdir_for_conflicting_extra_args(monkeypatch):
    created = _track_mkdtemp(monkeypatch)
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso="whatever", kernel=None, append=None, initrd=None,
            disk=None, extra_args="-m 512",
        )
        assert False, "expected ValueError"
    except ValueError:
        pass
    assert created == []


class _FakeProc:
    """Stands in for subprocess.Popen: already exited, no real process involved."""

    returncode = 0
    pid = -1

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        pass


class _FakeQMP:
    def command(self, name, **kwargs):
        raise vm.QMPError("no real QEMU in this test")

    def close(self):
        pass


class _FakeSerial:
    def close(self):
        pass


def _register_fake_vm(name, workdir, arch="x86_64", machine=None, hostfwd=None, vnc_display=None):
    fake = vm.VM(
        name=name,
        proc=_FakeProc(),
        qmp=_FakeQMP(),
        workdir=str(workdir),
        serial_path=str(workdir / "serial.log"),
        serial_console=_FakeSerial(),
        qemu_log=str(workdir / "qemu.log"),
        cmdline=["qemu-system-x86_64"],
        arch=arch,
        machine=machine,
        hostfwd=hostfwd,
        vnc_display=vnc_display,
    )
    vm._vms[name] = fake
    return fake


def test_stop_removes_the_vm_workdir(tmp_path):
    workdir = tmp_path / "qemu-mcp-test"
    workdir.mkdir()
    (workdir / "serial.log").write_text("hello")
    _register_fake_vm("cleanup-test", workdir)

    try:
        outcome = vm.stop("cleanup-test", force=True)
    finally:
        vm._vms.pop("cleanup-test", None)

    assert outcome == "already exited"
    assert not workdir.exists()


def test_stop_does_not_evict_a_newer_vm_reusing_the_same_name(tmp_path, monkeypatch):
    # Regression test: stop()'s final registry removal used to be a bare
    # _vms.pop(name, None) with no check that the VM it just finished
    # stopping was still the one registered - but _wait_until_not_in_use
    # (patched here to simulate the race deterministically, no real threads
    # needed) can take real time, long enough for a concurrent qemu_boot of
    # the same name to register its own, unrelated VM in the meantime. A
    # bare pop would delete that new VM's entry out from under it - still
    # running, but now untracked by qemu_list/qemu_stop forever.
    old_workdir = tmp_path / "old"
    old_workdir.mkdir()
    _register_fake_vm("reuse-test", old_workdir)

    new_workdir = tmp_path / "new"
    new_workdir.mkdir()
    new = vm.VM(
        name="reuse-test",
        proc=_RunningFakeProc(),
        qmp=_FakeQMP(),
        workdir=str(new_workdir),
        serial_path=str(new_workdir / "serial.log"),
        serial_console=_FakeSerial(),
        qemu_log=str(new_workdir / "qemu.log"),
        cmdline=["qemu-system-x86_64"],
        arch="x86_64",
    )

    def _fake_wait(name):
        # Stands in for a concurrent qemu_boot() of the same name finishing
        # its own registration while this stop() call is still winding down.
        vm._vms[name] = new

    monkeypatch.setattr(vm, "_wait_until_not_in_use", _fake_wait)

    try:
        outcome = vm.stop("reuse-test", force=True)
        assert vm._vms.get("reuse-test") is new, (
            "stop() evicted a newer VM that reused this name while this call was "
            "still winding down - it's now running but untracked"
        )
    finally:
        vm._vms.pop("reuse-test", None)

    assert outcome == "already exited"
    assert not old_workdir.exists()
    assert new_workdir.exists(), "stop() removed the newer VM's workdir"


class _QuitExitsProc(_FakeProc):
    """Running until quit()/kill() is called, then reports exited."""

    def __init__(self):
        self._running = True

    def poll(self):
        return None if self._running else 0

    def wait(self, timeout=None):
        self._running = False
        return 0

    def kill(self):
        self._running = False


class _PowerdownFailsQMP(_FakeQMP):
    """system_powerdown fails outright (e.g. a broken QMP connection); quit succeeds."""

    def __init__(self):
        self.calls = []

    def command(self, name, **kwargs):
        self.calls.append(name)
        if name == "system_powerdown":
            raise vm.QMPError("qmp unreachable")
        return {}


def test_stop_skips_the_graceful_wait_when_powerdown_itself_fails(tmp_path, monkeypatch):
    # If system_powerdown never reached the guest, waiting up to 10 s for a
    # graceful shutdown that was never requested just delays the fallback
    # kill - regression test for that wasted wait.
    workdir = tmp_path / "qemu-mcp-stop-test"
    workdir.mkdir()
    fake = _register_fake_vm("stop-test", workdir)
    fake.proc = _QuitExitsProc()
    fake.qmp = _PowerdownFailsQMP()

    sleep_calls = []
    monkeypatch.setattr(vm.time, "sleep", lambda s: sleep_calls.append(s))

    try:
        outcome = vm.stop("stop-test", force=False)
    finally:
        vm._vms.pop("stop-test", None)

    assert outcome == "killed"
    assert fake.qmp.calls == ["system_powerdown", "quit"]
    assert sleep_calls == [], "should not sleep waiting for a shutdown that was never requested"


@pytest.mark.parametrize("graceful_timeout_s", [0, -1, -0.5])
def test_stop_rejects_non_positive_graceful_timeout_s(graceful_timeout_s):
    try:
        vm.stop("no-such-vm", force=False, graceful_timeout_s=graceful_timeout_s)
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(graceful_timeout_s) in str(e)


@pytest.mark.parametrize("kill_timeout_s", [0, -1, -0.5])
def test_stop_rejects_non_positive_kill_timeout_s(kill_timeout_s):
    try:
        vm.stop("no-such-vm", force=False, kill_timeout_s=kill_timeout_s)
        assert False, "expected ValueError"
    except ValueError as e:
        assert repr(kill_timeout_s) in str(e)


class _SucceedsQMP(_FakeQMP):
    """Every command succeeds (e.g. system_powerdown reaches the guest)."""

    def command(self, name, **kwargs):
        return {}


def test_stop_honors_graceful_timeout_s(tmp_path, monkeypatch):
    # system_powerdown succeeds but the guest never actually shuts down -
    # the graceful wait should run for exactly graceful_timeout_s / 0.25
    # polls, not the hardcoded 40 (10 s), before falling back to a kill.
    workdir = tmp_path / "qemu-mcp-graceful-timeout-test"
    workdir.mkdir()
    fake = _register_fake_vm("graceful-timeout-test", workdir)
    fake.proc = _QuitExitsProc()
    fake.qmp = _SucceedsQMP()

    sleep_calls = []
    monkeypatch.setattr(vm.time, "sleep", lambda s: sleep_calls.append(s))

    try:
        outcome = vm.stop("graceful-timeout-test", force=False, graceful_timeout_s=0.5)
    finally:
        vm._vms.pop("graceful-timeout-test", None)

    assert outcome == "ACPI ignored, killed"
    assert sleep_calls == [0.25, 0.25]


class _GracefullyExitsProc(_FakeProc):
    """Reports running for `polls_before_exit` polls, then exits cleanly -
    simulates ACPI powerdown actually shutting the guest down mid-wait,
    unlike _QuitExitsProc (never exits on its own) or a proc that's already
    exited before stop() is even called."""

    def __init__(self, polls_before_exit):
        self._polls_before_exit = polls_before_exit
        self._poll_count = 0

    def poll(self):
        self._poll_count += 1
        return None if self._poll_count <= self._polls_before_exit else 0

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


def test_stop_reports_acpi_powerdown_when_guest_shuts_down_gracefully(tmp_path, monkeypatch):
    # Every other stop() test's fake proc either never exits on its own
    # (_QuitExitsProc, forcing the fallback kill path every time) or has
    # already exited before stop() is even called - so the actual common
    # case (system_powerdown reaches the guest, and the guest shuts itself
    # down within graceful_timeout_s, no kill needed) had no test, and the
    # graceful-wait poll loop's own early-exit `break` was never covered.
    workdir = tmp_path / "qemu-mcp-graceful-exit-test"
    workdir.mkdir()
    fake = _register_fake_vm("graceful-exit-test", workdir)
    fake.proc = _GracefullyExitsProc(polls_before_exit=3)
    fake.qmp = _SucceedsQMP()

    sleep_calls = []
    monkeypatch.setattr(vm.time, "sleep", lambda s: sleep_calls.append(s))

    try:
        outcome = vm.stop("graceful-exit-test", force=False)
    finally:
        vm._vms.pop("graceful-exit-test", None)

    assert outcome == "ACPI powerdown"
    assert sleep_calls == [0.25, 0.25], "should stop polling as soon as the guest exits"


class _RecordingWaitProc(_QuitExitsProc):
    def __init__(self):
        super().__init__()
        self.wait_timeouts = []

    def wait(self, timeout=None):
        self.wait_timeouts.append(timeout)
        return super().wait(timeout)


def test_stop_passes_kill_timeout_s_to_proc_wait(tmp_path, monkeypatch):
    workdir = tmp_path / "qemu-mcp-kill-timeout-test"
    workdir.mkdir()
    fake = _register_fake_vm("kill-timeout-test", workdir)
    fake.proc = _RecordingWaitProc()
    fake.qmp = _PowerdownFailsQMP()  # force=True path, skips straight to quit/kill

    monkeypatch.setattr(vm.time, "sleep", lambda s: None)

    try:
        vm.stop("kill-timeout-test", force=False, kill_timeout_s=7.0)
    finally:
        vm._vms.pop("kill-timeout-test", None)

    assert fake.proc.wait_timeouts == [7.0]


class _TimesOutThenKillProc(_FakeProc):
    """wait(timeout=...) times out while running, same as a guest that ignores
    `quit`; kill() then stops it. Records whether something reaped the process
    with a follow-up wait() after kill(), instead of leaving a zombie behind -
    same shape as vm.boot()'s QMP-never-connects branch, which already does
    this (proc.kill() followed by proc.wait())."""

    def __init__(self):
        self._running = True
        self.wait_after_kill_called = False

    def poll(self):
        return None if self._running else 0

    def wait(self, timeout=None):
        if self._running:
            raise subprocess.TimeoutExpired(cmd="qemu-system-x86_64", timeout=timeout)
        self.wait_after_kill_called = True
        return 0

    def kill(self):
        self._running = False


def test_stop_reaps_the_process_after_a_kill_timeout(tmp_path, monkeypatch):
    workdir = tmp_path / "qemu-mcp-kill-reap-test"
    workdir.mkdir()
    fake = _register_fake_vm("kill-reap-test", workdir)
    fake.proc = _TimesOutThenKillProc()
    fake.qmp = _PowerdownFailsQMP()  # force=True path, skips straight to quit/kill

    monkeypatch.setattr(vm.time, "sleep", lambda s: None)

    try:
        outcome = vm.stop("kill-reap-test", force=False, kill_timeout_s=1.0)
    finally:
        vm._vms.pop("kill-reap-test", None)

    assert outcome == "killed"
    assert fake.proc.wait_after_kill_called


class _RecordsCloseQMP(_FakeQMP):
    """command() always succeeds (stands in for a working `quit`); close() is
    observable so a test can assert *when* it happened relative to something
    else, not just that it eventually did."""

    def __init__(self):
        self.closed = threading.Event()

    def command(self, name, **kwargs):
        return {}

    def close(self):
        self.closed.set()


def test_stop_waits_for_in_flight_caller_before_closing_handles(tmp_path):
    # Regression test for the race this backlog item fixed: stop() used to
    # close qmp/serial_console and rmtree the workdir unconditionally, even
    # while a qemu_wait_serial/qemu_wait_screen/qemu_screenshot call was
    # still polling the same VM on another thread - that poll loop's next
    # QMP call or file access would then hit a closed handle or a missing
    # directory instead of the clean result it was about to return on its
    # own. vm.in_use() marks that window; stop() must wait (at least
    # briefly) for it to clear before touching qmp/serial_console/workdir.
    workdir = tmp_path / "qemu-mcp-stop-waits-test"
    workdir.mkdir()
    fake = _register_fake_vm("stop-waits-test", workdir)
    fake.proc = _QuitExitsProc()
    fake.qmp = _RecordsCloseQMP()

    entered = threading.Event()
    released = threading.Event()

    def _hold():
        with vm.in_use("stop-waits-test"):
            entered.set()
            released.wait(timeout=5)

    holder = threading.Thread(target=_hold)
    holder.start()
    try:
        assert entered.wait(timeout=5), "holder thread never entered vm.in_use()"

        stop_result = {}

        def _stop():
            stop_result["outcome"] = vm.stop("stop-waits-test", force=True)

        stopper = threading.Thread(target=_stop)
        stopper.start()
        try:
            time.sleep(0.2)
            assert not fake.qmp.closed.is_set(), (
                "stop() closed qmp while an in-flight caller still held the VM"
            )
            assert workdir.exists(), (
                "stop() removed the workdir while an in-flight caller still held the VM"
            )
        finally:
            released.set()
            stopper.join(timeout=5)

        assert fake.qmp.closed.is_set()
        assert stop_result.get("outcome") == "killed"
        assert not workdir.exists()
    finally:
        holder.join(timeout=5)
        vm._vms.pop("stop-waits-test", None)
        vm._in_use.pop("stop-waits-test", None)


def test_in_use_tracks_concurrent_holders():
    name = "in-use-count-test"
    assert name not in vm._in_use
    with vm.in_use(name):
        assert vm._in_use[name] == 1
        with vm.in_use(name):
            assert vm._in_use[name] == 2
        assert vm._in_use[name] == 1
    assert name not in vm._in_use


class _RunningFakeProc(_FakeProc):
    def poll(self):
        return None


def test_reap_dead_removes_exited_vms_and_keeps_running_ones(tmp_path):
    dead_workdir = tmp_path / "dead"
    dead_workdir.mkdir()
    _register_fake_vm("dead-vm", dead_workdir)

    alive_workdir = tmp_path / "alive"
    alive_workdir.mkdir()
    alive = _register_fake_vm("alive-vm", alive_workdir)
    alive.proc = _RunningFakeProc()

    try:
        reaped = vm.reap_dead()
        assert reaped == ["dead-vm"]
        assert "dead-vm" not in vm._vms
        assert not dead_workdir.exists()
        assert "alive-vm" in vm._vms
        assert alive_workdir.exists()
    finally:
        vm._vms.pop("dead-vm", None)
        still_alive = vm._vms.pop("alive-vm", None)
        if still_alive is not None:
            shutil.rmtree(still_alive.workdir, ignore_errors=True)


def test_reap_dead_waits_for_in_flight_caller_before_closing_handles(tmp_path):
    # Regression test for the race noted as a follow-up to the stop()-waits
    # fix above: reap_dead() (called from qemu_list and the top of boot())
    # used to close qmp/serial_console and rmtree a dead VM's workdir with
    # no wait on vm.in_use() at all, unlike stop(). A qemu_qmp/
    # qemu_serial_send/poll-loop caller still mid-flight against a VM that
    # exited on its own (closed handles, missing workdir) could then hit a
    # closed handle instead of the clean error it would otherwise get.
    workdir = tmp_path / "qemu-mcp-reap-waits-test"
    workdir.mkdir()
    fake = _register_fake_vm("reap-waits-test", workdir)
    fake.qmp = _RecordsCloseQMP()

    entered = threading.Event()
    released = threading.Event()

    def _hold():
        with vm.in_use("reap-waits-test"):
            entered.set()
            released.wait(timeout=5)

    holder = threading.Thread(target=_hold)
    holder.start()
    try:
        assert entered.wait(timeout=5), "holder thread never entered vm.in_use()"

        reap_result = {}

        def _reap():
            reap_result["reaped"] = vm.reap_dead()

        reaper = threading.Thread(target=_reap)
        reaper.start()
        try:
            time.sleep(0.2)
            assert not fake.qmp.closed.is_set(), (
                "reap_dead() closed qmp while an in-flight caller still held the VM"
            )
            assert workdir.exists(), (
                "reap_dead() removed the workdir while an in-flight caller "
                "still held the VM"
            )
        finally:
            released.set()
            reaper.join(timeout=5)

        assert fake.qmp.closed.is_set()
        assert reap_result.get("reaped") == ["reap-waits-test"]
        assert not workdir.exists()
    finally:
        holder.join(timeout=5)
        vm._vms.pop("reap-waits-test", None)
        vm._in_use.pop("reap-waits-test", None)


def test_qemu_list_reports_arch_and_machine(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-list-test"
    workdir.mkdir()
    _register_fake_vm("list-test", workdir, arch="aarch64", machine="virt")

    try:
        rows = server.qemu_list()
    finally:
        vm._vms.pop("list-test", None)

    assert "list-test" in rows
    assert "aarch64" in rows
    assert "-M virt" in rows


def test_qemu_list_omits_machine_note_when_unset(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-list-test2"
    workdir.mkdir()
    _register_fake_vm("list-test2", workdir, arch="x86_64", machine=None)

    try:
        rows = server.qemu_list()
    finally:
        vm._vms.pop("list-test2", None)

    line = next(r for r in rows.splitlines() if r.startswith("list-test2:"))
    assert "x86_64" in line
    assert "-M" not in line


def test_qemu_list_reports_hostfwd(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-list-test3"
    workdir.mkdir()
    _register_fake_vm("list-test3", workdir, hostfwd="tcp::2222-:22")

    try:
        rows = server.qemu_list()
    finally:
        vm._vms.pop("list-test3", None)

    line = next(r for r in rows.splitlines() if r.startswith("list-test3:"))
    assert "hostfwd=tcp::2222-:22" in line


def test_qemu_list_omits_hostfwd_note_when_unset(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-list-test4"
    workdir.mkdir()
    _register_fake_vm("list-test4", workdir, hostfwd=None)

    try:
        rows = server.qemu_list()
    finally:
        vm._vms.pop("list-test4", None)

    line = next(r for r in rows.splitlines() if r.startswith("list-test4:"))
    assert "hostfwd" not in line


def test_qemu_list_reports_vnc_display(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-list-test-vnc"
    workdir.mkdir()
    _register_fake_vm("list-test-vnc", workdir, vnc_display=5)

    try:
        rows = server.qemu_list()
    finally:
        vm._vms.pop("list-test-vnc", None)

    line = next(r for r in rows.splitlines() if r.startswith("list-test-vnc:"))
    assert "VNC on :5" in line


def test_qemu_list_reports_vnc_display_zero(tmp_path):
    # vnc_display=0 is falsy but a legitimate display number - must still
    # show up, not be mistaken for "not given" the way max_runtime_note's
    # own `if vm.max_runtime_s is not None` guard already avoids for 0.0.
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-list-test-vnc0"
    workdir.mkdir()
    _register_fake_vm("list-test-vnc0", workdir, vnc_display=0)

    try:
        rows = server.qemu_list()
    finally:
        vm._vms.pop("list-test-vnc0", None)

    line = next(r for r in rows.splitlines() if r.startswith("list-test-vnc0:"))
    assert "VNC on :0" in line


def test_qemu_list_omits_vnc_note_when_unset(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-list-test-no-vnc"
    workdir.mkdir()
    _register_fake_vm("list-test-no-vnc", workdir, vnc_display=None)

    try:
        rows = server.qemu_list()
    finally:
        vm._vms.pop("list-test-no-vnc", None)

    line = next(r for r in rows.splitlines() if r.startswith("list-test-no-vnc:"))
    assert "VNC" not in line


def test_qemu_list_reports_max_runtime_s_remaining(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-list-test5"
    workdir.mkdir()
    fake = _register_fake_vm("list-test5", workdir)
    fake.max_runtime_s = 30.0

    try:
        rows = server.qemu_list()
    finally:
        vm._vms.pop("list-test5", None)

    line = next(r for r in rows.splitlines() if r.startswith("list-test5:"))
    match = re.search(r"auto-stops in (\d+)s", line)
    assert match is not None, line
    assert 0 <= int(match.group(1)) <= 30


def test_qemu_list_omits_max_runtime_note_when_unset(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-list-test6"
    workdir.mkdir()
    _register_fake_vm("list-test6", workdir)

    try:
        rows = server.qemu_list()
    finally:
        vm._vms.pop("list-test6", None)

    line = next(r for r in rows.splitlines() if r.startswith("list-test6:"))
    assert "auto-stops" not in line


class _QueryStatusQMP(_FakeQMP):
    """Answers query-status with a fixed status; anything else is a test bug."""

    def __init__(self, status):
        self.status = status

    def command(self, name, **kwargs):
        if name == "query-status":
            return {"status": self.status}
        raise vm.QMPError(f"unexpected command in test: {name!r}")


def test_qemu_list_notes_a_paused_vm(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-list-paused-test"
    workdir.mkdir()
    fake = _register_fake_vm("list-paused-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _QueryStatusQMP("paused")

    try:
        rows = server.qemu_list()
    finally:
        vm._vms.pop("list-paused-test", None)

    line = next(r for r in rows.splitlines() if r.startswith("list-paused-test:"))
    assert "running (paused)" in line


def test_qemu_list_does_not_note_a_running_vm_as_paused(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-list-running-test"
    workdir.mkdir()
    fake = _register_fake_vm("list-running-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _QueryStatusQMP("running")

    try:
        rows = server.qemu_list()
    finally:
        vm._vms.pop("list-running-test", None)

    line = next(r for r in rows.splitlines() if r.startswith("list-running-test:"))
    assert line.startswith("list-running-test: running,")
    assert "paused" not in line


def test_qemu_list_falls_back_to_plain_running_when_query_status_fails(tmp_path):
    # _FakeQMP.command always raises QMPError - stands in for a VM whose QMP
    # connection can't answer right now (mid-command, or just dropped).
    # qemu_list must not fail the whole listing over one VM's failed
    # query-status call.
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-list-query-fails-test"
    workdir.mkdir()
    fake = _register_fake_vm("list-query-fails-test", workdir)
    fake.proc = _RunningFakeProc()

    try:
        rows = server.qemu_list()
    finally:
        vm._vms.pop("list-query-fails-test", None)

    line = next(r for r in rows.splitlines() if r.startswith("list-query-fails-test:"))
    assert line.startswith("list-query-fails-test: running,")
    assert "paused" not in line


def test_qemu_list_shows_an_exited_vm_once_then_reaps_it(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-reap-test"
    workdir.mkdir()
    _register_fake_vm("reap-test", workdir)

    try:
        first = server.qemu_list()
        assert "reap-test" in first
        assert "exited(0)" in first
        assert not workdir.exists()
        assert "reap-test" not in vm._vms

        second = server.qemu_list()
        assert "reap-test" not in second
    finally:
        vm._vms.pop("reap-test", None)


def test_get_vm_raises_for_an_exited_vm(tmp_path):
    workdir = tmp_path / "qemu-mcp-getvm-test"
    workdir.mkdir()
    _register_fake_vm("getvm-test", workdir)

    try:
        try:
            vm.get_vm("getvm-test")
            assert False, "expected RuntimeError"
        except RuntimeError as e:
            assert "has exited" in str(e)
    finally:
        vm._vms.pop("getvm-test", None)


def test_get_vm_any_returns_an_exited_vm_without_raising(tmp_path):
    workdir = tmp_path / "qemu-mcp-getvmany-test"
    workdir.mkdir()
    registered = _register_fake_vm("getvmany-test", workdir)

    try:
        assert vm.get_vm_any("getvmany-test") is registered
    finally:
        vm._vms.pop("getvmany-test", None)


def test_get_vm_any_raises_keyerror_for_an_unregistered_name():
    try:
        vm.get_vm_any("no-such-vm")
        assert False, "expected KeyError"
    except KeyError as e:
        assert "no-such-vm" in str(e)


class _ScreendumpQMP(_FakeQMP):
    """Writes fixed PPM bytes to whatever filename screendump is given."""

    def __init__(self, ppm_bytes):
        self.ppm_bytes = ppm_bytes
        self.filenames = []

    def command(self, name, **kwargs):
        assert name == "screendump"
        filename = kwargs["filename"]
        self.filenames.append(filename)
        with open(filename, "wb") as f:
            f.write(self.ppm_bytes)
        return {}


_ONE_PIXEL_PPM = b"P6\n1 1\n255\n" + bytes([255, 0, 0])


def test_qemu_screenshot_uses_a_unique_tempfile_and_cleans_up(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-screenshot-test"
    workdir.mkdir()
    fake = _register_fake_vm("screenshot-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _ScreendumpQMP(_ONE_PIXEL_PPM)

    try:
        image = server.qemu_screenshot(name="screenshot-test")
        assert image.data[:8] == b"\x89PNG\r\n\x1a\n"
        # Same fixed name every call would race under concurrent callers -
        # each call must get its own file, and none should be left behind.
        server.qemu_screenshot(name="screenshot-test")
        assert len(set(fake.qmp.filenames)) == 2
        assert list(workdir.glob("*.ppm")) == []
    finally:
        vm._vms.pop("screenshot-test", None)


def test_qemu_screenshot_tolerates_cleanup_failure_on_the_tempfile(tmp_path, monkeypatch):
    # The finally block's `except OSError: pass` around os.remove(ppm) - for
    # when the tempfile is already gone (qemu_stop's bounded wait raced it
    # away) or otherwise unremovable - had no test anywhere; every existing
    # screenshot test only ever exercises the case where os.remove succeeds.
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-screenshot-cleanup-test"
    workdir.mkdir()
    fake = _register_fake_vm("screenshot-cleanup-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _ScreendumpQMP(_ONE_PIXEL_PPM)

    def _raise(path):
        raise OSError("tempfile already gone")

    monkeypatch.setattr(server.os, "remove", _raise)

    try:
        image = server.qemu_screenshot(name="screenshot-cleanup-test")
        assert image.data[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        vm._vms.pop("screenshot-cleanup-test", None)


class _CrashDuringScreendumpProc(_FakeProc):
    """Reports running until screendump is issued, then looks exited -
    simulates QEMU dying between the screendump command and its file write."""

    def __init__(self):
        self._running = True
        self.returncode = 1

    def poll(self):
        return None if self._running else self.returncode


class _CrashDuringScreendumpQMP(_FakeQMP):
    """screendump 'succeeds' (no QMPError) but never writes the file, as if
    QEMU crashed right after accepting the command."""

    def __init__(self, proc):
        self.proc = proc

    def command(self, name, **kwargs):
        assert name == "screendump"
        self.proc._running = False
        return {}


def test_qemu_screenshot_raises_clearly_if_vm_exits_mid_screendump(tmp_path, monkeypatch):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-screenshot-crash-test"
    workdir.mkdir()
    fake = _register_fake_vm("screenshot-crash-test", workdir)
    fake.proc = _CrashDuringScreendumpProc()
    fake.qmp = _CrashDuringScreendumpQMP(fake.proc)
    monkeypatch.setattr(server.time, "sleep", lambda s: None)

    try:
        with pytest.raises(RuntimeError, match="exited while taking a screenshot"):
            server.qemu_screenshot(name="screenshot-crash-test")
        assert list(workdir.glob("*.ppm")) == [], "the empty tempfile must still be cleaned up"
    finally:
        vm._vms.pop("screenshot-crash-test", None)


class _StuckScreendumpQMP(_FakeQMP):
    """screendump 'succeeds' (no QMPError) but never writes the file, while
    the VM keeps running - simulates a screendump that's simply slow to
    land (heavy guest load, slow host disk I/O) rather than a VM exit."""

    def command(self, name, **kwargs):
        assert name == "screendump"
        return {}


def test_qemu_screenshot_raises_clearly_if_screendump_never_writes_while_running(
    tmp_path, monkeypatch
):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-screenshot-stuck-test"
    workdir.mkdir()
    fake = _register_fake_vm("screenshot-stuck-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _StuckScreendumpQMP()
    monkeypatch.setattr(server.time, "sleep", lambda s: None)

    try:
        with pytest.raises(RuntimeError, match="produced no data"):
            server.qemu_screenshot(name="screenshot-stuck-test")
        assert list(workdir.glob("*.ppm")) == [], "the empty tempfile must still be cleaned up"
    finally:
        vm._vms.pop("screenshot-stuck-test", None)


def test_qemu_wait_screen_raises_clearly_if_screendump_never_writes_while_running(
    tmp_path, monkeypatch
):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-wait-screen-stuck-test"
    workdir.mkdir()
    fake = _register_fake_vm("wait-screen-stuck-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _StuckScreendumpQMP()
    monkeypatch.setattr(server.time, "sleep", lambda s: None)

    try:
        with pytest.raises(RuntimeError, match="produced no data"):
            server.qemu_wait_screen(
                name="wait-screen-stuck-test", timeout_s=5, poll_interval_s=0.01, stable_polls=1
            )
        assert list(workdir.glob("*.ppm")) == [], "the empty tempfile must still be cleaned up"
    finally:
        vm._vms.pop("wait-screen-stuck-test", None)


def test_qemu_wait_screen_uses_a_unique_tempfile_and_cleans_up(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-wait-screen-test"
    workdir.mkdir()
    fake = _register_fake_vm("wait-screen-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _ScreendumpQMP(_ONE_PIXEL_PPM)

    try:
        result = server.qemu_wait_screen(
            name="wait-screen-test", timeout_s=5, poll_interval_s=0.01, stable_polls=2
        )
        assert result.startswith("SETTLED")
        assert len(fake.qmp.filenames) == 2
        assert fake.qmp.filenames[0] == fake.qmp.filenames[1], (
            "polls within one call may reuse a file, just not across calls/tools"
        )
        assert list(workdir.glob("*.ppm")) == []
    finally:
        vm._vms.pop("wait-screen-test", None)


def test_qemu_wait_screen_tolerates_cleanup_failure_on_the_tempfile(tmp_path, monkeypatch):
    # Same untested `except OSError: pass` guard as qemu_screenshot's matching
    # finally block (see test_qemu_screenshot_tolerates_cleanup_failure_on_the_tempfile).
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-wait-screen-cleanup-test"
    workdir.mkdir()
    fake = _register_fake_vm("wait-screen-cleanup-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _ScreendumpQMP(_ONE_PIXEL_PPM)

    def _raise(path):
        raise OSError("tempfile already gone")

    monkeypatch.setattr(server.os, "remove", _raise)

    try:
        result = server.qemu_wait_screen(
            name="wait-screen-cleanup-test", timeout_s=5, poll_interval_s=0.01, stable_polls=2
        )
        assert result.startswith("SETTLED")
    finally:
        vm._vms.pop("wait-screen-cleanup-test", None)


def test_qemu_wait_screen_reports_exited_not_settled_if_vm_exits_mid_screendump(
    tmp_path, monkeypatch
):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-wait-screen-crash-test"
    workdir.mkdir()
    fake = _register_fake_vm("wait-screen-crash-test", workdir)
    fake.proc = _CrashDuringScreendumpProc()
    fake.qmp = _CrashDuringScreendumpQMP(fake.proc)
    monkeypatch.setattr(server.time, "sleep", lambda s: None)

    try:
        # stable_polls=1 means a single poll would normally be enough to
        # report SETTLED - the VM-exited check must win the race instead,
        # even though the (empty, never-written) ppm file hashes just fine.
        result = server.qemu_wait_screen(
            name="wait-screen-crash-test", timeout_s=5, poll_interval_s=0.01, stable_polls=1
        )
        assert result.startswith("VM EXITED"), (
            "an empty frame from a mid-screendump crash must not count as a settled frame"
        )
        assert list(workdir.glob("*.ppm")) == []
    finally:
        vm._vms.pop("wait-screen-crash-test", None)


class _AssertsInUseQMP(_FakeQMP):
    """screendump 'succeeds' like _ScreendumpQMP, while also recording
    whether vm._in_use shows the caller as registered at the moment it's
    called - proves the tool itself is wired to vm.in_use(), not just that
    the context manager works in isolation."""

    def __init__(self, vm_name, ppm_bytes):
        self.vm_name = vm_name
        self.ppm_bytes = ppm_bytes
        self.observed_in_use = None

    def command(self, name, **kwargs):
        assert name == "screendump"
        self.observed_in_use = vm._in_use.get(self.vm_name, 0)
        with open(kwargs["filename"], "wb") as f:
            f.write(self.ppm_bytes)
        return {}


def test_qemu_screenshot_marks_the_vm_in_use_while_it_runs(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-screenshot-inuse-test"
    workdir.mkdir()
    fake = _register_fake_vm("screenshot-inuse-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUseQMP("screenshot-inuse-test", _ONE_PIXEL_PPM)

    try:
        server.qemu_screenshot(name="screenshot-inuse-test")
        assert fake.qmp.observed_in_use == 1
        assert "screenshot-inuse-test" not in vm._in_use, (
            "must be released again once the call returns"
        )
    finally:
        vm._vms.pop("screenshot-inuse-test", None)


class _AssertsInUseSerial:
    """send() 'succeeds' while recording whether vm._in_use shows the caller
    as registered at the moment it's called - same proof-of-wiring shape as
    _AssertsInUseQMP above, for qemu_serial_send's serial_console.send()."""

    def __init__(self, vm_name):
        self.vm_name = vm_name
        self.observed_in_use = None
        self.sent = None

    def send(self, text):
        self.observed_in_use = vm._in_use.get(self.vm_name, 0)
        self.sent = text

    def close(self):
        pass


def test_qemu_serial_send_marks_the_vm_in_use_while_it_runs(tmp_path):
    # Regression test: qemu_serial_send didn't hold vm.in_use() while writing,
    # so a qemu_stop racing a concurrent qemu_serial_send could close the
    # serial connection out from under it instead of waiting, same class of
    # bug already fixed for qemu_wait_serial/qemu_wait_screen/qemu_screenshot.
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-serialsend-inuse-test"
    workdir.mkdir()
    fake = _register_fake_vm("serialsend-inuse-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.serial_console = _AssertsInUseSerial("serialsend-inuse-test")

    try:
        server.qemu_serial_send(name="serialsend-inuse-test", text="hello\n")
        assert fake.serial_console.observed_in_use == 1
        assert fake.serial_console.sent == "hello\n"
        assert "serialsend-inuse-test" not in vm._in_use, (
            "must be released again once the call returns"
        )
    finally:
        vm._vms.pop("serialsend-inuse-test", None)


class _AssertsInUseRawQMP(_FakeQMP):
    """command() 'succeeds' while recording whether vm._in_use shows the
    caller as registered at the moment it's called - same proof-of-wiring
    shape as _AssertsInUseQMP above, for the raw qemu_qmp escape hatch."""

    def __init__(self, vm_name):
        self.vm_name = vm_name
        self.observed_in_use = None

    def command(self, name, **kwargs):
        self.observed_in_use = vm._in_use.get(self.vm_name, 0)
        return {"name": name, "kwargs": kwargs}


def test_qemu_qmp_marks_the_vm_in_use_while_it_runs(tmp_path):
    # Regression test: qemu_qmp (the raw escape hatch) didn't hold
    # vm.in_use() while its command was in flight, so a qemu_stop racing a
    # concurrent qemu_qmp call could close the QMP connection out from under
    # it instead of waiting - same gap test_qemu_serial_send_marks_the_vm_in_use_while_it_runs
    # just fixed for qemu_serial_send.
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-qmp-inuse-test"
    workdir.mkdir()
    fake = _register_fake_vm("qmp-inuse-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUseRawQMP("qmp-inuse-test")

    try:
        result = server.qemu_qmp(name="qmp-inuse-test", command="query-status")
        assert fake.qmp.observed_in_use == 1
        assert "qmp-inuse-test" not in vm._in_use, (
            "must be released again once the call returns"
        )
        assert "query-status" in result
    finally:
        vm._vms.pop("qmp-inuse-test", None)


def test_qemu_change_media_rejects_a_missing_path(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-changemedia-missing"
    workdir.mkdir()
    fake = _register_fake_vm("changemedia-missing", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _RecordingQMP({})
    missing = str(tmp_path / "no-such.iso")

    try:
        with pytest.raises(FileNotFoundError) as exc_info:
            server.qemu_change_media(name="changemedia-missing", device="ide1-cd0", path=missing)
    finally:
        vm._vms.pop("changemedia-missing", None)

    assert missing in str(exc_info.value)
    assert fake.qmp.calls == [], "must fail before ever touching QMP"


def test_qemu_change_media_passes_id_filename_and_force_to_qmp(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-changemedia-ok"
    workdir.mkdir()
    fake = _register_fake_vm("changemedia-ok", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _RecordingQMP({})
    disk = tmp_path / "new.iso"
    disk.write_bytes(b"iso")

    try:
        out = server.qemu_change_media(name="changemedia-ok", device="ide1-cd0", path=str(disk))
    finally:
        vm._vms.pop("changemedia-ok", None)

    assert fake.qmp.calls == [
        ("blockdev-change-medium", {"id": "ide1-cd0", "filename": str(disk), "force": False})
    ]
    # The tool formats the path with !r, which doubles backslashes on Windows.
    assert "ide1-cd0" in out and repr(str(disk)) in out


def test_qemu_change_media_passes_format_and_force_when_given(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-changemedia-format"
    workdir.mkdir()
    fake = _register_fake_vm("changemedia-format", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _RecordingQMP({})
    disk = tmp_path / "new.qcow2"
    disk.write_bytes(b"qcow2")

    try:
        server.qemu_change_media(
            name="changemedia-format", device="scsi0-0-0", path=str(disk),
            format="qcow2", force=True,
        )
    finally:
        vm._vms.pop("changemedia-format", None)

    assert fake.qmp.calls == [
        ("blockdev-change-medium",
         {"id": "scsi0-0-0", "filename": str(disk), "force": True, "format": "qcow2"})
    ]


def test_qemu_change_media_records_the_new_path_in_media_paths(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-changemedia-records"
    workdir.mkdir()
    fake = _register_fake_vm("changemedia-records", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _RecordingQMP({})
    disk = tmp_path / "new.iso"
    disk.write_bytes(b"iso")

    try:
        server.qemu_change_media(name="changemedia-records", device="ide1-cd0", path=str(disk))
        assert fake.media_paths == {"ide1-cd0": os.path.realpath(str(disk))}
        # qemu_disk_resize's running-VM check must now see it too, even
        # though it never appeared on this VM's (fake, empty) cmdline.
        with pytest.raises(RuntimeError, match="changemedia-records"):
            vm.disk_resize(str(disk), "20G")
    finally:
        vm._vms.pop("changemedia-records", None)


def test_qemu_change_media_does_not_record_the_path_when_qmp_fails(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-changemedia-qmpfail"
    workdir.mkdir()
    fake = _register_fake_vm("changemedia-qmpfail", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _FakeQMP()  # command() always raises QMPError
    disk = tmp_path / "new.iso"
    disk.write_bytes(b"iso")

    try:
        with pytest.raises(vm.QMPError):
            server.qemu_change_media(name="changemedia-qmpfail", device="ide1-cd0", path=str(disk))
        assert fake.media_paths == {}, "a failed swap must not be recorded as attached"
    finally:
        vm._vms.pop("changemedia-qmpfail", None)


class _AssertsInUseChangeMediaQMP(_FakeQMP):
    """command() 'succeeds' while recording whether vm._in_use shows the
    caller as registered at the moment it's called - same proof-of-wiring
    shape as _AssertsInUseRawQMP above, for qemu_change_media."""

    def __init__(self, vm_name):
        self.vm_name = vm_name
        self.observed_in_use = None

    def command(self, name, **kwargs):
        self.observed_in_use = vm._in_use.get(self.vm_name, 0)
        return {}


def test_qemu_change_media_marks_the_vm_in_use_while_it_runs(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-changemedia-inuse"
    workdir.mkdir()
    fake = _register_fake_vm("changemedia-inuse", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUseChangeMediaQMP("changemedia-inuse")
    disk = tmp_path / "new.iso"
    disk.write_bytes(b"iso")

    try:
        server.qemu_change_media(name="changemedia-inuse", device="ide1-cd0", path=str(disk))
        assert fake.qmp.observed_in_use == 1
        assert "changemedia-inuse" not in vm._in_use, (
            "must be released again once the call returns"
        )
    finally:
        vm._vms.pop("changemedia-inuse", None)


class _AssertsInUsePauseResumeQMP(_FakeQMP):
    """Same proof-of-wiring shape as _AssertsInUseChangeMediaQMP, for
    qemu_pause/qemu_resume - also records the QMP command name sent, to
    confirm qemu_pause/qemu_resume send exactly "stop"/"cont"."""

    def __init__(self, vm_name):
        self.vm_name = vm_name
        self.observed_in_use = None
        self.calls = []

    def command(self, name, **kwargs):
        self.calls.append(name)
        self.observed_in_use = vm._in_use.get(self.vm_name, 0)
        return {}


def test_qemu_pause_sends_stop_and_marks_the_vm_in_use(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-pause-inuse"
    workdir.mkdir()
    fake = _register_fake_vm("pause-inuse", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUsePauseResumeQMP("pause-inuse")

    try:
        out = server.qemu_pause(name="pause-inuse")
        assert fake.qmp.calls == ["stop"]
        assert fake.qmp.observed_in_use == 1
        assert "pause-inuse" not in vm._in_use, (
            "must be released again once the call returns"
        )
        assert out == "paused 'pause-inuse'"
    finally:
        vm._vms.pop("pause-inuse", None)


def test_qemu_resume_sends_cont_and_marks_the_vm_in_use(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-resume-inuse"
    workdir.mkdir()
    fake = _register_fake_vm("resume-inuse", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUsePauseResumeQMP("resume-inuse")

    try:
        out = server.qemu_resume(name="resume-inuse")
        assert fake.qmp.calls == ["cont"]
        assert fake.qmp.observed_in_use == 1
        assert "resume-inuse" not in vm._in_use, (
            "must be released again once the call returns"
        )
        assert out == "resumed 'resume-inuse'"
    finally:
        vm._vms.pop("resume-inuse", None)


class _HMPQMP(_FakeQMP):
    """human-monitor-command returns whatever text the fake HMP command prints."""

    def __init__(self, output):
        self.output = output

    def command(self, name, **kwargs):
        assert name == "human-monitor-command"
        return self.output


def test_qemu_snapshot_save_reports_success_on_empty_hmp_output(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-snap-save-ok"
    workdir.mkdir()
    fake = _register_fake_vm("snap-save-ok", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _HMPQMP("")

    try:
        out = server.qemu_snapshot_save(name="snap-save-ok", tag="clean-boot")
    finally:
        vm._vms.pop("snap-save-ok", None)

    assert out == "saved snapshot 'clean-boot' for VM 'snap-save-ok'"


def test_qemu_snapshot_save_surfaces_hmp_error_instead_of_claiming_success(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-snap-save-fail"
    workdir.mkdir()
    fake = _register_fake_vm("snap-save-fail", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _HMPQMP("Error: Device 'ide0-hd0' does not support snapshots\n")

    try:
        out = server.qemu_snapshot_save(name="snap-save-fail", tag="clean-boot")
    finally:
        vm._vms.pop("snap-save-fail", None)

    assert "may have FAILED" in out
    assert "does not support snapshots" in out


def test_qemu_snapshot_load_surfaces_hmp_error_instead_of_claiming_success(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-snap-load-fail"
    workdir.mkdir()
    fake = _register_fake_vm("snap-load-fail", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _HMPQMP("Error: unable to find snapshot 'missing'\n")

    try:
        out = server.qemu_snapshot_load(name="snap-load-fail", tag="missing")
    finally:
        vm._vms.pop("snap-load-fail", None)

    assert "may have FAILED" in out
    assert "unable to find snapshot" in out


def test_qemu_snapshot_load_reports_success_on_empty_hmp_output(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-snap-load-ok"
    workdir.mkdir()
    fake = _register_fake_vm("snap-load-ok", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _HMPQMP("")

    try:
        out = server.qemu_snapshot_load(name="snap-load-ok", tag="clean-boot")
    finally:
        vm._vms.pop("snap-load-ok", None)

    assert out == "loaded snapshot 'clean-boot' for VM 'snap-load-ok'"


def test_qemu_snapshot_delete_reports_success_on_empty_hmp_output(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-snap-delete-ok"
    workdir.mkdir()
    fake = _register_fake_vm("snap-delete-ok", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _HMPQMP("")

    try:
        out = server.qemu_snapshot_delete(name="snap-delete-ok", tag="clean-boot")
    finally:
        vm._vms.pop("snap-delete-ok", None)

    assert out == "deleted snapshot 'clean-boot' for VM 'snap-delete-ok'"


def test_qemu_snapshot_delete_surfaces_hmp_error_instead_of_claiming_success(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-snap-delete-fail"
    workdir.mkdir()
    fake = _register_fake_vm("snap-delete-fail", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _HMPQMP("Error: snapshot 'missing' not found\n")

    try:
        out = server.qemu_snapshot_delete(name="snap-delete-fail", tag="missing")
    finally:
        vm._vms.pop("snap-delete-fail", None)

    assert "may have FAILED" in out
    assert "not found" in out


def test_qemu_snapshot_list_returns_raw_hmp_output(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-snap-list-ok"
    workdir.mkdir()
    fake = _register_fake_vm("snap-list-ok", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _HMPQMP("Tag  VM size  Date  VM clock\nclean-boot  1G  ...\n")

    try:
        out = server.qemu_snapshot_list(name="snap-list-ok")
    finally:
        vm._vms.pop("snap-list-ok", None)

    assert out == "Tag  VM size  Date  VM clock\nclean-boot  1G  ..."


def test_qemu_snapshot_list_reports_placeholder_on_empty_hmp_output(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-snap-list-empty"
    workdir.mkdir()
    fake = _register_fake_vm("snap-list-empty", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _HMPQMP("")

    try:
        out = server.qemu_snapshot_list(name="snap-list-empty")
    finally:
        vm._vms.pop("snap-list-empty", None)

    assert out == "(no snapshot info returned)"


class _AssertsInUseHMPQMP(_FakeQMP):
    """Like _HMPQMP, but records whether vm._in_use shows the caller as
    registered at the moment command() is called - same proof-of-wiring
    shape as _AssertsInUseQMP/_AssertsInUseRawQMP, for the four snapshot
    tools, which didn't hold vm.in_use() at all until this fix."""

    def __init__(self, vm_name, output=""):
        self.vm_name = vm_name
        self.output = output
        self.observed_in_use = None

    def command(self, name, **kwargs):
        self.observed_in_use = vm._in_use.get(self.vm_name, 0)
        return self.output


def test_qemu_snapshot_save_marks_the_vm_in_use_while_it_runs(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-snap-save-inuse"
    workdir.mkdir()
    fake = _register_fake_vm("snap-save-inuse", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUseHMPQMP("snap-save-inuse")

    try:
        server.qemu_snapshot_save(name="snap-save-inuse", tag="clean-boot")
        assert fake.qmp.observed_in_use == 1
        assert "snap-save-inuse" not in vm._in_use, (
            "must be released again once the call returns"
        )
    finally:
        vm._vms.pop("snap-save-inuse", None)


def test_qemu_snapshot_load_marks_the_vm_in_use_while_it_runs(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-snap-load-inuse"
    workdir.mkdir()
    fake = _register_fake_vm("snap-load-inuse", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUseHMPQMP("snap-load-inuse")

    try:
        server.qemu_snapshot_load(name="snap-load-inuse", tag="clean-boot")
        assert fake.qmp.observed_in_use == 1
        assert "snap-load-inuse" not in vm._in_use, (
            "must be released again once the call returns"
        )
    finally:
        vm._vms.pop("snap-load-inuse", None)


def test_qemu_snapshot_delete_marks_the_vm_in_use_while_it_runs(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-snap-delete-inuse"
    workdir.mkdir()
    fake = _register_fake_vm("snap-delete-inuse", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUseHMPQMP("snap-delete-inuse")

    try:
        server.qemu_snapshot_delete(name="snap-delete-inuse", tag="clean-boot")
        assert fake.qmp.observed_in_use == 1
        assert "snap-delete-inuse" not in vm._in_use, (
            "must be released again once the call returns"
        )
    finally:
        vm._vms.pop("snap-delete-inuse", None)


def test_qemu_snapshot_list_marks_the_vm_in_use_while_it_runs(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-snap-list-inuse"
    workdir.mkdir()
    fake = _register_fake_vm("snap-list-inuse", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUseHMPQMP("snap-list-inuse")

    try:
        server.qemu_snapshot_list(name="snap-list-inuse")
        assert fake.qmp.observed_in_use == 1
        assert "snap-list-inuse" not in vm._in_use, (
            "must be released again once the call returns"
        )
    finally:
        vm._vms.pop("snap-list-inuse", None)


class _RecordingQMP(_FakeQMP):
    """Records the command name and kwargs it was called with, returns a fixed result."""

    def __init__(self, result):
        self.result = result
        self.calls = []

    def command(self, name, **kwargs):
        self.calls.append((name, kwargs))
        return self.result


def test_qemu_qmp_returns_the_result_as_indented_json(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-qmp-ok"
    workdir.mkdir()
    fake = _register_fake_vm("qmp-ok", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _RecordingQMP({"status": "running", "singlestep": False})

    try:
        out = server.qemu_qmp(name="qmp-ok", command="query-status")
    finally:
        vm._vms.pop("qmp-ok", None)

    assert json.loads(out) == {"status": "running", "singlestep": False}
    assert fake.qmp.calls == [("query-status", {})]


def test_qemu_qmp_passes_arguments_through_as_kwargs(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-qmp-args"
    workdir.mkdir()
    fake = _register_fake_vm("qmp-args", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _RecordingQMP({})

    try:
        server.qemu_qmp(
            name="qmp-args",
            command="human-monitor-command",
            arguments={"command-line": "info status"},
        )
    finally:
        vm._vms.pop("qmp-args", None)

    assert fake.qmp.calls == [
        ("human-monitor-command", {"command-line": "info status"})
    ]


def test_qemu_qmp_serializes_values_json_cannot_handle_natively(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-qmp-nonserializable"
    workdir.mkdir()
    fake = _register_fake_vm("qmp-nonserializable", workdir)
    fake.proc = _RunningFakeProc()
    # A plain json.dumps(result) would raise TypeError here; qemu_qmp's
    # default=str must fall back to stringifying it instead.
    fake.qmp = _RecordingQMP({"id": uuid.UUID(int=0)})

    try:
        out = server.qemu_qmp(name="qmp-nonserializable", command="query-uuid")
    finally:
        vm._vms.pop("qmp-nonserializable", None)

    assert json.loads(out) == {"id": "00000000-0000-0000-0000-000000000000"}


def test_qemu_serial_reads_the_tail_after_the_vm_has_exited(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-serial-exited-test"
    workdir.mkdir()
    (workdir / "serial.log").write_text("line one\nline two\n")
    _register_fake_vm("serial-exited-test", workdir)

    try:
        out = server.qemu_serial(name="serial-exited-test")
    finally:
        vm._vms.pop("serial-exited-test", None)

    assert "VM exited, code 0" in out
    assert "line one" in out
    assert "line two" in out


def test_serial_resource_reads_full_output_for_a_running_vm(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-serial-resource-running"
    workdir.mkdir()
    (workdir / "serial.log").write_text("boot line\nlogin: ")
    fake = _register_fake_vm("serial-resource-running", workdir)
    fake.proc = _RunningFakeProc()

    try:
        out = server.serial_resource(name="serial-resource-running")
    finally:
        vm._vms.pop("serial-resource-running", None)

    assert out == "boot line\nlogin: "


def test_serial_resource_reports_exited_vm(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-serial-resource-exited"
    workdir.mkdir()
    (workdir / "serial.log").write_text("line one\nline two\n")
    _register_fake_vm("serial-resource-exited", workdir)

    try:
        out = server.serial_resource(name="serial-resource-exited")
    finally:
        vm._vms.pop("serial-resource-exited", None)

    assert "VM exited, code 0" in out
    assert "line one" in out
    assert "line two" in out


def test_serial_resource_reports_no_output_yet(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-serial-resource-empty"
    workdir.mkdir()
    fake = _register_fake_vm("serial-resource-empty", workdir)
    fake.proc = _RunningFakeProc()

    try:
        out = server.serial_resource(name="serial-resource-empty")
    finally:
        vm._vms.pop("serial-resource-empty", None)

    assert out == "(no serial output yet)"


def test_serial_resource_raises_resource_not_found_for_unknown_vm():
    from mcp.server.mcpserver.exceptions import ResourceNotFoundError

    from qemu_mcp import server

    with pytest.raises(ResourceNotFoundError, match="no VM named 'no-such-vm'"):
        server.serial_resource(name="no-such-vm")


def test_screenshot_resource_returns_png_bytes_for_a_running_vm(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-screenshot-resource-running"
    workdir.mkdir()
    fake = _register_fake_vm("screenshot-resource-running", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _ScreendumpQMP(_ONE_PIXEL_PPM)

    try:
        out = server.screenshot_resource(name="screenshot-resource-running")
        assert out[:8] == b"\x89PNG\r\n\x1a\n"
        assert list(workdir.glob("*.ppm")) == []
    finally:
        vm._vms.pop("screenshot-resource-running", None)


def test_screenshot_resource_raises_resource_error_for_exited_vm(tmp_path):
    from mcp.server.mcpserver.exceptions import ResourceError

    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-screenshot-resource-exited"
    workdir.mkdir()
    _register_fake_vm("screenshot-resource-exited", workdir)

    try:
        with pytest.raises(
            ResourceError, match=r"has exited.*unlike serial://screenshot-resource-exited"
        ):
            server.screenshot_resource(name="screenshot-resource-exited")
    finally:
        vm._vms.pop("screenshot-resource-exited", None)


def test_screenshot_resource_raises_resource_not_found_for_unknown_vm():
    from mcp.server.mcpserver.exceptions import ResourceNotFoundError

    from qemu_mcp import server

    with pytest.raises(ResourceNotFoundError, match="no VM named 'no-such-vm'"):
        server.screenshot_resource(name="no-such-vm")


def test_screenshot_resource_marks_the_vm_in_use_while_it_runs(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-screenshot-resource-inuse"
    workdir.mkdir()
    fake = _register_fake_vm("screenshot-resource-inuse", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUseQMP("screenshot-resource-inuse", _ONE_PIXEL_PPM)

    try:
        server.screenshot_resource(name="screenshot-resource-inuse")
        assert fake.qmp.observed_in_use == 1
        assert "screenshot-resource-inuse" not in vm._in_use, (
            "must be released again once the call returns"
        )
    finally:
        vm._vms.pop("screenshot-resource-inuse", None)


def test_screenshot_resource_tolerates_cleanup_failure_on_the_tempfile(tmp_path, monkeypatch):
    # Same untested `except OSError: pass` guard as qemu_screenshot's/
    # qemu_wait_screen's matching finally blocks.
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-screenshot-resource-cleanup"
    workdir.mkdir()
    fake = _register_fake_vm("screenshot-resource-cleanup", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _ScreendumpQMP(_ONE_PIXEL_PPM)

    def _raise(path):
        raise OSError("tempfile already gone")

    monkeypatch.setattr(server.os, "remove", _raise)

    try:
        out = server.screenshot_resource(name="screenshot-resource-cleanup")
        assert out[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        vm._vms.pop("screenshot-resource-cleanup", None)


def test_screenshot_resource_raises_resource_error_if_screendump_never_writes(
    tmp_path, monkeypatch
):
    from mcp.server.mcpserver.exceptions import ResourceError

    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-screenshot-resource-stuck"
    workdir.mkdir()
    fake = _register_fake_vm("screenshot-resource-stuck", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _StuckScreendumpQMP()
    monkeypatch.setattr(server.time, "sleep", lambda s: None)

    try:
        with pytest.raises(ResourceError, match="produced no data"):
            server.screenshot_resource(name="screenshot-resource-stuck")
        assert list(workdir.glob("*.ppm")) == [], "the empty tempfile must still be cleaned up"
    finally:
        vm._vms.pop("screenshot-resource-stuck", None)


def _make_fake_qemu_script(directory, body):
    """A fake qemu-system-x86_64 that runs `body` instead of real QEMU."""
    name = "qemu-system-x86_64"
    path = os.path.join(directory, name)
    with open(path, "w") as f:
        f.write(f"#!/bin/sh\n{body}\n")
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path


def _make_fake_qemu_img_script(directory, body):
    """A fake qemu-img that runs `body` instead of real qemu-img."""
    path = os.path.join(directory, "qemu-img")
    with open(path, "w") as f:
        f.write(f"#!/bin/sh\n{body}\n")
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path


class _RaisingQMPClient:
    """Stands in for QMPClient: always fails to connect, after a short delay
    so the "QEMU exited immediately" branch's proc.poll() check is reliable."""

    def __init__(self, port, connect_timeout=20.0, read_timeout=15.0):
        time.sleep(0.3)
        raise vm.QMPError("simulated: QMP never came up")


def _track_mkdtemp(monkeypatch):
    """Record every workdir vm.boot() creates via tempfile.mkdtemp, so a test
    can assert it was cleaned up without vm.boot() returning it on failure."""
    created = []
    orig = vm.tempfile.mkdtemp

    def _tracking(*args, **kwargs):
        d = orig(*args, **kwargs)
        created.append(d)
        return d

    monkeypatch.setattr(vm.tempfile, "mkdtemp", _tracking)
    return created


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_cleans_up_workdir_when_qemu_exits_immediately(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 1")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(vm, "QMPClient", _RaisingQMPClient)
    created = _track_mkdtemp(monkeypatch)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        vm.boot(
            name="boot-fail-immediate", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert False, "expected RuntimeError"
    except RuntimeError as e:
        assert "QEMU exited immediately" in str(e)

    assert "boot-fail-immediate" not in vm._vms
    assert created and not os.path.exists(created[-1])


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_cleans_up_workdir_when_qmp_never_connects(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "sleep 5")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setattr(vm, "QMPClient", _RaisingQMPClient)
    created = _track_mkdtemp(monkeypatch)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        vm.boot(
            name="boot-fail-hang", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert False, "expected QMPError"
    except vm.QMPError:
        pass

    assert "boot-fail-hang" not in vm._vms
    assert created and not os.path.exists(created[-1])


class _PortConflictQMPClient:
    """Stands in for QMPClient: raises QMPError (after a short delay so the
    "QEMU exited immediately" branch's proc.poll() check is reliable) for the
    first `fail_times` construction calls, then succeeds - simulating a fake
    QEMU that loses the race for one of its ports the first few times."""

    attempts = 0
    fail_times = 0

    def __init__(self, port, connect_timeout=20.0, read_timeout=15.0):
        time.sleep(0.3)
        type(self).attempts += 1
        if type(self).attempts <= type(self).fail_times:
            raise vm.QMPError("simulated: connect refused")

    def command(self, name, **kwargs):
        return {}

    def close(self):
        pass


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_retries_on_address_already_in_use_then_succeeds(tmp_path, monkeypatch):
    _make_fake_qemu_script(
        tmp_path,
        'echo "qemu-system-x86_64: -qmp tcp:127.0.0.1:0: '
        'Failed to bind socket: Address already in use" >&2\nexit 1',
    )
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _PortConflictQMPClient.attempts = 0
    _PortConflictQMPClient.fail_times = vm._MAX_PORT_CONFLICT_RETRIES - 1
    monkeypatch.setattr(vm, "QMPClient", _PortConflictQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-port-conflict-retry", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert booted.name == "boot-port-conflict-retry"
        assert _PortConflictQMPClient.attempts == vm._MAX_PORT_CONFLICT_RETRIES
    finally:
        vm._vms.pop("boot-port-conflict-retry", None)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_gives_up_after_max_port_conflict_retries(tmp_path, monkeypatch):
    _make_fake_qemu_script(
        tmp_path,
        'echo "qemu-system-x86_64: -qmp tcp:127.0.0.1:0: '
        'Failed to bind socket: Address already in use" >&2\nexit 1',
    )
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _PortConflictQMPClient.attempts = 0
    _PortConflictQMPClient.fail_times = vm._MAX_PORT_CONFLICT_RETRIES + 5
    monkeypatch.setattr(vm, "QMPClient", _PortConflictQMPClient)
    created = _track_mkdtemp(monkeypatch)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        vm.boot(
            name="boot-port-conflict-exhausted", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert False, "expected RuntimeError"
    except RuntimeError as e:
        assert "Address already in use" in str(e)

    assert _PortConflictQMPClient.attempts == vm._MAX_PORT_CONFLICT_RETRIES
    assert "boot-port-conflict-exhausted" not in vm._vms
    assert created and all(not os.path.exists(d) for d in created)


class _RecordingQMPClient:
    """Stands in for QMPClient: records the timeout kwargs it was constructed
    with instead of actually connecting, so a test can assert vm.boot()
    threads qmp_connect_timeout_s/qmp_read_timeout_s through correctly."""

    calls = []

    def __init__(self, port, connect_timeout=20.0, read_timeout=15.0):
        _RecordingQMPClient.calls.append((connect_timeout, read_timeout))

    def command(self, name, **kwargs):
        return {}

    def close(self):
        pass


class _FakeTimer:
    """Stands in for threading.Timer: records construction/start/cancel
    instead of actually scheduling a background thread, so a test can
    assert vm.boot() schedules (or doesn't schedule) a max_runtime_s auto-stop
    timer without waiting out a real delay."""

    instances: list["_FakeTimer"] = []

    def __init__(self, interval, function, args=()):
        self.interval = interval
        self.function = function
        self.args = args
        self.daemon = False
        self.started = False
        self.cancelled = False
        _FakeTimer.instances.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_schedules_an_auto_stop_timer_when_max_runtime_s_given(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    _FakeTimer.instances = []
    monkeypatch.setattr(vm.threading, "Timer", _FakeTimer)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-max-runtime", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, max_runtime_s=30,
        )
        assert len(_FakeTimer.instances) == 1
        timer = _FakeTimer.instances[0]
        assert timer.interval == 30
        assert timer.function is vm._auto_stop_on_timeout
        assert timer.args == ("boot-with-max-runtime", booted)
        assert timer.started, "timer was constructed but never started"
        assert timer.daemon is True, "a non-daemon timer would block process exit"
        assert booted.max_runtime_timer is timer
    finally:
        booted = vm._vms.pop("boot-with-max-runtime", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_does_not_schedule_an_auto_stop_timer_when_max_runtime_s_not_given(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    _FakeTimer.instances = []
    monkeypatch.setattr(vm.threading, "Timer", _FakeTimer)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-without-max-runtime", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert _FakeTimer.instances == []
        assert booted.max_runtime_timer is None
    finally:
        booted = vm._vms.pop("boot-without-max-runtime", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


class _FakeCancelTimer:
    """Minimal stand-in for an already-scheduled threading.Timer - only
    tracks whether cancel() was called."""

    def __init__(self):
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


def test_stop_cancels_the_auto_stop_timer(tmp_path):
    workdir = tmp_path / "qemu-mcp-cancel-timer-test"
    workdir.mkdir()
    fake = _register_fake_vm("cancel-timer-test", workdir)
    fake.max_runtime_timer = _FakeCancelTimer()

    try:
        vm.stop("cancel-timer-test", force=True)
    finally:
        vm._vms.pop("cancel-timer-test", None)

    assert fake.max_runtime_timer.cancelled, (
        "stop() must cancel a pending max_runtime_s timer, or it fires a "
        "pointless second stop() after the VM is already gone"
    )


def test_reap_dead_cancels_the_auto_stop_timer(tmp_path):
    workdir = tmp_path / "qemu-mcp-reap-cancel-timer-test"
    workdir.mkdir()
    fake = _register_fake_vm("reap-cancel-timer-test", workdir)
    fake.max_runtime_timer = _FakeCancelTimer()
    # _FakeProc (the default from _register_fake_vm) already reports exited,
    # so reap_dead() should pick this VM up.

    try:
        reaped = vm.reap_dead()
    finally:
        vm._vms.pop("reap-cancel-timer-test", None)

    assert "reap-cancel-timer-test" in reaped
    assert fake.max_runtime_timer.cancelled, (
        "reap_dead() must cancel a pending max_runtime_s timer for a VM "
        "that already exited on its own, or it fires a pointless stop() "
        "later - possibly against an unrelated VM that reuses the name"
    )


def test_auto_stop_on_timeout_force_stops_the_still_registered_vm(tmp_path):
    workdir = tmp_path / "qemu-mcp-auto-stop-test"
    workdir.mkdir()
    fake = _register_fake_vm("auto-stop-test", workdir)
    fake.proc = _QuitExitsProc()

    try:
        vm._auto_stop_on_timeout("auto-stop-test", fake)
        assert "auto-stop-test" not in vm._vms
    finally:
        vm._vms.pop("auto-stop-test", None)


def test_auto_stop_on_timeout_is_a_noop_for_a_replaced_vm(tmp_path):
    # If the VM this timer belongs to was already stopped (and reaped) and
    # a *different* VM later booted under the same name, the timer firing
    # must not kill that unrelated, newer VM.
    workdir = tmp_path / "qemu-mcp-auto-stop-replaced-test"
    workdir.mkdir()
    stale = _register_fake_vm("auto-stop-replaced-test", workdir)
    stale.proc = _QuitExitsProc()
    current = _register_fake_vm("auto-stop-replaced-test", workdir)
    current.proc = _RunningFakeProc()

    try:
        vm._auto_stop_on_timeout("auto-stop-replaced-test", stale)
        assert vm._vms["auto-stop-replaced-test"] is current
        assert current.proc.poll() is None, "the current, unrelated VM must not be stopped"
    finally:
        vm._vms.pop("auto-stop-replaced-test", None)


def test_auto_stop_on_timeout_is_a_noop_when_the_vm_is_already_gone(tmp_path):
    workdir = tmp_path / "qemu-mcp-auto-stop-gone-test"
    workdir.mkdir()
    fake = _register_fake_vm("auto-stop-gone-test", workdir)
    vm._vms.pop("auto-stop-gone-test", None)

    # Must not raise - stop()'s KeyError (no VM registered under this name
    # any more) is exactly the benign race this callback exists to absorb.
    vm._auto_stop_on_timeout("auto-stop-gone-test", fake)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_passes_smp_onto_the_qemu_command_line(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-smp", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, smp=4,
        )
        assert "-smp" in booted.cmdline
        assert booted.cmdline[booted.cmdline.index("-smp") + 1] == "4"
    finally:
        booted = vm._vms.pop("boot-with-smp", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_omits_smp_flag_when_not_given(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-without-smp", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert "-smp" not in booted.cmdline
    finally:
        booted = vm._vms.pop("boot-without-smp", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_combines_smp_and_topology_params_into_one_flag(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-smp-topology", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
            smp=8, smp_cores=4, smp_threads=2, smp_sockets=1, smp_maxcpus=16,
        )
        # Exactly one -smp flag, not a repeated/separate one per param.
        assert booted.cmdline.count("-smp") == 1
        value = booted.cmdline[booted.cmdline.index("-smp") + 1]
        assert value == "8,cores=4,threads=2,sockets=1,maxcpus=16"
    finally:
        booted = vm._vms.pop("boot-with-smp-topology", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_passes_smp_topology_without_a_flat_smp_count(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-topology-only", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, smp_cores=2, smp_threads=2,
        )
        value = booted.cmdline[booted.cmdline.index("-smp") + 1]
        assert value == "cores=2,threads=2"
    finally:
        booted = vm._vms.pop("boot-with-topology-only", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_passes_accel_onto_the_qemu_command_line(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-accel", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, accel="kvm:tcg",
        )
        assert "-accel" in booted.cmdline
        assert booted.cmdline[booted.cmdline.index("-accel") + 1] == "kvm:tcg"
    finally:
        booted = vm._vms.pop("boot-with-accel", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_omits_accel_flag_when_not_given(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-without-accel", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert "-accel" not in booted.cmdline
    finally:
        booted = vm._vms.pop("boot-without-accel", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_passes_cpu_onto_the_qemu_command_line(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-cpu", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, cpu="qemu64,+avx",
        )
        assert "-cpu" in booted.cmdline
        assert booted.cmdline[booted.cmdline.index("-cpu") + 1] == "qemu64,+avx"
    finally:
        booted = vm._vms.pop("boot-with-cpu", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_omits_cpu_flag_when_not_given(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-without-cpu", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert "-cpu" not in booted.cmdline
    finally:
        booted = vm._vms.pop("boot-without-cpu", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_passes_hostfwd_onto_the_qemu_command_line(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-hostfwd", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, hostfwd="tcp::2222-:22",
        )
        assert "-netdev" in booted.cmdline
        assert booted.cmdline[booted.cmdline.index("-netdev") + 1] == (
            "user,id=net0,hostfwd=tcp::2222-:22"
        )
        assert "-device" in booted.cmdline
        assert booted.cmdline[booted.cmdline.index("-device") + 1] == "e1000,netdev=net0"
    finally:
        booted = vm._vms.pop("boot-with-hostfwd", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_passes_multiple_hostfwd_rules_onto_one_netdev(tmp_path, monkeypatch):
    # QEMU's -netdev user accepts hostfwd= repeated on one netdev - confirms
    # qemu-mcp builds exactly one -netdev/-device pair carrying both rules,
    # not two separate NICs.
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-multi-hostfwd", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, hostfwd="tcp::2222-:22,tcp::8080-:80",
        )
        assert booted.cmdline.count("-netdev") == 1
        assert booted.cmdline[booted.cmdline.index("-netdev") + 1] == (
            "user,id=net0,hostfwd=tcp::2222-:22,hostfwd=tcp::8080-:80"
        )
        assert booted.cmdline.count("-device") == 1
        assert booted.cmdline[booted.cmdline.index("-device") + 1] == "e1000,netdev=net0"
    finally:
        booted = vm._vms.pop("boot-with-multi-hostfwd", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_resolves_an_auto_hostfwd_host_port(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-auto-hostfwd", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, hostfwd="tcp::auto-:22",
        )
        assert "-netdev" in booted.cmdline
        netdev_value = booted.cmdline[booted.cmdline.index("-netdev") + 1]
        assert "hostfwd=tcp::auto-:22" not in netdev_value
        match = re.search(r"hostfwd=tcp::(\d+)-:22", netdev_value)
        assert match is not None, netdev_value
        # the resolved port also reaches the VM's reported hostfwd, used by
        # qemu_boot's own confirmation message and qemu_list - not the
        # literal "auto" the caller passed in.
        assert booted.hostfwd == f"tcp::{match.group(1)}-:22"
    finally:
        booted = vm._vms.pop("boot-with-auto-hostfwd", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_resolves_each_auto_hostfwd_rule_to_a_different_port(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-two-auto-hostfwd", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, hostfwd="tcp::auto-:22,tcp::auto-:80",
        )
        netdev_value = booted.cmdline[booted.cmdline.index("-netdev") + 1]
        ports = re.findall(r"hostfwd=tcp::(\d+)-:(?:22|80)", netdev_value)
        assert len(ports) == 2
        assert ports[0] != ports[1]
    finally:
        booted = vm._vms.pop("boot-with-two-auto-hostfwd", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


def test_boot_checks_port_free_for_every_hostfwd_rule_not_just_the_first(monkeypatch, tmp_path):
    monkeypatch.setattr(vm, "find_qemu", lambda arch: "/nonexistent/qemu-system-x86_64")
    created = _track_mkdtemp(monkeypatch)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        port = occupied.getsockname()[1]
        try:
            vm.boot(
                name="valid-name", arch="x86_64", memory_mb=64,
                iso=str(iso), kernel=None, append=None, initrd=None,
                disk=None, extra_args=None,
                hostfwd=f"tcp::9-:9,tcp:127.0.0.1:{port}-:22",
            )
            assert False, "expected ValueError"
        except ValueError as e:
            assert str(port) in str(e)
    assert created == []


def test_boot_does_not_preflight_probe_an_auto_hostfwd_rule(monkeypatch, tmp_path):
    # An "auto" rule has no literal port to probe pre-flight - only a
    # literal-port rule in the same hostfwd string should reach
    # _check_hostfwd_port_free, confirmed here by making that check always
    # raise and seeing it fire only for the literal rule, not "auto".
    monkeypatch.setattr(vm, "find_qemu", lambda arch: "/nonexistent/qemu-system-x86_64")
    created = _track_mkdtemp(monkeypatch)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    probed_ports = []

    def _fake_check(match):
        probed_ports.append(match.group("hostport"))
        raise ValueError(f"rejected {match.group('hostport')}")

    monkeypatch.setattr(vm, "_check_hostfwd_port_free", _fake_check)
    try:
        vm.boot(
            name="valid-name", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, hostfwd="tcp::auto-:22,tcp::2222-:80",
        )
        assert False, "expected ValueError"
    except ValueError as e:
        assert "2222" in str(e)
    assert probed_ports == ["2222"]
    assert created == []


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_omits_hostfwd_flags_when_not_given(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-without-hostfwd", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert "-netdev" not in booted.cmdline
        assert "-device" not in booted.cmdline
    finally:
        booted = vm._vms.pop("boot-without-hostfwd", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_passes_vnc_display_onto_the_qemu_command_line(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-vnc", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, vnc_display=7,
        )
        assert "-vnc" in booted.cmdline
        assert booted.cmdline[booted.cmdline.index("-vnc") + 1] == ":7"
        # -vnc runs alongside -display none, not instead of it.
        assert "-display" in booted.cmdline
        assert booted.cmdline[booted.cmdline.index("-display") + 1] == "none"
        assert booted.vnc_display == 7
    finally:
        booted = vm._vms.pop("boot-with-vnc", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


def test_boot_omits_vnc_flag_when_not_given(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-without-vnc", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert "-vnc" not in booted.cmdline
        assert booted.vnc_display is None
    finally:
        booted = vm._vms.pop("boot-without-vnc", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


def test_boot_checks_vnc_display_port_free(monkeypatch, tmp_path):
    monkeypatch.setattr(vm, "find_qemu", lambda arch: "/nonexistent/qemu-system-x86_64")
    created = _track_mkdtemp(monkeypatch)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    with socket.socket() as occupied:
        occupied.bind(("0.0.0.0", 0))
        port = occupied.getsockname()[1]
        assert port > vm._VNC_BASE_PORT
        try:
            vm.boot(
                name="valid-name", arch="x86_64", memory_mb=64,
                iso=str(iso), kernel=None, append=None, initrd=None,
                disk=None, extra_args=None,
                vnc_display=port - vm._VNC_BASE_PORT,
            )
            assert False, "expected ValueError"
        except ValueError as e:
            assert str(port) in str(e)
    assert created == []


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_passes_no_reboot_and_no_shutdown_onto_the_qemu_command_line(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-no-reboot-no-shutdown", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, no_reboot=True, no_shutdown=True,
        )
        assert "-no-reboot" in booted.cmdline
        assert "-no-shutdown" in booted.cmdline
    finally:
        booted = vm._vms.pop("boot-with-no-reboot-no-shutdown", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_omits_no_reboot_and_no_shutdown_flags_when_not_given(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-without-no-reboot-no-shutdown", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert "-no-reboot" not in booted.cmdline
        assert "-no-shutdown" not in booted.cmdline
    finally:
        booted = vm._vms.pop("boot-without-no-reboot-no-shutdown", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_passes_machine_onto_the_qemu_command_line(tmp_path, monkeypatch):
    # Regression coverage: every other qemu_boot param with its own flag
    # (smp/accel/cpu/hostfwd/vnc/no_reboot/no_shutdown above) has a test
    # asserting it actually reaches the built argv, but machine - the param
    # aarch64/riscv64 boots depend on (see README's "Non-x86 archs" section)
    # - never did; every existing machine= test either registers a VM
    # directly (bypassing boot()'s argv-building) or mocks find_qemu/QMPClient
    # to fail before argv is built.
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-machine", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None, machine="virt",
        )
        assert "-M" in booted.cmdline
        assert booted.cmdline[booted.cmdline.index("-M") + 1] == "virt"
    finally:
        booted = vm._vms.pop("boot-with-machine", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_omits_machine_flag_when_not_given(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-without-machine", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert "-M" not in booted.cmdline
    finally:
        booted = vm._vms.pop("boot-without-machine", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_passes_kernel_append_initrd_onto_the_qemu_command_line(tmp_path, monkeypatch):
    # Same gap as the machine test above, for the kernel/append/initrd
    # trio: existing tests only check the pre-flight validation around this
    # combo (rejects append/initrd without kernel, accepts it with kernel),
    # never that -kernel/-append/-initrd with the right values actually land
    # on the argv passed to QEMU.
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    kernel = tmp_path / "fake-kernel"
    kernel.write_bytes(b"")
    initrd = tmp_path / "fake-initrd"
    initrd.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-with-kernel", arch="x86_64", memory_mb=64,
            iso=None, kernel=str(kernel), append="console=ttyS0", initrd=str(initrd),
            disk=None, extra_args=None,
        )
        assert "-kernel" in booted.cmdline
        assert booted.cmdline[booted.cmdline.index("-kernel") + 1] == str(kernel)
        assert "-append" in booted.cmdline
        assert booted.cmdline[booted.cmdline.index("-append") + 1] == "console=ttyS0"
        assert "-initrd" in booted.cmdline
        assert booted.cmdline[booted.cmdline.index("-initrd") + 1] == str(initrd)
    finally:
        booted = vm._vms.pop("boot-with-kernel", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_omits_kernel_append_initrd_flags_when_not_given(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-without-kernel", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert "-kernel" not in booted.cmdline
        assert "-append" not in booted.cmdline
        assert "-initrd" not in booted.cmdline
    finally:
        booted = vm._vms.pop("boot-without-kernel", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_passes_qmp_timeouts_through_to_qmpclient(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        vm.boot(
            name="boot-custom-timeouts", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
            qmp_connect_timeout_s=5.0, qmp_read_timeout_s=2.0,
        )
        assert _RecordingQMPClient.calls == [(5.0, 2.0)]
    finally:
        booted = vm._vms.pop("boot-custom-timeouts", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


class _SlowConnectQMPClient:
    """Stands in for QMPClient: takes a while to "connect" and records the
    monotonic time at which it finished, so a test can compare that against
    VM.started_at without needing a real QMP server socket."""

    connected_at = None

    def __init__(self, port, connect_timeout=20.0, read_timeout=15.0):
        time.sleep(0.2)
        _SlowConnectQMPClient.connected_at = time.monotonic()

    def command(self, name, **kwargs):
        return {}

    def close(self):
        pass


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_captures_started_at_after_qmp_connects_not_at_popen_time(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _SlowConnectQMPClient.connected_at = None
    monkeypatch.setattr(vm, "QMPClient", _SlowConnectQMPClient)

    real_popen = vm.subprocess.Popen
    popen_started_at = []

    def _timing_popen(*args, **kwargs):
        popen_started_at.append(time.monotonic())
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(vm.subprocess, "Popen", _timing_popen)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        booted = vm.boot(
            name="boot-started-at-timing", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert len(popen_started_at) == 1
        assert _SlowConnectQMPClient.connected_at is not None
        # started_at should track when QMP actually connected (this test's
        # fake QMPClient.__init__ sleeps 0.2s to simulate that), not the
        # moment Popen() was called - which would understate how long QEMU
        # took to become reachable over QMP.
        assert booted.started_at == pytest.approx(_SlowConnectQMPClient.connected_at, abs=0.1)
        assert booted.started_at - popen_started_at[0] >= 0.15
    finally:
        booted = vm._vms.pop("boot-started-at-timing", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_closes_its_own_handle_on_the_qemu_log_write_file(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    _RecordingQMPClient.calls = []
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    real_open = open
    opened = []

    def _tracking_open(path, *args, **kwargs):
        f = real_open(path, *args, **kwargs)
        if str(path).endswith("qemu.log"):
            opened.append(f)
        return f

    monkeypatch.setattr("builtins.open", _tracking_open)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    try:
        vm.boot(
            name="boot-log-handle", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        write_handles = [f for f in opened if "w" in f.mode]
        assert write_handles and all(f.closed for f in write_handles)
    finally:
        booted = vm._vms.pop("boot-log-handle", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_reaps_a_stale_exited_vm_registered_under_the_same_name(tmp_path, monkeypatch):
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setattr(vm, "QMPClient", _RecordingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    stale_workdir = tmp_path / "stale-workdir"
    stale_workdir.mkdir()
    _register_fake_vm("reboot-me", stale_workdir)

    try:
        vm.boot(
            name="reboot-me", arch="x86_64", memory_mb=64,
            iso=str(iso), kernel=None, append=None, initrd=None,
            disk=None, extra_args=None,
        )
        assert not stale_workdir.exists(), "the exited entry's workdir should be reaped"
        assert vm._vms["reboot-me"].workdir != str(stale_workdir)
    finally:
        booted = vm._vms.pop("reboot-me", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


def test_boot_rejects_rebooting_an_already_running_vm_of_the_same_name(tmp_path, monkeypatch):
    # Counterpart to the "stale exited VM" reap test just above: when the
    # VM already registered under `name` is still running (not exited),
    # boot() must refuse with a clear error instead of reaping/replacing
    # it. This is the everyday *sequential* double-boot case - no
    # concurrent caller, no race - unlike
    # test_boot_rejects_a_concurrent_boot_of_the_same_name further below,
    # which only exercises the "already being booted" branch right next to
    # this one. The "already running - stop it first" branch itself had no
    # test anywhere in this suite despite being the first check boot()
    # makes.
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    running_workdir = tmp_path / "already-running-workdir"
    running_workdir.mkdir()
    running = _register_fake_vm("already-running", running_workdir)
    running.proc = _RunningFakeProc()

    try:
        with pytest.raises(RuntimeError, match="already running - stop it first"):
            vm.boot(
                name="already-running", arch="x86_64", memory_mb=64,
                iso=str(iso), kernel=None, append=None, initrd=None,
                disk=None, extra_args=None,
            )
        # Rejected before anything about the running VM's registration or
        # workdir was touched, and before _booting was ever marked for it.
        assert vm._vms["already-running"] is running
        assert vm._vms["already-running"].workdir == str(running_workdir)
        assert running_workdir.exists()
        assert "already-running" not in vm._booting
    finally:
        vm._vms.pop("already-running", None)
        shutil.rmtree(running_workdir, ignore_errors=True)


def test_qemu_wait_screen_rejects_non_positive_poll_interval():
    # Regression test: a non-positive poll_interval_s used to reach
    # time.sleep(poll_interval_s) unvalidated - 0 would busy-loop screendump
    # calls against the VM forever, and a negative value raised a raw
    # ValueError from time.sleep after already sending one screendump. No
    # VM needs to be registered: the check now fires before vmmod.get_vm.
    from qemu_mcp import server

    for bad in (0, -1, -0.5):
        try:
            server.qemu_wait_screen(name="no-such-vm", poll_interval_s=bad)
            assert False, f"expected ValueError for poll_interval_s={bad!r}"
        except ValueError as e:
            assert "poll_interval_s" in str(e)


def test_qemu_wait_screen_rejects_non_positive_stable_polls_before_vm_lookup():
    # stable_polls was already validated by screenmod.StabilityTracker, but
    # only after vmmod.get_vm(name) had already required a running VM to
    # exist - moved earlier as part of the poll_interval_s fix above, so a
    # bad stable_polls now fails the same way regardless of VM state.
    from qemu_mcp import server

    try:
        server.qemu_wait_screen(name="no-such-vm", stable_polls=0)
        assert False, "expected ValueError"
    except ValueError as e:
        assert "stable_polls" in str(e)


def test_qemu_wait_screen_polls_at_least_once_even_with_non_positive_timeout(tmp_path):
    # Same shape as qemu_wait_serial's analogous fix: `while time.monotonic()
    # < deadline` was already false for timeout_s<=0 before the loop ran
    # once, so the display was never actually screendumped even once - the
    # call reported "TIMEOUT after ... (0 polls)" instead of ever checking.
    # Fixed by polling unconditionally before testing the deadline.
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-wait-screen-zero-timeout"
    workdir.mkdir()
    fake = _register_fake_vm("wait-screen-zero-timeout", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _ScreendumpQMP(_ONE_PIXEL_PPM)

    try:
        for bad in (0, -1):
            result = server.qemu_wait_screen(
                name="wait-screen-zero-timeout", timeout_s=bad, stable_polls=1
            )
            assert result.startswith("SETTLED"), (
                f"timeout_s={bad!r} must still poll once before timing out"
            )
    finally:
        vm._vms.pop("wait-screen-zero-timeout", None)


def test_qemu_wait_serial_rejects_non_positive_poll_interval():
    # Same pattern as qemu_wait_screen's poll_interval_s check above: a
    # non-positive value used to reach the hardcoded time.sleep(0.25) call
    # (now time.sleep(poll_interval_s)) unvalidated. No VM needs to be
    # registered: the check fires before vmmod.get_vm.
    from qemu_mcp import server

    for bad in (0, -1, -0.5):
        try:
            server.qemu_wait_serial(name="no-such-vm", text="x", poll_interval_s=bad)
            assert False, f"expected ValueError for poll_interval_s={bad!r}"
        except ValueError as e:
            assert "poll_interval_s" in str(e)


def test_qemu_wait_serial_rejects_empty_text():
    # bytes.find(b"") always returns 0, so an empty needle used to make
    # qemu_wait_serial report FOUND on its very first poll regardless of
    # what (if anything) the VM had actually printed. No VM needs to be
    # registered: the check fires before vmmod.get_vm, same as poll_interval_s.
    from qemu_mcp import server

    try:
        server.qemu_wait_serial(name="no-such-vm", text="")
        assert False, "expected ValueError for empty text"
    except ValueError as e:
        assert "text" in str(e)


def test_qemu_wait_serial_checks_at_least_once_even_with_non_positive_timeout(tmp_path):
    # Regression test: `while time.monotonic() < deadline` is already false
    # for timeout_s<=0 before the loop ever runs once, so a marker that had
    # already appeared on serial before the call was never actually checked
    # for - the call jumped straight to TIMEOUT even though the text was
    # right there in the log it returns as its own tail. Fixed by checking
    # unconditionally before testing the deadline, so at least one check
    # always happens regardless of how small/negative timeout_s is.
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-wait-serial-zero-timeout"
    workdir.mkdir()
    (workdir / "serial.log").write_text("boot ok\nlogin:")
    fake = _register_fake_vm("wait-serial-zero-timeout", workdir)
    fake.proc = _RunningFakeProc()

    try:
        for bad in (0, -1):
            # from_start: the same marker is looked for twice, and a plain
            # second wait would (correctly) only search output after the
            # first match.
            result = server.qemu_wait_serial(
                name="wait-serial-zero-timeout", text="login:", timeout_s=bad,
                from_start=True,
            )
            assert result.startswith("FOUND"), (
                f"timeout_s={bad!r} must still check once before timing out"
            )
    finally:
        vm._vms.pop("wait-serial-zero-timeout", None)


def test_serial_bytes_from_only_returns_bytes_appended_since_offset(tmp_path):
    # Regression test: serial_text() re-reads the whole file from disk on
    # every call, which qemu_wait_serial's poll loop used to call once per
    # poll_interval_s - O(n) re-read cost per poll against an ever-growing
    # log. serial_bytes_from(offset) should only read what's new since the
    # last call, found via the returned offset.
    workdir = tmp_path / "qemu-mcp-serial-bytes-from"
    workdir.mkdir()
    serial_log = workdir / "serial.log"
    # QEMU writes the serial log as raw bytes; write_text would add \r on Windows.
    serial_log.write_bytes(b"boot ok\n")
    fake = _register_fake_vm("serial-bytes-from-test", workdir)

    try:
        first, offset = fake.serial_bytes_from(0)
        assert first == b"boot ok\n"
        assert offset == len(b"boot ok\n")

        # Nothing new written yet: a repeat call at the same offset returns
        # no new bytes, not the whole file again.
        empty, offset2 = fake.serial_bytes_from(offset)
        assert empty == b""
        assert offset2 == offset

        with open(serial_log, "a") as f:
            f.write("login:")
        second, offset3 = fake.serial_bytes_from(offset)
        assert second == b"login:"
        assert offset3 == offset + len(b"login:")
    finally:
        vm._vms.pop("serial-bytes-from-test", None)


def test_qemu_wait_serial_finds_text_appended_after_polling_started(tmp_path):
    # The incremental serial_bytes_from read must still assemble the full
    # text seen so far across polls, so a match isn't missed just because
    # it arrived on disk after the loop's first read.
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-wait-serial-incremental"
    workdir.mkdir()
    serial_log = workdir / "serial.log"
    serial_log.write_text("boot ok\n")
    fake = _register_fake_vm("wait-serial-incremental", workdir)
    fake.proc = _RunningFakeProc()

    def append_soon():
        time.sleep(0.2)
        with open(serial_log, "a") as f:
            f.write("login:")

    try:
        threading.Thread(target=append_soon, daemon=True).start()
        result = server.qemu_wait_serial(
            name="wait-serial-incremental",
            text="login:",
            timeout_s=5,
            poll_interval_s=0.05,
        )
        assert result.startswith("FOUND"), result
        assert "login:" in result
    finally:
        vm._vms.pop("wait-serial-incremental", None)


def test_qemu_wait_serial_reports_exited_when_vm_exits_before_the_text_appears(tmp_path):
    # Regression test: qemu_wait_screen's analogous "VM EXITED" branch has
    # had its own test since 2026-12-24
    # (test_qemu_wait_screen_reports_exited_not_settled_if_vm_exits_mid_screendump),
    # but qemu_wait_serial's `if not vm.running: return "VM EXITED\n" + ...`
    # branch (vm.py line ~688) had never been exercised - every existing
    # wait_serial test's fake proc either stays running for the whole call
    # (_RunningFakeProc) or has already exited before the call even starts
    # (_FakeProc's default), so the guest-dies-mid-wait case had no coverage.
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-wait-serial-exit-test"
    workdir.mkdir()
    (workdir / "serial.log").write_text("boot ok\n")
    fake = _register_fake_vm("wait-serial-exit-test", workdir)
    # 1, not 0: get_vm() itself checks vm.running (and raises if not) before
    # the wait loop even starts, so the VM must still be running at call
    # entry and only exit once the loop's own check runs.
    fake.proc = _GracefullyExitsProc(polls_before_exit=1)

    try:
        result = server.qemu_wait_serial(
            name="wait-serial-exit-test", text="login:", timeout_s=5, poll_interval_s=0.01,
        )
        assert result.startswith("VM EXITED"), (
            "the needle never appears and the VM exits on the loop's first check - "
            "must report VM EXITED, not TIMEOUT"
        )
        assert "boot ok" in result
    finally:
        vm._vms.pop("wait-serial-exit-test", None)


def test_qemu_wait_serial_serializes_concurrent_calls_for_the_same_vm(tmp_path):
    # Regression test: vm.serial_mark (the per-VM "only see output after the
    # last match" cursor) was read then written with no lock - two
    # concurrent qemu_wait_serial calls for the same VM could both read the
    # same stale serial_mark and race to write it back, corrupting whichever
    # wait comes next. Same deterministic concurrent-entry-detection
    # approach as test_serial.py's test_send_serializes_concurrent_calls:
    # the actual scheduling-dependent race is unreliable to force directly,
    # but two threads *entering* the per-poll read at the same time is
    # exactly what vm.serial_mark_lock must prevent, and that's detectable.
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-wait-serial-concurrent"
    workdir.mkdir()
    (workdir / "serial.log").write_text("AAA then BBB\n")
    fake = _register_fake_vm("wait-serial-concurrent", workdir)
    fake.proc = _RunningFakeProc()

    guard = threading.Lock()
    state = {"active": 0, "violation": False}
    original = vm.VM.serial_bytes_from

    def tracking_serial_bytes_from(self, offset):
        with guard:
            state["active"] += 1
            if state["active"] > 1:
                state["violation"] = True
        time.sleep(0.05)
        try:
            return original(self, offset)
        finally:
            with guard:
                state["active"] -= 1

    results: list[str] = []

    def worker(text):
        results.append(server.qemu_wait_serial(
            name="wait-serial-concurrent", text=text, timeout_s=0, poll_interval_s=0.01,
        ))

    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(vm.VM, "serial_bytes_from", tracking_serial_bytes_from)
            threads = [
                threading.Thread(target=worker, args=("AAA",)),
                threading.Thread(target=worker, args=("BBB",)),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)
        assert not state["violation"], (
            "two qemu_wait_serial calls for the same VM entered the "
            "serial_mark-reading critical section at the same time"
        )
        assert len(results) == 2
        assert all(r.startswith("FOUND") for r in results), results
    finally:
        vm._vms.pop("wait-serial-concurrent", None)


def test_qemu_type_rejects_negative_delay_ms():
    # Regression test: a negative delay_ms used to reach time.sleep(delay_ms
    # / 1000) unvalidated, inside the per-character loop - so it raised a
    # raw ValueError from time.sleep only *after* one or more keystrokes had
    # already been sent to the guest, instead of failing cleanly up front.
    # No VM needs to be registered: the check now fires before vmmod.get_vm.
    from qemu_mcp import server

    for bad in (-1, -50):
        try:
            server.qemu_type(name="no-such-vm", text="hi", delay_ms=bad)
            assert False, f"expected ValueError for delay_ms={bad!r}"
        except ValueError as e:
            assert "delay_ms" in str(e)


class _AssertsInUseKeystrokeQMP(_FakeQMP):
    """command() 'succeeds' while recording whether vm._in_use shows the
    caller as registered at the moment it's called - same proof-of-wiring
    shape as _AssertsInUseQMP/_AssertsInUseRawQMP, for qemu_type/qemu_key/
    qemu_mouse, which didn't hold vm.in_use() at all until this fix."""

    def __init__(self, vm_name):
        self.vm_name = vm_name
        self.observed_in_use = []

    def command(self, name, **kwargs):
        self.observed_in_use.append(vm._in_use.get(self.vm_name, 0))
        return {}


def test_qemu_type_marks_the_vm_in_use_while_it_runs(tmp_path):
    # Regression test: qemu_type never held vm.in_use() while sending its
    # per-character send-key commands, unlike qemu_serial_send/qemu_qmp -
    # same gap, just never fixed here, found by rereading server.py fresh.
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-type-inuse-test"
    workdir.mkdir()
    fake = _register_fake_vm("type-inuse-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUseKeystrokeQMP("type-inuse-test")

    try:
        server.qemu_type(name="type-inuse-test", text="hi", delay_ms=0)
        assert fake.qmp.observed_in_use == [1, 1]
        assert "type-inuse-test" not in vm._in_use, (
            "must be released again once the call returns"
        )
    finally:
        vm._vms.pop("type-inuse-test", None)


def test_qemu_key_marks_the_vm_in_use_while_it_runs(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-key-inuse-test"
    workdir.mkdir()
    fake = _register_fake_vm("key-inuse-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUseKeystrokeQMP("key-inuse-test")

    try:
        server.qemu_key(name="key-inuse-test", combo="enter")
        assert fake.qmp.observed_in_use == [1]
        assert "key-inuse-test" not in vm._in_use, (
            "must be released again once the call returns"
        )
    finally:
        vm._vms.pop("key-inuse-test", None)


def test_qemu_mouse_marks_the_vm_in_use_while_it_runs(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-mouse-inuse-test"
    workdir.mkdir()
    fake = _register_fake_vm("mouse-inuse-test", workdir)
    fake.proc = _RunningFakeProc()
    fake.qmp = _AssertsInUseKeystrokeQMP("mouse-inuse-test")

    try:
        server.qemu_mouse(name="mouse-inuse-test", x=0.5, y=0.5, button="left")
        assert fake.qmp.observed_in_use == [1]
        assert "mouse-inuse-test" not in vm._in_use, (
            "must be released again once the call returns"
        )
    finally:
        vm._vms.pop("mouse-inuse-test", None)


def test_qemu_serial_rejects_non_positive_tail_lines():
    # Regression test: vm.tail(text, lines) does text.splitlines()[-lines:],
    # and Python has no negative zero - tail_lines=0 hit list[-0:], i.e.
    # list[0:], returning the *entire* log instead of nothing, and a negative
    # tail_lines silently returned a differently-wrong slice instead of
    # raising. No VM needs to be registered: the check now fires before
    # vmmod.get_vm_any, same pattern as qemu_type's delay_ms check above.
    from qemu_mcp import server

    for bad in (0, -1, -50):
        try:
            server.qemu_serial(name="no-such-vm", tail_lines=bad)
            assert False, f"expected ValueError for tail_lines={bad!r}"
        except ValueError as e:
            assert "tail_lines" in str(e)


def test_qemu_inspect_reports_cmdline_and_log_tail(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-inspect-test"
    workdir.mkdir()
    (workdir / "qemu.log").write_text("warning: deprecated flag\nqemu log line 2\n")
    fake = _register_fake_vm("inspect-test", workdir)
    fake.cmdline = ["qemu-system-x86_64", "-m", "512", "-cdrom", "has space.iso"]

    try:
        out = server.qemu_inspect(name="inspect-test")
    finally:
        vm._vms.pop("inspect-test", None)

    assert "VM exited, code 0" in out
    assert "qemu-system-x86_64 -m 512 -cdrom 'has space.iso'" in out
    assert "warning: deprecated flag" in out
    assert "qemu log line 2" in out


def test_qemu_inspect_reports_no_log_output_placeholder_when_log_is_empty(tmp_path):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-inspect-empty-test"
    workdir.mkdir()
    (workdir / "qemu.log").write_text("")
    _register_fake_vm("inspect-empty-test", workdir)

    try:
        out = server.qemu_inspect(name="inspect-empty-test")
    finally:
        vm._vms.pop("inspect-empty-test", None)

    assert "(no QEMU log output)" in out


def test_qemu_inspect_rejects_non_positive_log_tail_lines():
    # Same validation-gap shape as qemu_serial's tail_lines check above.
    from qemu_mcp import server

    for bad in (0, -1, -50):
        try:
            server.qemu_inspect(name="no-such-vm", log_tail_lines=bad)
            assert False, f"expected ValueError for log_tail_lines={bad!r}"
        except ValueError as e:
            assert "log_tail_lines" in str(e)


class _BlockingQMPClient:
    """Stands in for QMPClient: signals it has been constructed, then blocks
    until the test releases it - parks boot() mid-flight (after Popen, mid
    QMP-connect, past the point where the name was reserved in _booting but
    before _vms[name] is written) so a second, concurrent boot() call for the
    same name has a deterministic window to observe it as in-progress."""

    started: threading.Event
    release: threading.Event

    def __init__(self, port, connect_timeout=20.0, read_timeout=15.0):
        _BlockingQMPClient.started.set()
        _BlockingQMPClient.release.wait(timeout=5)

    def command(self, name, **kwargs):
        return {}

    def close(self):
        pass


@pytest.mark.skipif(sys.platform == "win32", reason="fake binary is a POSIX shell script")
def test_boot_rejects_a_concurrent_boot_of_the_same_name(tmp_path, monkeypatch):
    # Regression test for a race on the module-level _vms registry: boot()'s
    # "is a VM already running under this name" check and its eventual
    # _vms[name] = vm write are far apart (find_qemu, Popen, and the QMP
    # handshake all happen in between), so two boot() calls for the same
    # name used to both pass the check and race to write _vms[name] last -
    # silently orphaning whichever call's QEMU process lost, untracked and
    # unstoppable via qemu_stop. This is a real race, not a hypothetical
    # one: sync tool functions (qemu_boot included) each run on their own
    # worker thread under the real mcp SDK (JSONRPCDispatcher spawns a task
    # per tools/call request - only `initialize` is handled inline on the
    # read loop - and FuncMetadata.call_fn runs a sync tool via
    # anyio.to_thread.run_sync), so a client pipelining two qemu_boot calls
    # for the same name genuinely reaches boot() from two OS threads at once.
    _make_fake_qemu_script(tmp_path, "exit 0")
    monkeypatch.setenv("PATH", str(tmp_path))
    _BlockingQMPClient.started = threading.Event()
    _BlockingQMPClient.release = threading.Event()
    monkeypatch.setattr(vm, "QMPClient", _BlockingQMPClient)
    iso = tmp_path / "fake.iso"
    iso.write_bytes(b"")

    kwargs = dict(
        name="concurrent-boot", arch="x86_64", memory_mb=64,
        iso=str(iso), kernel=None, append=None, initrd=None,
        disk=None, extra_args=None,
    )
    first_result = {}

    def _boot_first():
        first_result["vm"] = vm.boot(**kwargs)

    first_thread = threading.Thread(target=_boot_first)
    first_thread.start()
    try:
        assert _BlockingQMPClient.started.wait(timeout=5), "first boot() never reached QMPClient"
        # The first call has reserved the name and is parked mid-connect,
        # with nothing in _vms yet - exactly the window the pre-fix code
        # left unguarded.
        assert "concurrent-boot" in vm._booting
        assert "concurrent-boot" not in vm._vms

        with pytest.raises(RuntimeError, match="already being booted"):
            vm.boot(**kwargs)
    finally:
        _BlockingQMPClient.release.set()
        first_thread.join(timeout=5)

    assert first_result["vm"].name == "concurrent-boot"
    assert "concurrent-boot" not in vm._booting
    try:
        assert vm._vms["concurrent-boot"] is first_result["vm"]
    finally:
        booted = vm._vms.pop("concurrent-boot", None)
        if booted is not None:
            booted.proc.wait(timeout=3)
            shutil.rmtree(booted.workdir, ignore_errors=True)


def test_wait_serial_only_sees_output_after_the_last_match(tmp_path):
    """A second wait for the same marker used to match the old occurrence
    instantly; it must wait for a new one."""
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-wait-mark"
    workdir.mkdir()
    log = workdir / "serial.log"
    log.write_bytes(b"boot\n> ")
    fake = _register_fake_vm("wait-mark", workdir)
    fake.proc.returncode = None  # "running", so the loop keeps polling
    try:
        assert server.qemu_wait_serial("wait-mark", "> ", timeout_s=0).startswith("FOUND")
        assert server.qemu_wait_serial(
            "wait-mark", "> ", timeout_s=0, poll_interval_s=0.01).startswith("TIMEOUT")
        with open(log, "ab") as f:
            f.write(b"ok\n> ")
        assert server.qemu_wait_serial("wait-mark", "> ", timeout_s=0).startswith("FOUND")
        assert server.qemu_wait_serial(
            "wait-mark", "boot", timeout_s=0, from_start=True).startswith("FOUND")
        # Regression: the from_start=True call above matched "boot" at
        # position 0, well before the mark the prior "> " waits had already
        # advanced to (the end of the log). Before this fix, finding a match
        # that early unconditionally overwrote the mark with that earlier
        # position, rewinding it - so this next ordinary wait would have
        # immediately re-matched the *same* "> " the third call above already
        # consumed, instead of correctly finding no new occurrence yet.
        assert server.qemu_wait_serial(
            "wait-mark", "> ", timeout_s=0, poll_interval_s=0.01).startswith("TIMEOUT")
    finally:
        vm._vms.pop("wait-mark", None)


def test_type_sends_nothing_when_any_character_is_untypeable(tmp_path):
    from qemu_mcp import server

    sent = []

    class RecordingQMP(_FakeQMP):
        def command(self, name, **kwargs):
            sent.append((name, kwargs))

    workdir = tmp_path / "qemu-mcp-type-atomic"
    workdir.mkdir()
    fake = _register_fake_vm("type-atomic", workdir)
    fake.proc.returncode = None  # "running"
    fake.qmp = RecordingQMP()
    try:
        with pytest.raises(ValueError, match="cannot type"):
            server.qemu_type("type-atomic", "echo hé", delay_ms=0)
        assert sent == [], "a partial string was typed before the bad character"
        server.qemu_type("type-atomic", "ok", delay_ms=0)
        assert len(sent) == 2
    finally:
        vm._vms.pop("type-atomic", None)


def _fake_boot_returning(workdir, **vm_kwargs):
    """A stand-in for vm.boot() that skips QEMU entirely and just returns a
    VM object server.qemu_boot can build its confirmation message from.

    Every test_boot_* test above calls vm.boot() itself to check what ends
    up on the QEMU command line; none of them go through server.qemu_boot,
    so its own confirmation-message formatting (the machine/smp/accel/cpu/
    hostfwd/no_reboot/no_shutdown/max_runtime/vnc notes built from qemu_boot's
    params, plus vm.proc.pid and vm.serial_path) had no test of its own
    anywhere this suite runs (smoke_test.py exercises it, but only against a
    real QEMU binary this environment doesn't have). Monkeypatching vm.boot
    itself, rather than faking a whole QEMU process, isolates exactly that
    string-building code from vm.boot()'s own already-well-tested behavior.
    """
    proc = vm_kwargs.pop("proc", None) or _FakeProc()

    def fake_boot(name, arch, memory_mb, iso, kernel, append, initrd, disk, extra_args,
                  machine=None, smp=None, **kwargs):
        return vm.VM(
            name=name, proc=proc, qmp=_FakeQMP(), workdir=str(workdir),
            serial_path=str(workdir / "serial.log"), serial_console=_FakeSerial(),
            qemu_log=str(workdir / "qemu.log"), cmdline=["qemu-system-" + arch],
            arch=arch, machine=machine, **vm_kwargs,
        )
    return fake_boot


def test_qemu_boot_confirmation_message_includes_every_note(tmp_path, monkeypatch):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-boot-msg"
    workdir.mkdir()
    fake_proc = _FakeProc()
    fake_proc.pid = 4242
    monkeypatch.setattr(vm, "boot", _fake_boot_returning(
        workdir, proc=fake_proc, hostfwd="tcp::2222-:22", vnc_display=7,
    ))
    try:
        message = server.qemu_boot(
            name="boot-msg", kernel="x", arch="x86_64", memory_mb=512,
            machine="virt", smp=2, smp_cores=1, smp_threads=2,
            accel="kvm:tcg", cpu="max", hostfwd="tcp::2222-:22",
            no_reboot=True, no_shutdown=True, max_runtime_s=90, vnc_display=7,
        )
    finally:
        vm._vms.pop("boot-msg", None)

    assert "VM 'boot-msg' booted" in message
    assert "pid 4242" in message
    assert "x86_64" in message
    assert "512 MB" in message
    assert "-M virt" in message
    assert "-smp 2,cores=1,threads=2" in message
    assert "-accel kvm:tcg" in message
    assert "-cpu max" in message
    assert "hostfwd=tcp::2222-:22" in message
    assert "-no-reboot" in message
    assert "-no-shutdown" in message
    assert "auto-stops in 90s" in message
    assert "VNC on :7 (port 5907)" in message
    assert str(workdir / "serial.log") in message


def test_qemu_boot_confirmation_message_omits_unset_notes(tmp_path, monkeypatch):
    from qemu_mcp import server

    workdir = tmp_path / "qemu-mcp-boot-msg-bare"
    workdir.mkdir()
    monkeypatch.setattr(vm, "boot", _fake_boot_returning(workdir))
    try:
        message = server.qemu_boot(name="boot-msg-bare", kernel="x", memory_mb=128)
    finally:
        vm._vms.pop("boot-msg-bare", None)

    assert "128 MB" in message
    for absent in ("-M ", "-smp", "-accel", "-cpu", "hostfwd=", "-no-reboot",
                   "-no-shutdown", "auto-stops", "VNC on"):
        assert absent not in message
