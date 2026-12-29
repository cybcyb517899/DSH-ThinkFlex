"""Subprocess isolation for autonomy experiments (audit P1-2).

Experiments used to run as an in-process callable with ``read_only`` as a
self-declared label: no sandbox, no hard timeout, nothing verifiable.  This
module runs them in a child process instead:

- callable runners run in a forked child (closures keep working);
- command specs run via ``Popen`` with the payload as JSON on stdin and
  JSON expected on stdout;
- the child gets an isolated temporary working directory (also its
  ``HOME``/``TMPDIR``), a cleaned environment (no inherited secrets), CPU /
  file-size / fd rlimits where the platform supports them, and a hard
  wall-clock timeout after which the whole process group is killed;
- a ``sys.addaudithook`` write guard blocks file writes outside the
  sandbox directory (and subprocess spawning / network connects unless the
  spec explicitly allows network), recording every blocked attempt;
- output is size-capped in the child and again in the parent.

Honest boundaries: this is process isolation plus an audit-hook guard, not
an OS sandbox.  A determined native-code payload could bypass audit hooks,
reads outside the sandbox are not blocked, and there is no memory rlimit
(it breaks too many runtimes).  ``read_only_verified`` is therefore derived
by the host from what actually ran: subprocess + active write guard.  When
no subprocess mechanism is available the caller must fail safe or
explicitly opt into unisolated execution -- never silently pretend.
"""
from __future__ import annotations

import json
import os
import select
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

# Environment variables allowed through to the child.  Everything else
# (API keys, tokens, host paths) is dropped.
_ENV_ALLOWLIST = ("PATH", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "TZ",
                  "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT")

_GUARD_MARKER = ".guard_active"
_ATTEMPTS_FILE = ".write_attempts.jsonl"


@dataclass
class IsolationOutcome:
    success: bool
    output: dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    isolation: str = "unavailable"  # subprocess_fork|subprocess_command|none|unavailable
    read_only_verified: bool = False
    write_attempts: list[str] = field(default_factory=list)
    output_truncated: bool = False
    timed_out: bool = False
    exit_code: Optional[int] = None


def fork_available() -> bool:
    return hasattr(os, "fork")


def _package_parent() -> str:
    # .../dsh_neuron/autonomy/isolation.py -> parent of dsh_neuron, so
    # `python -m dsh_neuron...` works from the sandbox cwd (also correct
    # for the embedded copy under dsh_plugin/python/).
    return str(Path(__file__).resolve().parents[2])


def _clean_env(sandbox: str) -> dict[str, str]:
    env = {k: os.environ[k] for k in _ENV_ALLOWLIST if k in os.environ}
    env.update({
        "HOME": sandbox,
        "TMPDIR": sandbox,
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "THINKFLEX_SANDBOX_DIR": sandbox,
        "PYTHONPATH": os.pathsep.join([sandbox, _package_parent()]),
    })
    return env


