"""Tests for SSH command construction."""

from __future__ import annotations

import base64
import socket
import sys

import pyperclip
import pytest

from app.models import Forward, Server
from app.ssh import (
    JumpResolutionError,
    _clipboard_failure_message,
    _paste_hint,
    check_server_availability,
    connect,
    has_sftp,
    has_ssh,
    resolve_jump_chain,
    sftp_session,
)

# ---------------------------------------------------------------------------
# has_ssh
# ---------------------------------------------------------------------------


def test_has_ssh_when_present(monkeypatch):
    """Test SSH client detection when it exists on PATH."""
    monkeypatch.setattr("app.ssh.shutil.which", lambda _: "/usr/bin/ssh")
    assert has_ssh() is True


def test_has_ssh_when_absent(monkeypatch):
    """Test SSH client detection when it is not on PATH."""
    monkeypatch.setattr("app.ssh.shutil.which", lambda _: None)
    assert has_ssh() is False


# ---------------------------------------------------------------------------
# _paste_hint
# ---------------------------------------------------------------------------


def test_paste_hint_macos(monkeypatch):
    """Test macOS paste hint uses Cmd+V."""
    monkeypatch.setattr("app.ssh.platform.system", lambda: "Darwin")
    assert "Cmd+V" in _paste_hint()


def test_paste_hint_linux(monkeypatch):
    """Test Linux paste hint is generic (no keyboard shortcut assumed)."""
    monkeypatch.setattr("app.ssh.platform.system", lambda: "Linux")
    hint = _paste_hint()
    assert "clipboard" in hint
    assert "Cmd+V" not in hint
    assert "Ctrl+Shift+V" not in hint


# ---------------------------------------------------------------------------
# _clipboard_failure_message
# ---------------------------------------------------------------------------


def test_clipboard_failure_message_linux_suggests_clipboard_tools(monkeypatch):
    """Test Linux clipboard failure message lists wl-clipboard, xclip, xsel."""
    monkeypatch.setattr("app.ssh.platform.system", lambda: "Linux")
    msg = _clipboard_failure_message(Exception("no mechanism"))
    assert "wl-clipboard" in msg
    assert "xclip" in msg
    assert "xsel" in msg


def test_clipboard_failure_message_non_linux_only_show_pass(monkeypatch):
    """Test non-Linux clipboard failure message does not mention Linux tools."""
    monkeypatch.setattr("app.ssh.platform.system", lambda: "Darwin")
    msg = _clipboard_failure_message(Exception("no mechanism"))
    assert "show-pass" in msg
    assert "wl-clipboard" not in msg


# ---------------------------------------------------------------------------
# connect — no SSH client
# ---------------------------------------------------------------------------


def test_connect_no_ssh_returns_127(monkeypatch):
    """Test connect returns exit code 127 when SSH client is missing."""
    monkeypatch.setattr("app.ssh.has_ssh", lambda: False)
    monkeypatch.setattr("app.ssh.platform.system", lambda: "Linux")
    monkeypatch.setattr("app.ssh.console.print", lambda _: None)

    rc = connect(Server(name="s", host="h", username="u"), copy_password=False)
    assert rc == 127


def test_connect_no_ssh_macos_suggests_brew(monkeypatch):
    """Test macOS no-SSH message mentions brew install openssh."""
    messages: list[str] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: False)
    monkeypatch.setattr("app.ssh.platform.system", lambda: "Darwin")
    monkeypatch.setattr("app.ssh.console.print", lambda m: messages.append(str(m)))

    connect(Server(name="s", host="h", username="u"), copy_password=False)
    assert any("brew install openssh" in m for m in messages)


def test_connect_no_ssh_linux_suggests_apt(monkeypatch):
    """Test Linux no-SSH message mentions apt install."""
    messages: list[str] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: False)
    monkeypatch.setattr("app.ssh.platform.system", lambda: "Linux")
    monkeypatch.setattr("app.ssh.console.print", lambda m: messages.append(str(m)))

    connect(Server(name="s", host="h", username="u"), copy_password=False)
    assert any("apt install" in m for m in messages)


