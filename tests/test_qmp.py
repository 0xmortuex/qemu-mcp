"""Unit tests for qmp.py's QMPClient. No real QEMU needed - QMPClient is
tested against a plain local TCP socket standing in for QEMU's QMP server.
"""

import json
import os
import socket
import sys
import threading
from typing import Any

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from qemu_mcp.qmp import QMPClient, QMPError  # noqa: E402


def _fake_qmp_server(hold_open):
    """A QMP server that completes the handshake, then never answers the
    next command - `hold_open` keeps the connection alive so the client's
    next read genuinely times out instead of seeing a closed socket.
    """
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    port = server.getsockname()[1]
    server.listen(1)

    def run():
        conn, _ = server.accept()
        conn.sendall(b'{"QMP": {"version": {}}}\n')
        conn.recv(65536)  # qmp_capabilities
        conn.sendall(b'{"return": {}}\n')
        conn.recv(65536)  # the command under test
        hold_open.wait()
        conn.close()

    threading.Thread(target=run, daemon=True).start()
    return server, port


def test_command_wraps_a_read_timeout_in_qmp_error():
    hold_open = threading.Event()
    server, port = _fake_qmp_server(hold_open)
    try:
        client = QMPClient(port)
        client.sock.settimeout(0.2)
        with pytest.raises(QMPError, match="timed out"):
            client.command("query-status")
    finally:
        hold_open.set()
        client.close()
        server.close()


def test_read_timeout_is_configurable_via_constructor():
    hold_open = threading.Event()
    server, port = _fake_qmp_server(hold_open)
    try:
        client = QMPClient(port, read_timeout=0.2)
        assert client.sock.gettimeout() == 0.2
        with pytest.raises(QMPError, match="timed out"):
            client.command("query-status")
    finally:
        hold_open.set()
        client.close()
        server.close()


def test_command_accepts_an_argument_literally_called_name():
    # qemu_qmp forwards an arbitrary caller-supplied dict as **arguments;
    # a real QMP command (query-rx-filter) has an optional "name" argument,
    # which used to collide with command()'s own "name" parameter and raise
    # a raw TypeError instead of reaching QEMU at all.
    server, port = _echoing_qmp_server()
    try:
        client = QMPClient(port)
        assert client.command("query-rx-filter", name="net0") == {"got": "query-rx-filter"}
    finally:
        client.close()
        server.close()


def test_command_accepts_keyword_and_non_identifier_argument_names():
    # qemu_qmp forwards an arbitrary caller-supplied dict as
    # **(arguments or {}); a key that collides with a Python keyword (e.g.
    # "class", a real argument of QMP's device_add) or isn't a valid
    # identifier at all (e.g. "command-line", the snapshot tools' own
    # human-monitor-command argument, already covered by
    # test_qemu_qmp_passes_arguments_through_as_kwargs in test_vm.py) both
    # still reach **kwargs unpacking fine - unlike a literal keyword
    # argument in source code, ** unpacking isn't identifier-constrained.
    # An earlier backlog note raised this as "worth double-checking" and a
    # later audit confirmed it with a throwaway script, but nothing before
    # this test locked that finding in as a real regression test.
    received: dict[str, Any] = {}
    server, port = _recording_qmp_server(received)
    try:
        client = QMPClient(port)
        client.command("device_add", **{"class": "virtio-net-pci", "command-line": "x"})
    finally:
        client.close()
        server.close()
    assert received == {"class": "virtio-net-pci", "command-line": "x"}


def _recording_qmp_server(received):
    """A QMP server that completes the handshake, then records the next
    command's full "arguments" dict into the given dict before replying.
    """
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    port = server.getsockname()[1]
    server.listen(1)

    def run():
        conn, _ = server.accept()
        conn.sendall(b'{"QMP": {"version": {}}}\n')
        buf = b""
        while b"\n" not in buf:
            buf += conn.recv(65536)
        _, buf = buf.split(b"\n", 1)  # qmp_capabilities
        conn.sendall(b'{"return": {}}\n')
        while b"\n" not in buf:
            buf += conn.recv(65536)
        line, _buf = buf.split(b"\n", 1)
        received.update(json.loads(line).get("arguments", {}))
        conn.sendall(b'{"return": {}}\n')
        conn.close()

    threading.Thread(target=run, daemon=True).start()
    return server, port


def test_command_wraps_a_send_error_in_qmp_error():
    client = QMPClient.__new__(QMPClient)
    client.sock = _RaisingSocket()
    client._lock = threading.Lock()
    with pytest.raises(QMPError, match="QMP connection error"):
        client.command("query-status")


class _RaisingSocket:
    def sendall(self, data):
        raise OSError("Broken pipe")