# ---------------------------------------------------------------- write guard
def install_write_guard(sandbox: str, *, allow_network: bool = False,
                        attempts: Optional[list] = None) -> None:
    """Install an audit hook blocking writes outside ``sandbox``.

    Blocked attempts are appended to ``attempts`` (in-process list) and/or
    to a jsonl file inside the sandbox (for command children).  Audit hooks
    cannot be removed once installed, which is what makes this a guard
    rather than a suggestion -- within the boundary stated in the module
    docstring.
    """
    root = os.path.realpath(sandbox)
    attempts_path = os.path.join(root, _ATTEMPTS_FILE)
    state = {"recording": False}

    def record(kind: str, target: Any) -> None:
        entry = f"{kind}: {target}"
        if attempts is not None:
            attempts.append(entry)
        if state["recording"]:
            return
        state["recording"] = True
        try:
            fd = os.open(attempts_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, (json.dumps(entry) + "\n").encode())
            finally:
                os.close(fd)
        except OSError:
            pass
        finally:
            state["recording"] = False

    def inside(path: Any) -> bool:
        if path is None:
            return True  # fd-based open, no path to judge
        try:
            resolved = os.path.realpath(os.fsdecode(path))
        except (TypeError, ValueError):
            return False
        return (resolved == root or resolved.startswith(root + os.sep)
                or resolved == "/dev/null")

    write_flags = (getattr(os, "O_WRONLY", 0) | getattr(os, "O_RDWR", 0)
                   | getattr(os, "O_CREAT", 0) | getattr(os, "O_TRUNC", 0)
                   | getattr(os, "O_APPEND", 0))

    def hook(event: str, args: tuple) -> None:
        if state["recording"]:
            return
        if event == "open":
            path, mode, flags = (list(args) + [None, None, 0])[:3]
            is_write = bool(flags and flags & write_flags) or (
                isinstance(mode, str) and any(c in mode for c in "wax+"))
            if is_write and not inside(path):
                record("write", path)
                raise PermissionError(
                    f"experiment write outside sandbox blocked: {path}")
        elif event in ("os.remove", "os.unlink", "os.rmdir", "os.mkdir",
                       "os.chmod", "os.chown", "os.truncate", "os.utime",
                       "os.link", "os.symlink"):
            if args and not inside(args[0]):
                record(event, args[0])
                raise PermissionError(
                    f"experiment {event} outside sandbox blocked: {args[0]}")
        elif event in ("os.rename", "os.replace"):
            for target in args[:2]:
                if not inside(target):
                    record(event, target)
                    raise PermissionError(
                        f"experiment {event} outside sandbox blocked: {target}")
        elif event in ("subprocess.Popen", "os.system", "os.exec",
                       "os.posix_spawn", "os.fork", "os.forkpty"):
            record("spawn", event)
            raise PermissionError("experiment subprocess spawning blocked")
        elif event == "socket.connect" and not allow_network:
            record("network", args[1] if len(args) > 1 else event)
            raise PermissionError("experiment network access blocked")

    sys.addaudithook(hook)
    try:
        Path(root, _GUARD_MARKER).write_text("1")
    except OSError:
        pass


def install_write_guard_from_env() -> None:
    """Entry point for the sitecustomize shim in command children."""
    sandbox = os.environ.get("THINKFLEX_SANDBOX_DIR")
    if sandbox:
        install_write_guard(
            sandbox,
            allow_network=os.environ.get("THINKFLEX_ALLOW_NETWORK") == "1")


def _read_attempts(sandbox: str) -> list[str]:
    path = Path(sandbox, _ATTEMPTS_FILE)
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(str(json.loads(line)))
        except ValueError:
            out.append(line)
    return out


def _apply_rlimits(timeout: float) -> None:
    try:
        import resource
    except ImportError:
        return
    limits = [
        ("RLIMIT_CPU", max(1, int(timeout) + 2)),
        ("RLIMIT_FSIZE", 16 * 1024 * 1024),
        ("RLIMIT_NOFILE", 256),
        ("RLIMIT_CORE", 0),
    ]
    for name, value in limits:
        kind = getattr(resource, name, None)
        if kind is None:
            continue
        try:
            _, hard = resource.getrlimit(kind)
            resource.setrlimit(kind, (value, hard))
        except (ValueError, OSError):
            pass