def test_connect_no_ssh_windows_suggests_winget(monkeypatch):
    """Test Windows no-SSH message mentions winget."""
    messages: list[str] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: False)
    monkeypatch.setattr("app.ssh.platform.system", lambda: "Windows")
    monkeypatch.setattr("app.ssh.console.print", lambda m: messages.append(str(m)))

    connect(Server(name="s", host="h", username="u"), copy_password=False)
    assert any("winget" in m for m in messages)


# ---------------------------------------------------------------------------
# connect — subprocess errors
# ---------------------------------------------------------------------------


def test_connect_keyboard_interrupt_returns_130(monkeypatch):
    """Test that Ctrl+C during SSH session returns exit code 130."""

    def raise_interrupt(_cmd):
        raise KeyboardInterrupt

    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", raise_interrupt)

    rc = connect(Server(name="s", host="h", username="u"), copy_password=False)
    assert rc == 130


def test_connect_subprocess_error_returns_1(monkeypatch):
    """Test that an unexpected subprocess error returns exit code 1."""
    messages: list[str] = []

    def raise_error(_cmd):
        raise OSError("permission denied")

    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", raise_error)
    monkeypatch.setattr("app.ssh.console.print", lambda m: messages.append(str(m)))

    rc = connect(Server(name="s", host="h", username="u"), copy_password=False)
    assert rc == 1
    assert any("SSH execution error" in m for m in messages)


# ---------------------------------------------------------------------------
# connect — existing tests kept intact
# ---------------------------------------------------------------------------


def test_connect_uses_plain_ssh_without_explicit_key(monkeypatch):
    """Test OpenSSH defaults are left untouched when no key is pinned."""
    commands: list[list[str]] = []

    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(name="prod", host="prod.example.com", username="deploy")
    exit_code = connect(server, copy_password=False)

    assert exit_code == 0
    assert commands == [["ssh", "-p", "22", "deploy@prod.example.com"]]


def test_connect_passes_explicit_key_and_certificate(monkeypatch):
    """Test explicit key and certificate paths are forwarded to ssh."""
    commands: list[list[str]] = []

    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(
        name="prod",
        host="prod.example.com",
        username="deploy",
        port=2222,
        key_path="/keys/work_ed25519",
        certificate_path="/keys/work_ed25519-cert.pub",
    )
    exit_code = connect(server, copy_password=False)

    assert exit_code == 0
    assert commands == [
        [
            "ssh",
            "-p",
            "2222",
            "-i",
            "/keys/work_ed25519",
            "-o",
            "CertificateFile=/keys/work_ed25519-cert.pub",
            "deploy@prod.example.com",
        ]
    ]


def test_connect_copies_password_with_windows_specific_paste_hint(monkeypatch):
    """Test password copy uses a Windows-friendly paste hint."""
    commands: list[list[str]] = []
    copied_passwords: list[str] = []
    printed_messages: list[str] = []

    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.platform.system", lambda: "Windows")
    monkeypatch.setattr("app.ssh.pyperclip.copy", lambda password: copied_passwords.append(password))
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)
    monkeypatch.setattr("app.ssh.console.print", lambda message: printed_messages.append(str(message)))

    server = Server(name="prod", host="prod.example.com", username="deploy", password="secret123")
    exit_code = connect(server)

    assert exit_code == 0
    assert copied_passwords == ["secret123"]
    assert commands == [["ssh", "-p", "22", "deploy@prod.example.com"]]
    assert any("Ctrl+Shift+V or right-click" in message for message in printed_messages)


def test_connect_clipboard_failure_shows_linux_specific_fallback(monkeypatch):
    """Test clipboard failures explain Linux clipboard dependencies and the fallback command."""
    commands: list[list[str]] = []
    printed_messages: list[str] = []

    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.platform.system", lambda: "Linux")

    def fail_copy(_: str) -> None:
        raise pyperclip.PyperclipException("Pyperclip could not find a copy/paste mechanism")

    monkeypatch.setattr("app.ssh.pyperclip.copy", fail_copy)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)
    monkeypatch.setattr("app.ssh.console.print", lambda message: printed_messages.append(str(message)))

    server = Server(name="prod", host="prod.example.com", username="deploy", password="secret123")
    exit_code = connect(server)

    assert exit_code == 0
    assert commands == [["ssh", "-p", "22", "deploy@prod.example.com"]]
    assert any("wl-clipboard" in message for message in printed_messages)
    assert any("xclip" in message for message in printed_messages)
    assert any("better-ssh show-pass" in message for message in printed_messages)


