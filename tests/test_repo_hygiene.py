import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_no_crlf_in_tracked_text_files():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
    files = [f for f in out.stdout.splitlines() if f and not f.endswith(".png")]
    bad = [f for f in files if b"\r\n" in (ROOT / f).read_bytes()]
    assert bad == []