def _cap_envelope(output: Any, max_output_bytes: int) -> tuple[bytes, bool]:
    """Serialize output, replacing oversize payloads with a preview."""
    raw = json.dumps(output, default=str).encode()
    if len(raw) <= max_output_bytes:
        return raw, False
    preview = raw[: max(0, max_output_bytes // 2)].decode("utf-8", "replace")
    capped = json.dumps(
        {"__truncated__": True, "preview": preview}).encode()
    return capped, True


def _parse_output(raw: bytes) -> tuple[dict[str, Any], bool]:
    if not raw.strip():
        return {}, False
    try:
        parsed = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return {"stdout": raw.decode("utf-8", "replace")[:4096]}, False
    if isinstance(parsed, dict):
        return parsed, bool(parsed.pop("__truncated__", False))
    return {"value": parsed}, False


# ------------------------------------------------------------------ fork mode
def run_callable_isolated(
    runner: Callable[[dict[str, Any]], Any],
    payload: dict[str, Any],
    *,
    timeout: float,
    max_output_bytes: int,
    allow_network: bool = False,
) -> IsolationOutcome:
    if not fork_available():
        return IsolationOutcome(
            success=False, isolation="unavailable",
            error="isolation unavailable: os.fork not available on this platform")
    sandbox = tempfile.mkdtemp(prefix="thinkflex-exp-")
    read_fd, write_fd = os.pipe()
    try:
        pid = os.fork()
    except OSError as exc:
        os.close(read_fd)
        os.close(write_fd)
        _cleanup(sandbox)
        return IsolationOutcome(
            success=False, isolation="unavailable",
            error=f"isolation unavailable: fork failed: {exc}")
    if pid == 0:  # child: never returns
        try:
            os.close(read_fd)
            _child_setup(sandbox, timeout, allow_network)
            attempts: list[str] = []
            install_write_guard(sandbox, allow_network=allow_network,
                                attempts=attempts)
            try:
                raw = runner(dict(payload))
                output = raw if isinstance(raw, dict) else {"value": raw}
                envelope = {"ok": True, "output": output, "attempts": attempts}
            except BaseException as exc:  # report, don't crash the parent
                envelope = {"ok": False,
                            "error": f"{type(exc).__name__}: {exc}",
                            "attempts": attempts}
            data, truncated = _cap_envelope(envelope, max_output_bytes)
            if truncated:
                # Keep the envelope shape so the parent can still parse it.
                data = json.dumps({
                    "ok": envelope["ok"], "error": envelope.get("error"),
                    "output": {"__truncated__": True,
                               "preview": data[: max_output_bytes // 2]
                               .decode("utf-8", "replace")},
                    "attempts": attempts,
                }).encode()
            view = memoryview(data)
            while view:
                view = view[os.write(write_fd, view):]
        except BaseException:
            pass
        finally:
            os._exit(0)
    os.close(write_fd)
    raw, timed_out = _read_capped(read_fd, timeout, max_output_bytes, pid)
    os.close(read_fd)
    exit_code = _reap(pid, timed_out)
    attempts = _read_attempts(sandbox)
    guard_active = Path(sandbox, _GUARD_MARKER).exists()
    _cleanup(sandbox)
    if timed_out:
        return IsolationOutcome(
            success=False, isolation="subprocess_fork",
            read_only_verified=guard_active, write_attempts=attempts,
            timed_out=True, exit_code=exit_code,
            error=f"experiment timed out after {timeout:.1f}s and was killed")
    if not raw:
        return IsolationOutcome(
            success=False, isolation="subprocess_fork",
            read_only_verified=guard_active, write_attempts=attempts,
            exit_code=exit_code,
            error=f"experiment child exited without output (exit {exit_code})")
    try:
        envelope = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return IsolationOutcome(
            success=False, isolation="subprocess_fork",
            read_only_verified=guard_active, write_attempts=attempts,
            exit_code=exit_code, error="experiment child returned invalid output")
    output = envelope.get("output") or {}
    truncated = bool(output.pop("__truncated__", False)) if isinstance(output, dict) else False
    merged = list(dict.fromkeys(attempts + list(envelope.get("attempts") or [])))
    return IsolationOutcome(
        success=bool(envelope.get("ok")), output=output,
        error=envelope.get("error"), isolation="subprocess_fork",
        read_only_verified=guard_active, write_attempts=merged,
        output_truncated=truncated, exit_code=exit_code)


def _child_setup(sandbox: str, timeout: float, allow_network: bool) -> None:
    try:
        os.setsid()
    except OSError:
        pass
    os.chdir(sandbox)
    env = _clean_env(sandbox)
    if allow_network:
        env["THINKFLEX_ALLOW_NETWORK"] = "1"
    os.environ.clear()
    os.environ.update(env)
    sys.dont_write_bytecode = True
    _apply_rlimits(timeout)
    # Detach stdio so experiment prints cannot corrupt the host's streams.
    devnull = os.open("/dev/null", os.O_RDWR)
    os.dup2(devnull, 0)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)


def _read_capped(fd: int, timeout: float, cap: int,
                 pid: int) -> tuple[bytes, bool]:
    deadline = time.monotonic() + timeout
    chunks: list[bytes] = []
    total = 0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            _kill_group(pid)
            return b"".join(chunks), True
        ready, _, _ = select.select([fd], [], [], min(remaining, 0.2))
        if not ready:
            continue
        chunk = os.read(fd, 65536)
        if not chunk:
            return b"".join(chunks), False
        if total < cap:
            chunks.append(chunk[: cap - total])
        total += len(chunk)


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _reap(pid: int, timed_out: bool) -> Optional[int]:
    try:
        _, status = os.waitpid(pid, 0)
    except ChildProcessError:
        return None
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    if os.WIFSIGNALED(status):
        return -os.WTERMSIG(status)
    return None


# --------------------------------------------------------------- command mode
def run_command_isolated(
    command: list[str],
    payload: dict[str, Any],
    *,
    timeout: float,
    max_output_bytes: int,
    allow_network: bool = False,
) -> IsolationOutcome:
    sandbox = tempfile.mkdtemp(prefix="thinkflex-exp-")
    # sitecustomize shim: Python children get the same write guard.
    Path(sandbox, "sitecustomize.py").write_text(
        "try:\n"
        "    from dsh_neuron.autonomy.isolation import "
        "install_write_guard_from_env\n"
        "    install_write_guard_from_env()\n"
        "except Exception:\n"
        "    pass\n")
    env = _clean_env(sandbox)
    if allow_network:
        env["THINKFLEX_ALLOW_NETWORK"] = "1"
    try:
        proc = subprocess.Popen(
            command, cwd=sandbox, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True,
            preexec_fn=(lambda: _apply_rlimits(timeout))
            if hasattr(os, "fork") else None,
        )
    except OSError as exc:
        _cleanup(sandbox)
        return IsolationOutcome(
            success=False, isolation="unavailable",
            error=f"isolation unavailable: cannot spawn experiment: {exc}")
    stdin_data = json.dumps(payload, default=str).encode()
    stdout, stderr, timed_out, truncated = _communicate_capped(
        proc, stdin_data, timeout, max_output_bytes)
    attempts = _read_attempts(sandbox)
    guard_active = Path(sandbox, _GUARD_MARKER).exists()
    _cleanup(sandbox)
    if timed_out:
        return IsolationOutcome(
            success=False, isolation="subprocess_command",
            read_only_verified=guard_active, write_attempts=attempts,
            output_truncated=truncated, timed_out=True,
            exit_code=proc.returncode,
            error=f"experiment timed out after {timeout:.1f}s and was killed")
    output, parse_truncated = _parse_output(stdout)
    truncated = truncated or parse_truncated
    if proc.returncode != 0:
        tail = stderr.decode("utf-8", "replace").strip()[-500:]
        return IsolationOutcome(
            success=False, output=output, isolation="subprocess_command",
            read_only_verified=guard_active, write_attempts=attempts,
            output_truncated=truncated, exit_code=proc.returncode,
            error=f"experiment exited {proc.returncode}"
                  + (f": {tail}" if tail else ""))
    return IsolationOutcome(
        success=True, output=output, isolation="subprocess_command",
        read_only_verified=guard_active, write_attempts=attempts,
        output_truncated=truncated, exit_code=proc.returncode)


def _communicate_capped(proc: subprocess.Popen, stdin_data: bytes,
                        timeout: float, cap: int) -> tuple[bytes, bytes, bool, bool]:
    deadline = time.monotonic() + timeout
    buffers: dict[int, bytearray] = {proc.stdout.fileno(): bytearray(),
                                     proc.stderr.fileno(): bytearray()}
    truncated = False
    try:
        proc.stdin.write(stdin_data)
        proc.stdin.close()
    except (BrokenPipeError, OSError):
        pass
    fds = list(buffers)
    while fds:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            _kill_group(proc.pid)
            proc.wait()
            return (bytes(buffers[proc.stdout.fileno()]),
                    bytes(buffers[proc.stderr.fileno()]), True, truncated)
        ready, _, _ = select.select(fds, [], [], min(remaining, 0.2))
        for fd in ready:
            chunk = os.read(fd, 65536)
            if not chunk:
                fds.remove(fd)
                continue
            buf = buffers[fd]
            if len(buf) < cap:
                buf.extend(chunk[: cap - len(buf)])
                if len(chunk) > cap - len(buf):
                    truncated = True
            else:
                truncated = True
    proc.wait()
    return (bytes(buffers[proc.stdout.fileno()]),
            bytes(buffers[proc.stderr.fileno()]), False, truncated)


def _cleanup(sandbox: str) -> None:
    import shutil
    shutil.rmtree(sandbox, ignore_errors=True)