def test_connect_clipboard_falls_back_to_osc52_on_tty(monkeypatch):
    """With no clipboard helper, a real TTY gets the password via OSC 52."""
    commands: list[list[str]] = []
    printed_messages: list[str] = []

    class FakeStdout:
        def __init__(self):
            self.written = ""

        def isatty(self):
            return True

        def write(self, text):
            self.written += text

        def flush(self):
            pass

    fake_stdout = FakeStdout()
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.platform.system", lambda: "Linux")

    def fail_copy(_: str) -> None:
        raise pyperclip.PyperclipException("Pyperclip could not find a copy/paste mechanism")

    monkeypatch.setattr("app.ssh.pyperclip.copy", fail_copy)
    monkeypatch.setattr(sys, "stdout", fake_stdout)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)
    monkeypatch.setattr("app.ssh.console.print", lambda message: printed_messages.append(str(message)))

    server = Server(name="prod", host="prod.example.com", username="deploy", password="secret123")
    exit_code = connect(server)

    assert exit_code == 0
    expected = base64.b64encode(b"secret123").decode("ascii")
    assert f"\x1b]52;c;{expected}\x07" in fake_stdout.written
    assert any("Password copied to clipboard" in message for message in printed_messages)


def test_connect_missing_ssh_on_freebsd_shows_pkg_hint(monkeypatch):
    """BSD gets a pkg install hint, not Linux apt/dnf instructions."""
    printed_messages: list[str] = []

    monkeypatch.setattr("app.ssh.has_ssh", lambda: False)
    monkeypatch.setattr("app.ssh.platform.system", lambda: "FreeBSD")
    monkeypatch.setattr("app.ssh.console.print", lambda message: printed_messages.append(str(message)))

    server = Server(name="prod", host="prod.example.com", username="deploy")
    exit_code = connect(server)

    assert exit_code == 127
    assert any("pkg install openssh-portable" in message for message in printed_messages)
    assert not any("apt install" in message for message in printed_messages)


# ---------------------------------------------------------------------------
# check_server_availability
# ---------------------------------------------------------------------------


class _MockSocket:
    """Socket stub that returns a fixed connect_ex result or raises an exception."""

    def __init__(self, connect_result=0, connect_raises=None):
        self._connect_result = connect_result
        self._connect_raises = connect_raises
        self.connected_to: tuple | None = None

    def settimeout(self, _timeout):
        pass

    def connect_ex(self, addr):
        self.connected_to = addr
        if self._connect_raises is not None:
            raise self._connect_raises
        return self._connect_result

    def close(self):
        pass


def _fake_getaddrinfo(addresses):
    """Return a getaddrinfo stub yielding the given (family, sockaddr) pairs."""

    def fake(host, port, **kwargs):
        assert kwargs.get("type") == socket.SOCK_STREAM
        return [(family, socket.SOCK_STREAM, 6, "", sockaddr) for family, sockaddr in addresses]

    return fake


def test_check_availability_reachable(monkeypatch):
    """Test that a successful TCP connection is reported as reachable."""
    monkeypatch.setattr(
        "app.ssh.socket.getaddrinfo",
        _fake_getaddrinfo([(socket.AF_INET, ("prod.example.com", 22))]),
    )
    monkeypatch.setattr("app.ssh.socket.socket", lambda *a, **kw: _MockSocket(connect_result=0))

    available, msg, elapsed = check_server_availability(
        Server(name="s", host="prod.example.com", username="u", port=22)
    )

    assert available is True
    assert msg == "reachable"
    assert elapsed >= 0


