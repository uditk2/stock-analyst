#!/usr/bin/env python3
"""Install stock-analyst agents/services into an agent-framework workspace.

This installer is intended for setups that use `spawn.py` to run agents.
It copies source-controlled artifacts only (no runs/logs/venv/node_modules).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
from pathlib import Path

DEFAULT_FRAMEWORK_ROOT = Path.home() / "capabilities" / "agent-framework"
AGENTS = ["nse-news-digest", "nse-technical-analyst"]
SERVICE_NAME = "nse-insights-service"
FRAMEWORK_FILES = ["spawn.py", "SYSTEM_CAPABILITIES.md", "orchestrator_client.py", "create_agent.py"]
EXCLUDES_COMMON = {"__pycache__", "runs", "logs", "venv", "session.json", ".DS_Store"}
EXCLUDES_SERVICE = EXCLUDES_COMMON | {"node_modules", "dist"}
EXCLUDES_WEB = {"node_modules"}
DEFAULT_CODEX_MCP_SERVERS = [
    {
        "name": "playwright",
        "command": ["npx", "-y", "@playwright/mcp@latest"],
        "startup_timeout_sec": 180,
    }
]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Install stock-analyst agents/services into agent-framework")
    p.add_argument(
        "--framework-root",
        type=Path,
        default=DEFAULT_FRAMEWORK_ROOT,
        help=f"Target agent-framework root (default: {DEFAULT_FRAMEWORK_ROOT})",
    )
    p.add_argument(
        "--runtime",
        choices=["keep", "claude", "codex"],
        default="keep",
        help="Override agent runtime in agent.json for spawn.py",
    )
    p.add_argument(
        "--agents",
        default=",".join(AGENTS),
        help=f"Comma-separated agents to install (default: {','.join(AGENTS)})",
    )
    p.add_argument(
        "--skip-service",
        action="store_true",
        help="Do not install nse-insights-service",
    )
    p.add_argument("--dry-run", action="store_true", help="Print actions without writing files")
    return p.parse_args()


def which_or_none(binary: str) -> str | None:
    return shutil.which(binary)


def ensure_runtime_binary(runtime: str) -> None:
    if runtime == "keep":
        return
    binary = "claude" if runtime == "claude" else "codex"
    if which_or_none(binary):
        return
    raise RuntimeError(
        f"Runtime '{runtime}' selected but '{binary}' is not installed or not in PATH."
    )


def should_exclude(path: Path, root: Path, excludes: set[str]) -> bool:
    rel_parts = path.relative_to(root).parts
    for part in rel_parts:
        if part in excludes:
            return True
    return False


def copy_tree(src: Path, dst: Path, excludes: set[str], dry_run: bool) -> None:
    if not src.exists():
        raise FileNotFoundError(f"Missing source path: {src}")
    if dry_run:
        print(f"[dry-run] sync {src} -> {dst}")
        return

    dst.mkdir(parents=True, exist_ok=True)
    for root, dirs, files in os.walk(src):
        root_path = Path(root)
        dirs[:] = [d for d in dirs if not should_exclude(root_path / d, src, excludes)]
        for file_name in files:
            src_file = root_path / file_name
            if should_exclude(src_file, src, excludes):
                continue
            rel = src_file.relative_to(src)
            dst_file = dst / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)


def patch_agent_runtime(agent_json_path: Path, runtime: str, dry_run: bool) -> None:
    if runtime == "keep":
        return
    if dry_run:
        print(f"[dry-run] set runtime={runtime} in {agent_json_path}")
        return
    if not agent_json_path.exists():
        raise FileNotFoundError(f"Missing agent.json: {agent_json_path}")

    data = json.loads(agent_json_path.read_text(encoding="utf-8"))
    data["runtime"] = runtime
    if runtime == "codex" and data.get("model", "").startswith("claude"):
        data["model"] = "gpt-5.3-codex"
    if runtime == "codex" and not data.get("mcp_servers"):
        data["mcp_servers"] = json.loads(json.dumps(DEFAULT_CODEX_MCP_SERVERS))
    if runtime == "claude" and data.get("model", "").startswith("gpt-"):
        data["model"] = "claude-haiku-4-5-20251001"
    agent_json_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def ensure_exec(path: Path, dry_run: bool) -> None:
    if dry_run or not path.exists() or not path.is_file():
        return
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP)


def bootstrap_framework(repo_root: Path, framework_root: Path, dry_run: bool) -> None:
    src_dir = repo_root / "framework"
    if not src_dir.exists():
        raise FileNotFoundError(f"Missing bundled framework directory: {src_dir}")
    if dry_run:
        print(f"[dry-run] bootstrap framework files from {src_dir} -> {framework_root}")
    else:
        framework_root.mkdir(parents=True, exist_ok=True)
        (framework_root / "agents").mkdir(parents=True, exist_ok=True)
        (framework_root / "services").mkdir(parents=True, exist_ok=True)
        (framework_root / "logs").mkdir(parents=True, exist_ok=True)

    for rel in FRAMEWORK_FILES:
        src = src_dir / rel
        dst = framework_root / rel
        if not src.exists():
            raise FileNotFoundError(f"Missing bundled framework file: {src}")
        if dry_run:
            print(f"[dry-run] copy {src} -> {dst}")
            continue
        shutil.copy2(src, dst)
        if dst.suffix == ".py":
            ensure_exec(dst, dry_run=False)


def main() -> int:
    args = parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    framework_root = args.framework_root.expanduser().resolve()
    selected_agents = [x.strip() for x in args.agents.split(",") if x.strip()]

    unknown = sorted(set(selected_agents) - set(AGENTS))
    if unknown:
        raise ValueError(f"Unknown agents requested: {', '.join(unknown)}")

    ensure_runtime_binary(args.runtime)

    target_agents_dir = framework_root / "agents"
    target_services_dir = framework_root / "services"
    spawn_py = framework_root / "spawn.py"

    print(f"Framework root: {framework_root}")
    print(f"Selected agents: {', '.join(selected_agents)}")
    print(f"Runtime override: {args.runtime}")
    print(f"Install service: {not args.skip_service}")
    if not spawn_py.exists():
        print("spawn.py not found; bootstrapping bundled framework runtime...")
        bootstrap_framework(repo_root, framework_root, args.dry_run)
    else:
        print("Detected existing framework runtime (spawn.py present).")

    for name in selected_agents:
        src = repo_root / "agents" / name
        dst = target_agents_dir / name
        copy_tree(src, dst, EXCLUDES_COMMON, args.dry_run)
        patch_agent_runtime(dst / "agent.json", args.runtime, args.dry_run)
        ensure_exec(dst / "install_cron.sh", args.dry_run)
        ensure_exec(dst / "run_daily_digest.sh", args.dry_run)
        ensure_exec(dst / "run_technical_analyst.sh", args.dry_run)
        print(f"Installed agent: {name} -> {dst}")

    if not args.skip_service:
        src = repo_root / "services" / SERVICE_NAME
        dst = target_services_dir / SERVICE_NAME
        copy_tree(src, dst, EXCLUDES_SERVICE, args.dry_run)
        # ensure nested web excludes are respected if copied earlier
        web_node_modules = dst / "web" / "node_modules"
        if not args.dry_run and web_node_modules.exists():
            shutil.rmtree(web_node_modules, ignore_errors=True)
        ensure_exec(dst / "install_systemd.sh", args.dry_run)
        ensure_exec(dst / "bootstrap.sh", args.dry_run)
        ensure_exec(dst / "run_service.sh", args.dry_run)
        print(f"Installed service: {SERVICE_NAME} -> {dst}")

    print("\nNext steps:")
    print(f"1) Verify with: python3 {framework_root}/spawn.py --list-agents")
    print("2) Run agent via spawn.py or system scripts.")
    print(
        "3) Registration model: agents are 'registered' by placing folders with agent.json "
        "inside <framework-root>/agents for spawn.py discovery (no separate global registry command)."
    )
    if args.runtime == "claude":
        print("4) Ensure Claude CLI is installed/authenticated on this machine.")
    elif args.runtime == "codex":
        print("4) Ensure Codex CLI is installed/authenticated on this machine.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        raise SystemExit(1)
