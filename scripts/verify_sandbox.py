"""Run on a machine with Docker BEFORE enabling code execution:
    docker pull python:3.12-slim
    python scripts/verify_sandbox.py
Probes the real container. Passing these probes is necessary, not a proof
that the sandbox is secure against every attack."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.sandbox import run_code_docker  # noqa: E402

os.environ["SCA_PROBE_SECRET"] = "probe-secret"
db = str(ROOT / "database" / "career_advisor.db")
PROBES = [
    ("normal program runs", "print(input())", "ok", "hello"),
    ("host environment hidden", "import os;print(os.environ.get('SCA_PROBE_SECRET'))", "ok", "None"),
    ("database and project absent",
     f"import os;print(any(map(os.path.exists, [{db!r}, {str(ROOT)!r}])))", "ok", "False"),
    ("no network", "import _socket\ns=_socket.socket()\ns.settimeout(2)\ns.connect(('1.1.1.1',53))", "crash", ""),
    ("read-only filesystem", "open('/work/x','w')", "crash", ""),
    ("not root", "import os;print(os.getuid())", "ok", "65534"),
    ("no capabilities", "print([l.split()[1] for l in open('/proc/self/status') if l.startswith('CapEff')][0].strip('0') or 'none')", "ok", "none"),
    ("timeout enforced", "while True: pass", "timeout", ""),
    ("output capped", "import sys\nwhile True: sys.__stdout__.write('x'*4096)", "output_too_large", None),
    ("memory capped", "x=b'x'*(512*1024*1024);print('allocated')", "crash", ""),
]
failed = 0
for name, code, status, out in PROBES:
    try:
        res = run_code_docker(code, stdin_data="hello\n", timeout_s=10)
        ok = res["status"] == status and (out is None or res["stdout"].strip() == out)
        info = f"status={res['status']}"
    except ValueError as exc:
        ok, info = False, str(exc)
    failed += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}  ({info})")
print("ALL PASSED" if not failed else f"{failed} FAILED - do NOT enable code execution")
sys.exit(1 if failed else 0)