def test_check_availability_port_closed(monkeypatch):
    """Test that a refused connection is reported as port closed."""
    monkeypatch.setattr(
        "app.ssh.socket.getaddrinfo",
        _fake_getaddrinfo([(socket.AF_INET, ("prod.example.com", 22))]),
    )
    monkeypatch.setattr("app.ssh.socket.socket", lambda *a, **kw: _MockSocket(connect_result=111))

    available, msg, elapsed = check_server_availability(Server(name="s", host="prod.example.com", username="u"))

    assert available is False
    assert msg == "port closed"
    assert elapsed >= 0


def test_check_availability_dns_error(monkeypatch):
    """Test that a DNS failure is reported correctly."""
    monkeypatch.setattr(
        "app.ssh.socket.getaddrinfo",
        lambda *a, **kw: (_ for _ in ()).throw(socket.gaierror("Name or service not known")),
    )

    available, msg, elapsed = check_server_availability(Server(name="s", host="nonexistent.invalid", username="u"))

    assert available is False
    assert msg == "DNS error"
    assert elapsed >= 0


def test_check_availability_timeout(monkeypatch):
    """Test that a timeout is reported correctly."""
    monkeypatch.setattr(
        "app.ssh.socket.getaddrinfo",
        _fake_getaddrinfo([(socket.AF_INET, ("10.255.255.1", 22))]),
    )
    monkeypatch.setattr(
        "app.ssh.socket.socket",
        lambda *a, **kw: _MockSocket(connect_raises=TimeoutError()),
    )

    available, msg, elapsed = check_server_availability(Server(name="s", host="10.255.255.1", username="u"))

    assert available is False
    assert msg == "timeout"
    assert elapsed >= 0


def test_check_availability_unexpected_error(monkeypatch):
    """Test that unexpected socket errors surface the error message."""
    monkeypatch.setattr(
        "app.ssh.socket.getaddrinfo",
        _fake_getaddrinfo([(socket.AF_INET, ("h", 22))]),
    )
    monkeypatch.setattr(
        "app.ssh.socket.socket",
        lambda *a, **kw: _MockSocket(connect_raises=OSError("network unreachable")),
    )

    available, msg, elapsed = check_server_availability(Server(name="s", host="h", username="u"))

    assert available is False
    assert "network unreachable" in msg
    assert elapsed >= 0


def test_check_availability_uses_server_host_and_port(monkeypatch):
    """Test that the correct host and port from the server are passed to the socket."""
    sock = _MockSocket(connect_result=0)
    monkeypatch.setattr(
        "app.ssh.socket.getaddrinfo",
        _fake_getaddrinfo([(socket.AF_INET, ("custom.host", 2222))]),
    )
    monkeypatch.setattr("app.ssh.socket.socket", lambda *a, **kw: sock)

    check_server_availability(Server(name="s", host="custom.host", username="u", port=2222))

    assert sock.connected_to == ("custom.host", 2222)


def test_check_availability_ipv6_only_host_is_reachable(monkeypatch):
    """An AAAA-only host probes over IPv6 instead of failing as DNS error."""
    families_seen = []

    def fake_socket(family, *args, **kwargs):
        families_seen.append(family)
        return _MockSocket(connect_result=0)

    monkeypatch.setattr(
        "app.ssh.socket.getaddrinfo",
        _fake_getaddrinfo([(socket.AF_INET6, ("2001:db8::1", 22, 0, 0))]),
    )
    monkeypatch.setattr("app.ssh.socket.socket", fake_socket)

    available, msg, _elapsed = check_server_availability(Server(name="s", host="v6.example.com", username="u"))

    assert available is True
    assert msg == "reachable"
    assert families_seen == [socket.AF_INET6]


def test_check_availability_falls_through_refused_v4_to_v6(monkeypatch):
    """If the first resolved address refuses, the next family is still tried."""
    socks = [_MockSocket(connect_result=111), _MockSocket(connect_result=0)]
    monkeypatch.setattr(
        "app.ssh.socket.getaddrinfo",
        _fake_getaddrinfo(
            [
                (socket.AF_INET, ("dual.example.com", 22)),
                (socket.AF_INET6, ("2001:db8::1", 22, 0, 0)),
            ]
        ),
    )
    monkeypatch.setattr("app.ssh.socket.socket", lambda *a, **kw: socks.pop(0))

    available, msg, _elapsed = check_server_availability(Server(name="s", host="dual.example.com", username="u"))

    assert available is True
    assert msg == "reachable"


