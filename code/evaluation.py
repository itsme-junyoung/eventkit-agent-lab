"""Fixed tests execute outside model-visible files; final evaluation uses a clean copy."""
from pathlib import Path
import difflib
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import time
from tasks import ROOT, allowed_source, source_hash


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _run_fixed(task_id, workspace, level, timeout):
    test = ROOT / "fixed_tests" / f"{level}_{task_id}.py"
    before = source_hash(workspace)
    started = time.monotonic()
    cmd = [sys.executable, "-I", "-B", str(test), str(Path(workspace).resolve())]
    result = {
        "level": level,
        "command": shlex.join(cmd),
        "source_hash_before": before,
        "test_hash": file_hash(test),
    }
    try:
        for cache in (Path(workspace) / "eventkit").rglob("__pycache__"):
            shutil.rmtree(cache)
        process = subprocess.run(
            cmd,
            cwd=workspace, capture_output=True, text=True, timeout=max(0.01, timeout),
            env={key: os.environ[key] for key in
                 ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL") if key in os.environ})
        result.update(returncode=process.returncode, output=(process.stdout + process.stderr)[-12000:])
    except subprocess.TimeoutExpired:
        result.update(returncode=None, output="Test timeout", timed_out=True)
    except OSError as exc:
        result.update(returncode=None, output=f"{type(exc).__name__}: {exc}")
    after = source_hash(workspace)
    result.update(source_hash_after=after, elapsed_seconds=time.monotonic() - started)
    result["passed"] = result["returncode"] == 0 and before == after
    return result


def run_development_tests(task_id, workspace, timeout=20):
    """Use the fixed public suite, never a model-modified test file."""
    return _run_fixed(task_id, workspace, "public", timeout)


def evaluate_artifact(task_id, workspace, outdir, timeout=20):
    """Apply the allowed file to a clean baseline; require public AND heldout PASS."""
    started = time.monotonic()
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=False)
    shutil.copytree(ROOT / "baseline/eventkit", outdir / "eventkit")
    relative = allowed_source(task_id)
    candidate = Path(workspace) / relative
    if candidate.is_symlink() or not candidate.resolve().is_relative_to(Path(workspace).resolve()):
        raise ValueError("Candidate must be a regular source file within the workspace")
    shutil.copyfile(candidate, outdir / relative)
    baseline = (ROOT / "baseline" / relative).read_text(encoding="utf-8")
    final = (outdir / relative).read_text(encoding="utf-8")
    diff = difflib.unified_diff(baseline.splitlines(True), final.splitlines(True),
                                fromfile="baseline/" + relative, tofile="artifact/" + relative)
    (outdir / "patch.diff").write_text("".join(diff), encoding="utf-8")
    public = _run_fixed(task_id, outdir, "public", timeout)
    heldout = _run_fixed(task_id, outdir, "heldout", timeout)
    same_source = public["source_hash_after"] == heldout["source_hash_before"]
    return dict(passed=public["passed"] and heldout["passed"] and same_source, public=public, heldout=heldout,
                source_hash_before=public["source_hash_before"], source_hash_after=heldout["source_hash_after"],
                test_hashes={"public": public["test_hash"], "heldout": heldout["test_hash"]},
                elapsed_seconds=time.monotonic() - started)