def _echoing_qmp_server():
    """A QMP server that completes the handshake, then replies to every
    subsequent command with {"return": {"got": <command name>}} - used to
    detect cross-talk if two commands' responses get swapped between
    threads sharing one QMPClient.
    """
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    port = server.getsockname()[1]
    server.listen(1)

    def run():
        conn, _ = server.accept()
        conn.sendall(b'{"QMP": {"version": {}}}\n')
        buf = b""
        while b"\n" not in buf:
            buf += conn.recv(65536)
        _, buf = buf.split(b"\n", 1)  # qmp_capabilities
        conn.sendall(b'{"return": {}}\n')
        while True:
            while b"\n" not in buf:
                chunk = conn.recv(65536)
                if not chunk:
                    conn.close()
                    return
                buf += chunk
            line, buf = buf.split(b"\n", 1)
            name = json.loads(line)["execute"]
            conn.sendall(json.dumps({"return": {"got": name}}).encode() + b"\n")

    threading.Thread(target=run, daemon=True).start()
    return server, port


def test_command_serializes_concurrent_calls_without_cross_talk():
    server, port = _echoing_qmp_server()
    try:
        client = QMPClient(port)
        results: dict[int, Any] = {}
        errors: list[BaseException] = []

        def worker(i: int) -> None:
            try:
                results[i] = client.command(f"cmd{i}")
            except BaseException as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        assert not errors
        for i in range(12):
            assert results[i] == {"got": f"cmd{i}"}
    finally:
        client.close()
        server.close()


def test_read_msg_raises_qmp_error_when_connection_is_closed_by_peer():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    port = server.getsockname()[1]
    server.listen(1)

    def run():
        conn, _ = server.accept()
        conn.sendall(b'{"QMP": {"version": {}}}\n')
        conn.recv(65536)
        conn.sendall(b'{"return": {}}\n')
        conn.close()

    threading.Thread(target=run, daemon=True).start()
    try:
        client = QMPClient(port)
        with pytest.raises(QMPError, match="closed by QEMU"):
            client.command("query-status")
    finally:
        server.close()


def test_read_msg_wraps_connection_reset_in_qmp_error():
    # _read_msg()'s except (ConnectionResetError, ConnectionAbortedError)
    # branch - per its own comment, Windows reports QEMU closing its end as
    # an abort/reset (WinError 10053/10054) rather than the clean EOF
    # test_read_msg_raises_qmp_error_when_connection_is_closed_by_peer above
    # already covers. That branch had no test anywhere: every existing
    # closed-connection test only ever triggers a real empty recv().
    client = QMPClient.__new__(QMPClient)
    client.sock = _RecvRaisingSocket(ConnectionResetError("Connection reset by peer"))
    client._lock = threading.Lock()
    client._buf = b""
    with pytest.raises(QMPError, match="QMP connection closed by QEMU"):
        client._read_msg()


def test_read_msg_wraps_a_generic_os_error_in_qmp_error():
    # _read_msg()'s final "except OSError" catch-all (anything that isn't a
    # TimeoutError or a ConnectionResetError/ConnectionAbortedError) had no
    # test either.
    client = QMPClient.__new__(QMPClient)
    client.sock = _RecvRaisingSocket(OSError("Network is unreachable"))
    client._lock = threading.Lock()
    client._buf = b""
    with pytest.raises(QMPError, match="QMP connection error"):
        client._read_msg()


class _RecvRaisingSocket:
    def __init__(self, exc: OSError):
        self._exc = exc

    def recv(self, n):
        raise self._exc


def test_read_msg_wraps_a_malformed_json_line_in_qmp_error():
    # json.JSONDecodeError is a ValueError, not an OSError - confirmed this
    # test fails against the pre-fix source with a raw JSONDecodeError
    # escaping command() uncaught, instead of the QMPError every other
    # QMPClient failure path already raises.
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    port = server.getsockname()[1]
    server.listen(1)

    def run():
        conn, _ = server.accept()
        conn.sendall(b'{"QMP": {"version": {}}}\n')
        conn.recv(65536)  # qmp_capabilities
        conn.sendall(b'{"return": {}}\n')
        conn.recv(65536)  # the command under test
        conn.sendall(b"not valid json\n")

    threading.Thread(target=run, daemon=True).start()
    try:
        client = QMPClient(port)
        with pytest.raises(QMPError, match="isn't valid JSON"):
            client.command("query-status")
    finally:
        client.close()
        server.close()


def test_connect_raises_qmp_error_after_timing_out_with_nothing_listening():
    # Covers the retry-connect loop itself (__init__ retries OSError until
    # connect_timeout elapses, then raises) - every other test in this file
    # starts from a QMPClient that already connected successfully, so this
    # path (the one a caller actually hits when QEMU never opens its QMP
    # socket at all, e.g. it crashed before binding it) had no direct test.
    # Bind-then-close instead of an arbitrary unused port number: that
    # guarantees nothing else on this machine can be listening on it.
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    with pytest.raises(QMPError, match="could not connect"):
        QMPClient(port, connect_timeout=0.3)