# ---------------------------------------------------------------------------
# ProxyJump / jump host resolution
# ---------------------------------------------------------------------------


def test_resolve_jump_chain_no_jump_returns_empty():
    """Test server without jump_host yields an empty chain."""
    target = Server(name="target", host="t.example", username="u")
    assert resolve_jump_chain(target, [target]) == []


def test_resolve_jump_chain_single_hop():
    """Test single jump host is resolved to one-element chain."""
    bastion = Server(name="bastion", host="b.example", username="ops", port=2222)
    target = Server(name="target", host="t.example", username="u", jump_host="bastion")
    chain = resolve_jump_chain(target, [bastion, target])
    assert [s.name for s in chain] == ["bastion"]


def test_resolve_jump_chain_multi_hop():
    """Test multi-hop jump chain is walked in correct order."""
    outer = Server(name="outer", host="o.example", username="ops")
    inner = Server(name="inner", host="i.example", username="ops", jump_host="outer")
    target = Server(name="target", host="t.example", username="u", jump_host="inner")
    chain = resolve_jump_chain(target, [outer, inner, target])
    assert [s.name for s in chain] == ["inner", "outer"]


def test_resolve_jump_chain_cycle_raises():
    """Test cycle in jump chain raises JumpResolutionError."""
    a = Server(name="a", host="a.example", username="u", jump_host="b")
    b = Server(name="b", host="b.example", username="u", jump_host="a")
    with pytest.raises(JumpResolutionError, match="cycle"):
        resolve_jump_chain(a, [a, b])


def test_resolve_jump_chain_missing_jump_raises():
    """Test unknown jump host name raises JumpResolutionError."""
    target = Server(name="target", host="t.example", username="u", jump_host="ghost")
    with pytest.raises(JumpResolutionError, match="not found"):
        resolve_jump_chain(target, [target])


def test_connect_builds_proxyjump_argument(monkeypatch):
    """Test connect adds -J user@host:port when jump_host is set."""
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    bastion = Server(name="bastion", host="b.example", username="ops", port=2222)
    target = Server(name="target", host="t.example", username="u", jump_host="bastion")

    rc = connect(target, copy_password=False, all_servers=[bastion, target])

    assert rc == 0
    assert commands == [["ssh", "-p", "22", "-J", "ops@b.example:2222", "u@t.example"]]


def test_connect_builds_multi_hop_proxyjump(monkeypatch):
    """Test connect builds comma-separated -J for multi-hop chains."""
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    outer = Server(name="outer", host="o.example", username="x")
    inner = Server(name="inner", host="i.example", username="y", jump_host="outer")
    target = Server(name="target", host="t.example", username="z", jump_host="inner")

    rc = connect(target, copy_password=False, all_servers=[outer, inner, target])

    assert rc == 0
    assert commands[0][3] == "-J"
    assert commands[0][4] == "y@i.example:22,x@o.example:22"


def test_connect_adds_server_alive_options_when_keep_alive_set(monkeypatch):
    """Test connect emits ServerAliveInterval/CountMax when keep_alive_interval is set."""
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(name="prod", host="prod.example", username="deploy", keep_alive_interval=45)
    rc = connect(server, copy_password=False)

    assert rc == 0
    cmd = commands[0]
    # -o ServerAliveInterval=45 and -o ServerAliveCountMax=3 must both appear
    assert "-o" in cmd
    assert "ServerAliveInterval=45" in cmd
    assert "ServerAliveCountMax=3" in cmd


def test_connect_omits_server_alive_options_when_keep_alive_unset(monkeypatch):
    """Test connect does not emit ServerAliveInterval when the field is None."""
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(name="prod", host="prod.example", username="deploy")
    connect(server, copy_password=False)

    assert not any("ServerAliveInterval" in part for part in commands[0])


def test_connect_reports_jump_resolution_error(monkeypatch, capsys):
    """Test connect returns 1 and prints an error when jump chain cannot be resolved."""
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    target = Server(name="target", host="t.example", username="u", jump_host="ghost")
    rc = connect(target, copy_password=False, all_servers=[target])

    assert rc == 1
    assert commands == []


