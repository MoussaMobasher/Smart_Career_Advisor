"""Phase P5: isolated execution sandbox for coding/debug questions.

What this sandbox DOES (and tests prove):
  * separate OS process per run (crashes never touch the server)
  * isolated interpreter flags: -I (ignores PYTHON* env, user site-packages)
  * wall-clock timeout with process kill
  * in-process output budget (harness exits with code 120 when exceeded,
    so an infinite print loop dies fast instead of eating RAM)
  * best-effort blocking of network and process spawning (socket/subprocess/os
    patched in the harness before student code runs)

Honest limitations (documented, NOT oversold - see docs/research/SOURCES.md):
  * This is NOT a security boundary against adversarial code. Patches are
    bypassable (e.g. clearing sys.modules and re-importing); ctypes can reach
    OS APIs directly; student code may read files by absolute path.
  * No memory cap on Windows (Job Objects = future work): a deliberate memory
    bomb is limited only by the wall-clock timeout.
  * Files written by student code live in a per-run temp dir that is deleted
    afterwards.

Intended use of run_code (local process): TRUSTED code only, e.g. reference
solutions an admin checks. Student code goes through run_code_docker.

Student code: run_code_docker + student_code_runner, OFF unless
SCA_CODE_EXECUTION=docker. Its isolation has NOT yet been verified on a real
Docker engine: run scripts/verify_sandbox.py before enabling it for others.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

# Harness convention: student program hits the output budget -> SystemExit(120)
OUTPUT_CAP_EXIT_CODE = 120

HARNESS_TEMPLATE = '''# SCA assessment sandbox harness (generated per run - do not edit)
import sys as _sca_sys
import pathlib as _sca_pathlib

class _ScaCapped:
    """stdout/stderr wrapper that aborts the program past the output budget."""
    def __init__(self, stream, limit):
        self._stream = stream
        self._left = limit
    def write(self, text):
        n = len(text)
        if n > self._left:
            raise SystemExit(120)
        self._left -= n
        return self._stream.write(text)
    def flush(self):
        return self._stream.flush()
    def writelines(self, lines):
        for line in lines:
            self.write(line)
    def __getattr__(self, name):
        return getattr(self._stream, name)

_sca_sys.stdout = _ScaCapped(_sca_sys.stdout, @@LIMIT@@)
_sca_sys.stderr = _ScaCapped(_sca_sys.stderr, @@LIMIT@@)

# best-effort restrictions (NOT an adversarial security boundary - see module docs)
import socket as _sca_socket
import subprocess as _sca_subprocess
import os as _sca_os

def _sca_blocked(*_args, **_kwargs):
    raise OSError("blocked in the assessment sandbox (network/process spawning disabled)")

_sca_socket.socket = _sca_blocked
_sca_socket.create_connection = _sca_blocked
_sca_socket.getaddrinfo = _sca_blocked
_sca_subprocess.Popen = _sca_blocked
_sca_os.system = _sca_blocked
_sca_os.popen = _sca_blocked

# run the student program in its own namespace (compile() keeps future imports
# in the student's own compilation unit working)
_student = _sca_pathlib.Path(__file__).with_name("student.py")
_src = _student.read_text(encoding="utf-8")
exec(compile(_src, "student.py", "exec"),
     {"__name__": "__main__", "__file__": str(_student)})
'''


def _minimal_env():
    """Keep secrets out of the child's environment. This is NOT isolation:
    a local process can still read any file the app user can read."""
    keep = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG")
    return {k: os.environ[k] for k in keep if k in os.environ}


def run_code(code, stdin_data="", timeout_s=3.0, max_output_bytes=65536):
    """Execute student code in the sandbox.

    Returns a dict:
      status: 'ok' | 'timeout' | 'crash' | 'output_too_large'
      stdout, stderr: decoded output (best effort)
      returncode: process exit code (None on timeout)
      duration_ms: wall-clock time
    """
    if not isinstance(code, str) or not code.strip():
        raise ValueError("empty code")
    timeout_s = float(timeout_s)
    max_output_bytes = int(max_output_bytes)

    with tempfile.TemporaryDirectory(prefix="sca_sbx_") as tmp:
        tdir = Path(tmp)
        harness = HARNESS_TEMPLATE.replace("@@LIMIT@@", str(max_output_bytes))
        (tdir / "harness.py").write_text(harness, encoding="utf-8")
        (tdir / "student.py").write_text(code, encoding="utf-8")

        started = time.perf_counter()
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(tdir / "harness.py")],
                input=(stdin_data or "").encode("utf-8"),
                capture_output=True,
                timeout=timeout_s,
                env=_minimal_env(),
                cwd=str(tdir))
        except subprocess.TimeoutExpired:
            # subprocess.run kills the child before raising
            return {"status": "timeout", "stdout": "", "stderr": "",
                    "returncode": None,
                    "duration_ms": int((time.perf_counter() - started) * 1000)}
        duration_ms = int((time.perf_counter() - started) * 1000)

    stdout = proc.stdout.decode("utf-8", "replace")
    stderr = proc.stderr.decode("utf-8", "replace")
    if proc.returncode == OUTPUT_CAP_EXIT_CODE:
        status = "output_too_large"
    elif proc.returncode == 0:
        status = "ok"
    else:
        status = "crash"
    return {"status": status, "stdout": stdout, "stderr": stderr,
            "returncode": proc.returncode, "duration_ms": duration_ms}


# ------------------------------------------------- student code (Docker only)
DOCKER_IMAGE = "python:3.12-slim"
_STARTED = "@@sca-started@@\n"      # proves the container ran the harness


class SandboxUnavailable(ValueError):
    """Student code cannot run safely. No attempt must be recorded."""


def docker_command(workdir, name, timeout_s, image=DOCKER_IMAGE):
    """The whole isolation policy. Only the per-run directory is mounted
    (read-only): no project files, no database, no host environment."""
    return [
        "docker", "run", "--rm", "-i", "--name", name, "--pull", "never",
        "--network", "none", "--read-only", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges", "--user", "65534:65534",
        "--pids-limit", "64", "--memory", "128m", "--memory-swap", "128m",
        "--cpus", "0.5", "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m",
        "--mount", f"type=bind,source={workdir},target=/work,readonly",
        "--workdir", "/tmp", image,
        "timeout", "-s", "KILL", str(timeout_s),
        "python", "-I", "-B", "/work/harness.py"]


def _bounded_communicate(cmd, data, limit, timeout_s):
    """Run cmd while bounding captured output and closing all pipes."""
    if limit <= 0:
        raise ValueError("limit must be positive")
    if timeout_s <= 0:
        raise ValueError("timeout_s must be positive")

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    buffers = [bytearray(), bytearray()]
    overflow = threading.Event()

    def drain(stream, buf):
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break

                remaining = limit + 1 - len(buf)
                if remaining > 0:
                    buf.extend(chunk[:remaining])

                if len(buf) > limit:
                    overflow.set()
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    break
        except (OSError, ValueError):
            pass

    def feed():
        try:
            proc.stdin.write(data)
            proc.stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass

    threads = [
        threading.Thread(target=drain, args=(proc.stdout, buffers[0]), daemon=True),
        threading.Thread(target=drain, args=(proc.stderr, buffers[1]), daemon=True),
        threading.Thread(target=feed, daemon=True),
    ]

    try:
        for thread in threads:
            thread.start()

        try:
            code = proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            code = None

        for thread in threads:
            thread.join(timeout=5)

        return code, bytes(buffers[0]), bytes(buffers[1]), overflow.is_set()

    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass


def run_code_docker(code, stdin_data="", timeout_s=3.0, max_output_bytes=65536):
    """Same result shape as run_code, executed in a throwaway container."""
    if not isinstance(code, str) or not code.strip():
        raise ValueError("empty code")
    timeout_s, limit = float(timeout_s), int(max_output_bytes)
    name = "sca-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="sca_sbx_") as tmp:
        harness = HARNESS_TEMPLATE.replace("@@LIMIT@@", str(limit))
        harness = (f"import sys\nsys.stderr.write({_STARTED!r})\n"
                   "sys.stderr.flush()\n" + harness)
        for filename, text in (("harness.py", harness), ("student.py", code)):
            path = Path(tmp) / filename
            path.write_text(text, encoding="utf-8")
            os.chmod(path, 0o644)
        os.chmod(tmp, 0o755)            # readable by the unprivileged user
        started = time.perf_counter()
        try:
            rc, out, err, overflow = _bounded_communicate(
                docker_command(tmp, name, timeout_s),
                (stdin_data or "").encode("utf-8"),
                limit * 4 + len(_STARTED), timeout_s + 15)
        except OSError as exc:
            raise SandboxUnavailable("docker could not be started") from exc
        finally:
            # killing the docker CLI does not stop the container
            try:
                subprocess.run(["docker", "rm", "-f", name],
                               capture_output=True, timeout=15)
            except (OSError, subprocess.TimeoutExpired):
                pass
        elapsed = time.perf_counter() - started

    stderr = err.decode("utf-8", "replace").replace("\r\n", "\n")
    ran = stderr.startswith(_STARTED)
    if ran:
        stderr = stderr[len(_STARTED):]
    elif rc != 0 and not overflow:
        raise SandboxUnavailable("the sandbox container did not start")
    if overflow or rc == OUTPUT_CAP_EXIT_CODE:
        status = "output_too_large"
    elif rc is None or (rc == 137 and elapsed >= timeout_s):
        status = "timeout"
    else:
        status = "ok" if rc == 0 else "crash"
    return {"status": status, "stdout": out.decode("utf-8", "replace"),
            "stderr": stderr, "returncode": None if status == "timeout" else rc,
            "duration_ms": int(elapsed * 1000)}


def student_code_runner():
    """run_code_docker if explicitly enabled and the image is present, else None."""
    if os.environ.get("SCA_CODE_EXECUTION", "").strip().lower() != "docker":
        return None
    if not shutil.which("docker"):
        return None
    try:
        found = subprocess.run(["docker", "image", "inspect", DOCKER_IMAGE],
                               capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return None
    return run_code_docker if found else None