def test_command_raises_qmp_error_with_desc_on_an_error_response():
    # Covers command()'s "error" in resp branch - every qemu_* tool's
    # error reporting for a QMP command QEMU itself rejects (bad argument,
    # unknown device, snapshot failure, ...) goes through this exact line,
    # but nothing exercised it: every other test here only ever sees
    # {"return": ...} responses.
    server, port = _erroring_qmp_server({"class": "GenericError", "desc": "no such device"})
    try:
        client = QMPClient(port)
        with pytest.raises(QMPError, match="no such device"):
            client.command("device_del", id="nope")
    finally:
        client.close()
        server.close()


def test_command_raises_qmp_error_with_whole_dict_when_desc_is_missing():
    # resp["error"].get("desc", resp["error"]) falls back to the whole error
    # dict when "desc" isn't present - real QEMU always sends "desc", but
    # nothing pinned this fallback behavior either.
    server, port = _erroring_qmp_server({"class": "GenericError"})
    try:
        client = QMPClient(port)
        with pytest.raises(QMPError, match="GenericError"):
            client.command("device_del", id="nope")
    finally:
        client.close()
        server.close()


def _erroring_qmp_server(error):
    """A QMP server that completes the handshake, then replies to the next
    command with {"error": error}."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    port = server.getsockname()[1]
    server.listen(1)

    def run():
        conn, _ = server.accept()
        conn.sendall(b'{"QMP": {"version": {}}}\n')
        conn.recv(65536)  # qmp_capabilities
        conn.sendall(b'{"return": {}}\n')
        conn.recv(65536)  # the command under test
        conn.sendall(json.dumps({"error": error}).encode() + b"\n")

    threading.Thread(target=run, daemon=True).start()
    return server, port


def test_read_msg_raises_qmp_error_when_sock_is_already_none():
    # _read_msg()'s own "if self.sock is None" guard (checked separately
    # from command()'s identical guard below, since _read_msg() is also
    # called directly from __init__ for the initial greeting) had no test -
    # every other _read_msg() test here starts from a live socket.
    client = QMPClient.__new__(QMPClient)
    client.sock = None
    client._lock = threading.Lock()
    with pytest.raises(QMPError, match="QMP connection is closed"):
        client._read_msg()


def test_command_raises_qmp_error_when_sock_is_already_none():
    # command()'s "if self.sock is None" guard - hit when a caller (e.g.
    # qemu_qmp) issues a command after close() has already run. Without
    # this guard the next line's self.sock.sendall(...) would raise a raw
    # AttributeError instead of the QMPError every other closed-connection
    # path here raises.
    client = QMPClient.__new__(QMPClient)
    client.sock = None
    client._lock = threading.Lock()
    with pytest.raises(QMPError, match="QMP connection is closed"):
        client.command("query-status")


def test_close_swallows_an_os_error_from_the_socket_itself():
    # close()'s "except OSError: pass" around sock.close() - a socket can
    # raise on close() in rare cases (e.g. already in an error state); close()
    # must still clear self.sock so a later call sees the same clean
    # "connection is closed" QMPError instead of the raw OSError leaking out.
    client = QMPClient.__new__(QMPClient)
    client.sock = _CloseRaisingSocket()
    client._lock = threading.Lock()
    client.close()  # must not raise
    assert client.sock is None


class _CloseRaisingSocket:
    def close(self):
        raise OSError("Bad file descriptor")


def test_close_waits_for_an_in_progress_command_before_closing():
    # close() must share command()'s lock: vm.stop() calls qmp.close()
    # without waiting for a concurrent qemu_qmp call the way it waits for
    # qemu_wait_serial/qemu_wait_screen/qemu_screenshot (those mark
    # themselves in_use(), qemu_qmp doesn't) - so a close() that doesn't
    # itself coordinate with command() could null out self.sock mid-call,
    # turning a clean QMPError into a raw AttributeError. Simulating an
    # in-progress command by holding the lock directly (rather than racing
    # a real blocked socket read, which is inherently timing-dependent) is
    # the same deterministic approach test_serial.py's concurrency tests use.
    client = QMPClient.__new__(QMPClient)
    client.sock = socket.socket()
    client._lock = threading.Lock()
    closed = threading.Event()

    client._lock.acquire()
    try:
        t = threading.Thread(target=lambda: (client.close(), closed.set()))
        t.start()
        t.join(timeout=0.3)
        assert not closed.is_set(), "close() must block while a command is in flight"
    finally:
        client._lock.release()
    t.join(timeout=2)
    assert closed.is_set()
    assert client.sock is None