# ---------------------------------------------------------------------------
# Port forwarding (-L, -R, -D)
# ---------------------------------------------------------------------------


def test_connect_adds_local_port_forward(monkeypatch):
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(
        name="app",
        host="app.example",
        username="deploy",
        forwards=[Forward(type="local", local_port=5432, remote_host="localhost", remote_port=5432)],
    )
    connect(server, copy_password=False)

    cmd = commands[0]
    assert "-L" in cmd
    assert "5432:localhost:5432" in cmd


def test_connect_adds_remote_port_forward(monkeypatch):
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(
        name="app",
        host="app.example",
        username="deploy",
        forwards=[Forward(type="remote", local_port=9000, remote_host="internal", remote_port=9000)],
    )
    connect(server, copy_password=False)

    cmd = commands[0]
    assert "-R" in cmd
    assert "9000:internal:9000" in cmd


def test_connect_adds_dynamic_socks_forward(monkeypatch):
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(
        name="app",
        host="app.example",
        username="deploy",
        forwards=[Forward(type="dynamic", local_port=1080)],
    )
    connect(server, copy_password=False)

    cmd = commands[0]
    assert "-D" in cmd
    assert "1080" in cmd


def test_connect_preserves_bind_host_in_forward_spec(monkeypatch):
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(
        name="app",
        host="app.example",
        username="deploy",
        forwards=[
            Forward(type="local", bind_host="127.0.0.1", local_port=8080, remote_host="web", remote_port=80),
        ],
    )
    connect(server, copy_password=False)

    assert "127.0.0.1:8080:web:80" in commands[0]


def test_connect_emits_all_forwards_in_order(monkeypatch):
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(
        name="app",
        host="app.example",
        username="deploy",
        forwards=[
            Forward(type="local", local_port=5432, remote_host="db", remote_port=5432),
            Forward(type="dynamic", local_port=1080),
        ],
    )
    connect(server, copy_password=False)

    cmd = commands[0]
    l_index = cmd.index("-L")
    d_index = cmd.index("-D")
    assert l_index < d_index  # preserved order
    assert cmd[l_index + 1] == "5432:db:5432"
    assert cmd[d_index + 1] == "1080"


def test_connect_runs_pre_hook_before_ssh(monkeypatch):
    """Test a successful pre-connect hook runs, then ssh is invoked."""
    order: list[str] = []

    def fake_call(cmd, shell=False):
        if shell:
            order.append(f"shell:{cmd}")
            return 0
        order.append(f"ssh:{cmd[0]}")
        return 0

    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", fake_call)

    server = Server(
        name="h",
        host="h.example",
        username="u",
        pre_connect_cmd="echo before",
    )
    rc = connect(server, copy_password=False)

    assert rc == 0
    # Pre hook runs first (via shell), then ssh via argv
    assert order[0].startswith("shell:echo before")
    assert order[1] == "ssh:ssh"


def test_connect_aborts_when_pre_hook_fails(monkeypatch):
    """Test a non-zero pre-connect exit aborts the connect entirely."""
    calls: list[str] = []

    def fake_call(cmd, shell=False):
        if shell:
            calls.append(f"shell:{cmd}")
            return 2  # pre hook fails
        calls.append("ssh")
        return 0

    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", fake_call)

    server = Server(
        name="h",
        host="h.example",
        username="u",
        pre_connect_cmd="failing-vpn-connect",
        post_connect_cmd="this should NOT run",
    )
    rc = connect(server, copy_password=False)

    assert rc == 2
    # Only the shell hook should have been invoked; ssh and post never ran
    assert calls == ["shell:failing-vpn-connect"]


def test_connect_runs_post_hook_after_ssh_success(monkeypatch):
    """Test post-connect hook runs after a successful ssh session."""
    order: list[str] = []

    def fake_call(cmd, shell=False):
        if shell:
            order.append(f"shell:{cmd}")
            return 0
        order.append("ssh")
        return 0

    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", fake_call)

    server = Server(
        name="h",
        host="h.example",
        username="u",
        post_connect_cmd="umount /mnt",
    )
    rc = connect(server, copy_password=False)

    assert rc == 0
    assert order == ["ssh", "shell:umount /mnt"]


