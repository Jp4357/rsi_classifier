"""Release step: every promotion becomes a branch + manifest + pull request on GitHub, and merging is what deploys.

  model promotions (Layer 1)     branch model/mN, registry/models/mN/manifest.json, PR, merged automatically once
                                 the locked gate has passed, then the model goes live
  pipeline changes (Layer 2)     branch pipeline/vN, registry/pipelines/vN/*, PR that WAITS for a human merge;
                                 the pipeline goes live only when the PR is merged (watch_pending polls it)

All git work happens in a private clone (release_repo/, git-ignored), never in the working copy the app runs from,
so switching branches can't change the running code. Uses your own `git` and `gh` logins.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from . import store

ROOT = Path(__file__).resolve().parent.parent
REPO_DIR = ROOT / "release_repo"


class ReleaseError(RuntimeError):
    pass


def enabled() -> bool:
    return store.get("release_mode") == "github" and bool(store.get("release_repo"))


def _run(args: list[str], cwd: Path | None = REPO_DIR, timeout: int = 120) -> str:
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout)
    if p.returncode != 0:
        raise ReleaseError(f"{' '.join(args[:3])}: {(p.stderr or p.stdout).strip()[:400]}")
    return p.stdout.strip()


def _git(*args: str) -> str:
    return _run(["git", *args])


def _gh(*args: str) -> str:
    return _run(["gh", *args, "--repo", store.get("release_repo")])


def ensure_clone() -> None:
    """A clean clone on origin/main."""
    repo = store.get("release_repo")
    if not (REPO_DIR / ".git").is_dir():
        if REPO_DIR.exists():
            shutil.rmtree(REPO_DIR)
        _run(["git", "clone", "-q", f"https://github.com/{repo}.git", str(REPO_DIR)], cwd=ROOT, timeout=300)
    _git("fetch", "-q", "origin")
    _git("checkout", "-q", "-B", "main", "origin/main")
    _git("reset", "-q", "--hard", "origin/main")
    _git("clean", "-qfd")


def open_pr(branch: str, files: dict[str, str], title: str, body: str) -> dict:
    """Branch off main, write the files, commit, push, open a PR. Returns {"number", "url", "branch"}."""
    ensure_clone()
    _git("checkout", "-q", "-B", branch, "origin/main")
    for rel, text in files.items():
        p = REPO_DIR / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    _git("add", "-A")
    _git("commit", "-q", "-m", title)
    _git("push", "-q", "--force", "-u", "origin", branch)
    existing = json.loads(_gh("pr", "list", "--head", branch, "--state", "open", "--json", "number,url"))
    if existing:
        pr = existing[0]
    else:
        (REPO_DIR.parent / ".pr_body.md").write_text(body, encoding="utf-8")
        try:
            _gh("pr", "create", "--base", "main", "--head", branch, "--title", title,
                "--body-file", str(REPO_DIR.parent / ".pr_body.md"))
        finally:
            (REPO_DIR.parent / ".pr_body.md").unlink(missing_ok=True)
        pr = json.loads(_gh("pr", "view", branch, "--json", "number,url"))
    _git("checkout", "-q", "main")
    return {"number": pr["number"], "url": pr["url"], "branch": branch}


def merge(number: int) -> None:
    _gh("pr", "merge", str(number), "--squash", "--delete-branch")


def pr_state(number: int) -> str:
    """OPEN | MERGED | CLOSED"""
    return json.loads(_gh("pr", "view", str(number), "--json", "state"))["state"]


# ------------------------------------------------------------------ what goes in the PRs
def _pct(v) -> str:
    return "—" if v is None else f"{v * 100:.1f}%"


def model_pr(version: str, champion: str, manifest: dict) -> tuple[dict[str, str], str, str]:
    g = manifest
    title = (f"model: {champion} -> {version} (test F1 {_pct(g.get('test_macro_f1_before'))} -> "
             f"{_pct(g.get('test_macro_f1_after'))})")
    rows = [
        ("test macro-F1 (human-labelled rows)", _pct(g.get("test_macro_f1_before")), _pct(g.get("test_macro_f1_after"))),
        ("auto-accept coverage at 95% precision", _pct(g.get("coverage_before")), _pct(g.get("coverage_after"))),
    ]
    body = "\n".join([
        f"Layer 1 run `{g.get('run_id')}` on pipeline `{g.get('pipeline')}` ({g.get('teacher')}).",
        "",
        f"| | {champion} (live) | {version} (candidate) |",
        "|---|---|---|",
        *[f"| {a} | {b} | {c} |" for a, b, c in rows],
        "",
        f"- Qwen labelled rows trained on: **{g.get('teacher_rows_trained')}** (training only, never graded on)",
        f"- canaries (hidden human-labelled rows): **{_pct(g.get('canary_accuracy'))}** agreement",
        f"- teacher effect (same config with vs without Qwen labels): **{g.get('teacher_effect'):+.3f}**"
        if g.get("teacher_effect") is not None else "- teacher effect: n/a",
        f"- promoted for: **{g.get('promoted_for')}**",
        "",
        "The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; "
        "merging is what makes the model live. Model weights stay local; the manifest records how it was made.",
    ])
    files = {f"registry/models/{version}/manifest.json": json.dumps(g, indent=2, default=str) + "\n",
             f"registry/models/{version}/README.md": f"# {title}\n\n{body}\n",
             "registry/models/LIVE.json": json.dumps({"version": version, "previous": champion,
                                                       "run_id": g.get("run_id")}, indent=2) + "\n"}
    return files, title, body


def pipeline_pr(version: str, parent: str, levers: dict, prompt: str, meta: dict, hyp: dict, dec: dict,
                diff: str) -> tuple[dict[str, str], str, str]:
    title = (f"pipeline: {parent} -> {version} (mean bench F1 {dec.get('mean_delta', 0) * 100:+.1f} pts, "
             f"reward {dec.get('reward', 0):+.1f})")
    bench_rows = [f"| B{i + 1} | {d * 100:+.1f} pts |" for i, d in enumerate(dec.get("deltas") or [])]
    body = "\n".join([
        f"Layer 2 generation {meta.get('generation')} (`{meta.get('run_id')}`). Claude proposed one change; the frozen "
        "bench replayed both pipelines and the locked rule (`locked/improve_rule.py`) said keep.",
        "",
        f"**Weakness:** {hyp.get('weakness', '—')}",
        "",
        f"**Change:** {hyp.get('change', '—')}",
        "",
        f"**Expected:** {hyp.get('expected', '—')}",
        "",
        "| bench | F1 change |", "|---|---|", *bench_rows,
        f"| **mean** | **{dec.get('mean_delta', 0) * 100:+.1f} pts** |",
        "",
        f"Decision: {dec.get('reason', '')}",
        "",
        "```diff", diff.strip()[:6000], "```",
        "",
        "**This PR waits for you.** Merge it to make the pipeline live (Layer 1 then runs on it); "
        "close it to reject the change (it is logged and never proposed again).",
    ])
    files = {f"registry/pipelines/{version}/levers.json": json.dumps(levers, indent=2) + "\n",
             f"registry/pipelines/{version}/labeler_prompt.md": prompt,
             f"registry/pipelines/{version}/meta.json": json.dumps(meta, indent=2, default=str) + "\n",
             f"registry/pipelines/{version}/README.md": f"# {title}\n\n{body}\n"}
    return files, title, body
