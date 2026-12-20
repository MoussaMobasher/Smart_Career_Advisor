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

Intended use: trusted academic assessment of honest students, not hostile
multi-tenant execution.
"""
import subprocess
import sys
import tempfile
import time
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