def test_connect_runs_post_hook_even_when_ssh_fails(monkeypatch):
    """Test post hook still runs when the ssh session exits non-zero (cleanup)."""
    calls: list[str] = []

    def fake_call(cmd, shell=False):
        if shell:
            calls.append(f"shell:{cmd}")
            return 0
        calls.append("ssh")
        return 42  # simulate ssh failure

    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", fake_call)

    server = Server(name="h", host="h.example", username="u", post_connect_cmd="cleanup")
    rc = connect(server, copy_password=False)

    # ssh's rc is returned, not post's, but post still ran
    assert rc == 42
    assert calls == ["ssh", "shell:cleanup"]


def test_connect_runs_post_hook_after_jump_resolution_error(monkeypatch):
    """Post hook must still fire if pre succeeded but jump resolution fails.

    Without this, a pre-hook that mounts sshfs or brings up a VPN would leak
    resources whenever the user has a broken jump_host reference — ssh is
    never launched, so there is no natural place to run cleanup otherwise.
    """
    calls: list[str] = []

    def fake_call(cmd, shell=False):
        if shell:
            calls.append(f"shell:{cmd}")
            return 0
        calls.append("ssh")
        return 0

    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", fake_call)

    # jump_host="ghost" has no matching server => resolve_jump_chain raises
    target = Server(
        name="target",
        host="t.example",
        username="u",
        jump_host="ghost",
        pre_connect_cmd="mount-sshfs",
        post_connect_cmd="umount-sshfs",
    )
    rc = connect(target, copy_password=False, all_servers=[target])

    assert rc == 1
    # Pre ran, then ssh was skipped, then post still ran as cleanup
    assert calls == ["shell:mount-sshfs", "shell:umount-sshfs"]


def test_connect_emits_set_env_for_each_environment_pair(monkeypatch):
    """Test server.environment yields one `-o SetEnv=K=V` per pair, in order."""
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(
        name="e",
        host="e.example",
        username="u",
        environment={"LANG": "en_US.UTF-8", "DEPLOY_ENV": "prod"},
    )
    connect(server, copy_password=False)

    cmd = commands[0]
    assert "SetEnv=LANG=en_US.UTF-8" in cmd
    assert "SetEnv=DEPLOY_ENV=prod" in cmd
    # Both emitted as separate -o options
    set_env_count = sum(1 for s in cmd if s.startswith("SetEnv="))
    assert set_env_count == 2


def test_connect_adds_x11_flag_when_x11_forwarding_enabled(monkeypatch):
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(name="gui", host="gui.example", username="u", x11_forwarding=True)
    connect(server, copy_password=False)

    assert "-X" in commands[0]


def test_connect_omits_x11_flag_when_disabled(monkeypatch):
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(name="cli", host="cli.example", username="u")
    connect(server, copy_password=False)

    assert "-X" not in commands[0]


def test_connect_without_forwards_does_not_emit_forward_flags(monkeypatch):
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_ssh", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(name="app", host="app.example", username="deploy")
    connect(server, copy_password=False)

    cmd = commands[0]
    assert "-L" not in cmd
    assert "-R" not in cmd
    assert "-D" not in cmd


# ---------------------------------------------------------------------------
# sftp_session
# ---------------------------------------------------------------------------


def test_has_sftp_when_present(monkeypatch):
    """sftp binary resolvable on PATH."""
    monkeypatch.setattr("app.ssh.shutil.which", lambda _: "/usr/bin/sftp")
    assert has_sftp() is True


def test_has_sftp_when_absent(monkeypatch):
    """sftp binary missing returns False (triggers rc=127 in sftp_session)."""
    monkeypatch.setattr("app.ssh.shutil.which", lambda _: None)
    assert has_sftp() is False


def test_sftp_session_no_client_returns_127(monkeypatch):
    """No sftp on PATH -> rc=127, same exit-code convention as ssh client missing."""
    monkeypatch.setattr("app.ssh.has_sftp", lambda: False)
    monkeypatch.setattr("app.ssh.console.print", lambda _: None)

    rc = sftp_session(Server(name="s", host="h", username="u"), copy_password=False)
    assert rc == 127


