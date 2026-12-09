"""LOCKED. Host-side launcher for the CPU-only, network-free sandbox. No agent may edit this file.

Every piece of agent-written code runs through `run()`:
    docker run --rm --network none --cpus 2 --memory 4g --pids-limit 100 --read-only
               --cap-drop ALL --security-opt no-new-privileges --tmpfs /tmp
               (bind mounts given by the caller, data read-only) rsi-sandbox:latest <command>
A host-side timer kills the container at the timeout.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

IMAGE = "rsi-sandbox:latest"
DOCKERFILE_DIR = Path(__file__).resolve().parent.parent / "sandbox"
CPUS = "2"
MEMORY = "4g"
PIDS = "100"
DEFAULT_TIMEOUT_S = 600
MAX_LOG_BYTES = 200_000
MAX_JSON_BYTES = 20_000_000


@dataclass
class Result:
    exit_code: int | None
    timed_out: bool
    seconds: float
    log: str

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


def docker() -> str | None:
    return shutil.which("docker")


def available() -> dict:
    """{'docker': bool, 'engine': bool, 'image': bool}"""
    d = docker()
    if not d:
        return {"docker": False, "engine": False, "image": False}
    try:
        eng = subprocess.run([d, "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True,
                             timeout=15).returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        eng = False
    img = eng and subprocess.run([d, "image", "inspect", IMAGE], capture_output=True, timeout=15).returncode == 0
    return {"docker": True, "engine": eng, "image": img}


def build(timeout: int = 1800) -> Result:
    t0 = time.time()
    p = subprocess.run([docker(), "build", "-t", IMAGE, str(DOCKERFILE_DIR)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return Result(p.returncode, False, time.time() - t0, (p.stdout + p.stderr)[-MAX_LOG_BYTES:])


def run(command: list[str], mounts: list[tuple[Path, str, bool]], timeout: int = DEFAULT_TIMEOUT_S,
        workdir: str = "/work", label: str | None = None) -> Result:
    """Run `command` in a fresh, capped, network-free container.

    mounts: (host_path, container_path, writable). Everything not listed is invisible to the code.
    label: tag in the container name (e.g. the run id), so the dashboard can show its CPU/memory.
    """
    tag = re.sub(r"[^a-zA-Z0-9_.-]", "", label or "")[:60]
    name = f"rsi-{tag + '-' if tag else ''}{uuid.uuid4().hex[:6]}"
    args = [docker(), "run", "--rm", "--name", name,
            "--network", "none", "--cpus", CPUS, "--memory", MEMORY, "--memory-swap", MEMORY,
            "--pids-limit", PIDS, "--read-only", "--tmpfs", "/tmp:rw,size=512m",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "-w", workdir]
    for host, cont, writable in mounts:
        Path(host).mkdir(parents=True, exist_ok=True) if writable else None
        args += ["--mount", f"type=bind,src={Path(host).resolve()},dst={cont}{'' if writable else ',readonly'}"]
    args += [IMAGE, *command]
    t0 = time.time()
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace")
    try:
        out, _ = proc.communicate(timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        subprocess.run([docker(), "kill", name], capture_output=True)
        out, _ = proc.communicate()
        timed_out = True
    return Result(proc.returncode, timed_out, round(time.time() - t0, 2), (out or "")[-MAX_LOG_BYTES:])


def read_json(path: Path) -> dict | None:
    """Parse a JSON file an agent's code produced, with a size cap. Never unpickle anything."""
    p = Path(path)
    if not p.is_file() or p.stat().st_size > MAX_JSON_BYTES:
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


def stats() -> list[dict]:
    """Live CPU/memory of running sandbox containers: [{name, cpu, mem}] (empty if none or docker is down)."""
    d = docker()
    if not d:
        return []
    try:
        p = subprocess.run([d, "stats", "--no-stream", "--format", "{{json .}}"], capture_output=True, text=True,
                           timeout=10, encoding="utf-8", errors="replace")
    except (subprocess.TimeoutExpired, OSError):
        return []
    out = []
    for line in p.stdout.splitlines():
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if str(j.get("Name", "")).startswith("rsi-"):
            out.append({"name": j["Name"], "cpu": j.get("CPUPerc"), "mem": j.get("MemUsage")})
    return out