def test_sftp_session_uses_uppercase_P_for_port(monkeypatch):
    """sftp(1) uses -P (uppercase); ssh(1) uses -p — the easy-to-miss difference."""
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_sftp", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(name="prod", host="prod.example", username="deploy", port=2222)
    rc = sftp_session(server, copy_password=False)

    assert rc == 0
    cmd = commands[0]
    assert cmd[0] == "sftp"
    assert "-P" in cmd
    assert "2222" in cmd
    # Never emit lowercase -p; that would silently fall back to sftp's default port
    assert "-p" not in cmd


def test_sftp_session_omits_connection_only_flags(monkeypatch):
    """Forwards / env / x11 are connection-time features; sftp must not emit them."""
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_sftp", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    server = Server(
        name="prod",
        host="prod.example",
        username="deploy",
        forwards=[Forward(type="local", local_port=5432, remote_host="db", remote_port=5432)],
        environment={"LANG": "en_US.UTF-8"},
        x11_forwarding=True,
    )
    sftp_session(server, copy_password=False)

    cmd = commands[0]
    assert "-L" not in cmd
    assert "-R" not in cmd
    assert "-D" not in cmd
    assert "-X" not in cmd
    assert not any("SetEnv=" in part for part in cmd)


def test_sftp_session_forwards_jump_chain(monkeypatch):
    """ProxyJump passes through identically to connect()."""
    commands: list[list[str]] = []
    monkeypatch.setattr("app.ssh.has_sftp", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: commands.append(command) or 0)

    bastion = Server(name="bastion", host="b.example", username="ops", port=2222)
    target = Server(name="target", host="t.example", username="u", jump_host="bastion")

    rc = sftp_session(target, copy_password=False, all_servers=[bastion, target])

    assert rc == 0
    cmd = commands[0]
    j_index = cmd.index("-J")
    assert cmd[j_index + 1] == "ops@b.example:2222"
    assert cmd[-1] == "u@t.example"


def test_sftp_session_runs_pre_and_post_hooks(monkeypatch):
    """Pre runs before sftp; post runs after, same envelope as connect()."""
    order: list[str] = []

    def fake_call(cmd, shell=False):
        if shell:
            order.append(f"shell:{cmd}")
            return 0
        order.append(f"sftp:{cmd[0]}")
        return 0

    monkeypatch.setattr("app.ssh.has_sftp", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", fake_call)

    server = Server(
        name="h",
        host="h.example",
        username="u",
        pre_connect_cmd="mount-sshfs",
        post_connect_cmd="umount-sshfs",
    )
    rc = sftp_session(server, copy_password=False)

    assert rc == 0
    assert order == ["shell:mount-sshfs", "sftp:sftp", "shell:umount-sshfs"]


def test_sftp_session_aborts_when_pre_hook_fails(monkeypatch):
    """Pre failure -> exit early with pre's rc, post does not run, sftp never starts."""
    calls: list[str] = []

    def fake_call(cmd, shell=False):
        if shell:
            calls.append(f"shell:{cmd}")
            return 2
        calls.append("sftp")
        return 0

    monkeypatch.setattr("app.ssh.has_sftp", lambda: True)
    monkeypatch.setattr("app.ssh.subprocess.call", fake_call)

    server = Server(
        name="h",
        host="h.example",
        username="u",
        pre_connect_cmd="failing-vpn",
        post_connect_cmd="should-not-run",
    )
    rc = sftp_session(server, copy_password=False)

    assert rc == 2
    assert calls == ["shell:failing-vpn"]


def test_sftp_session_copies_password_to_clipboard(monkeypatch):
    """Password clipboard path mirrors connect() — same UX before the prompt."""
    copied: list[str] = []
    monkeypatch.setattr("app.ssh.has_sftp", lambda: True)
    monkeypatch.setattr("app.ssh.pyperclip.copy", lambda pw: copied.append(pw))
    monkeypatch.setattr("app.ssh.subprocess.call", lambda command: 0)

    server = Server(name="h", host="h.example", username="u", password="s3cret")
    sftp_session(server)

    assert copied == ["s3cret"]
