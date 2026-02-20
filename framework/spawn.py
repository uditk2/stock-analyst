#!/usr/bin/env python3
"""
spawn.py — Agent Framework Spawner
===================================

Spawns a named sub-agent using a configured runtime (Claude Code or Codex CLI) with its own:
  - system prompt (system-prompt.md)
  - persistent memory (MEMORY.md)
  - capability list (CAPABILITIES.md)
  - session context (CONTEXT.md)
  - session continuity (session.json)

Usage:
  python3 spawn.py --agent system-handler --task "Run nightly health check"
  python3 spawn.py --agent system-handler --task "Fix PulseAudio" --notify-telegram
  python3 spawn.py --agent system-handler --task "..." --new-session
  python3 spawn.py --list-agents
  python3 spawn.py --agent system-handler --compact-context

Architecture:
  - Each agent lives in agents/<name>/
  - spawn.py builds a full system prompt by combining system-prompt.md with
    the contents of MEMORY.md, CAPABILITIES.md, and CONTEXT.md
  - Session IDs are persisted in session.json for resume-based continuity
  - After each run, a compact context update is written back to CONTEXT.md
  - Results can be forwarded to the Telegram bot
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

AGENTS_DIR = Path(__file__).parent / "agents"
SYSTEM_CAPS_FILE = Path(__file__).parent / "SYSTEM_CAPABILITIES.md"
FRAMEWORK_ROOT = Path(__file__).parent
ORCHESTRATOR_CLIENT = FRAMEWORK_ROOT / "orchestrator_client.py"
CLAUDE_BIN = "claude"
CODEX_BIN = "codex"


# ── Helpers ───────────────────────────────────────────────────────────────────

def read_file(path: Path, default: str = "") -> str:
    """Read a file, returning default if it doesn't exist."""
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return default


def write_file(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


def agent_dir(name: str) -> Path:
    d = AGENTS_DIR / name
    if not d.exists():
        print(f"ERROR: Agent '{name}' not found in {AGENTS_DIR}", file=sys.stderr)
        print(f"Available agents: {list_agents()}", file=sys.stderr)
        sys.exit(1)
    return d


def list_agents() -> list[str]:
    if not AGENTS_DIR.exists():
        return []
    return [d.name for d in AGENTS_DIR.iterdir() if d.is_dir() and (d / "agent.json").exists()]


def load_agent_config(name: str) -> dict:
    d = agent_dir(name)
    config_path = d / "agent.json"
    with open(config_path, encoding="utf-8") as f:
        return json.load(f)


def get_runtime(config: dict) -> str:
    """Return runtime for an agent config, with backward-compatible inference."""
    runtime_raw = config.get("runtime")
    if runtime_raw is None or str(runtime_raw).strip() == "":
        model = str(config.get("model", "")).strip().lower()
        has_mcp = bool(config.get("mcp_servers"))
        if has_mcp or model.startswith("gpt-") or "codex" in model:
            return "codex"
        return "claude"

    runtime = str(runtime_raw).strip().lower()
    if runtime not in {"claude", "codex"}:
        raise ValueError(f"Unsupported runtime '{runtime}'. Expected 'claude' or 'codex'.")
    return runtime


def parse_session_id(text: str) -> str | None:
    """Extract session ID from CLI output."""
    match = re.search(r"session id:\s*([0-9a-fA-F-]{36})", text)
    return match.group(1) if match else None


def ensure_codex_mcp_servers(config: dict) -> None:
    """
    Ensure MCP servers listed in config are registered in Codex.

    Expected agent config format:
      "mcp_servers": [
        {"name": "playwright", "command": ["npx", "@playwright/mcp@latest"]},
        {"name": "foo-http", "url": "https://..."}
      ]
    """
    servers = config.get("mcp_servers", [])
    if not servers:
        return

    for server in servers:
        name = server.get("name")
        if not name:
            raise ValueError("Each mcp_servers entry must include 'name'.")

        # Skip if already configured.
        check = subprocess.run(
            [CODEX_BIN, "mcp", "get", name, "--json"],
            capture_output=True,
            text=True,
            timeout=20
        )
        if check.returncode == 0:
            continue

        cmd = [CODEX_BIN, "mcp", "add", name]
        env_map = server.get("env", {}) or {}

        if "url" in server:
            cmd += ["--url", server["url"]]
            bearer_env = server.get("bearer_token_env_var")
            if bearer_env:
                cmd += ["--bearer-token-env-var", bearer_env]
        else:
            command = server.get("command")
            if not isinstance(command, list) or not command:
                raise ValueError(
                    f"mcp_servers[{name}] must define either 'url' or non-empty 'command' list."
                )
            for k, v in env_map.items():
                cmd += ["--env", f"{k}={v}"]
            cmd += ["--"] + command

        add = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if add.returncode != 0:
            raise RuntimeError(
                f"Failed to add Codex MCP server '{name}': {(add.stderr or add.stdout).strip()}"
            )


def codex_mcp_overrides(config: dict) -> list[str]:
    """Return `-c key=value` overrides for Codex MCP runtime tuning."""
    args: list[str] = []
    for server in config.get("mcp_servers", []) or []:
        name = server.get("name")
        if not name:
            continue
        startup_timeout = int(server.get("startup_timeout_sec", 60))
        args += ["-c", f"mcp_servers.{name}.startup_timeout_sec={startup_timeout}"]
        if "tool_timeout_sec" in server:
            args += ["-c", f"mcp_servers.{name}.tool_timeout_sec={int(server['tool_timeout_sec'])}"]
    return args


def get_last_session_id(name: str, runtime: str = "claude") -> str | None:
    """Return the most recent session ID for this agent/runtime, or None."""
    d = agent_dir(name)
    session_file = d / "session.json"
    try:
        data = json.loads(session_file.read_text(encoding="utf-8"))
        sessions = data.get("sessions", [])
        for session in reversed(sessions):
            session_runtime = session.get("runtime", "claude")
            if session_runtime == runtime:
                return session.get("session_id")
    except (FileNotFoundError, json.JSONDecodeError, KeyError):
        pass
    return None


def save_session_id(name: str, session_id: str, task: str, runtime: str = "claude") -> None:
    """Append a new session record to session.json."""
    d = agent_dir(name)
    session_file = d / "session.json"
    try:
        data = json.loads(session_file.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        data = {"sessions": []}

    data["sessions"].append({
        "session_id": session_id,
        "runtime": runtime,
        "task": task[:100],
        "timestamp": datetime.now(timezone.utc).isoformat() + "Z"
    })
    # Keep last 20 sessions only
    data["sessions"] = data["sessions"][-20:]
    write_file(session_file, json.dumps(data, indent=2))


def build_system_prompt(name: str, master_session_id: str | None = None) -> str:
    """Build the full system prompt by combining template with loaded files."""
    d = agent_dir(name)

    template = read_file(d / "system-prompt.md", default="You are a helpful assistant.")
    memory = read_file(d / "MEMORY.md", default="_No memory entries yet._")
    capabilities = read_file(d / "CAPABILITIES.md", default="_No capabilities listed yet._")
    context = read_file(d / "CONTEXT.md", default="_No active task._")
    system_caps = read_file(SYSTEM_CAPS_FILE, default="_System capabilities not available._")

    # Inject file contents into the system prompt
    injected = f"""{template}

---

## Loaded Files (read-only reference — update via shell commands on disk)

### MEMORY.md (your persistent knowledge)
{memory}

### CAPABILITIES.md (your current capability list)
{capabilities}

### CONTEXT.md (current task context)
{context}

---

## System Capabilities (all platform tools available to you)
{system_caps}

---

Working directory for your agent files: {d}
"""

    # Inject orchestrator communication instructions if master_session_id provided
    if master_session_id:
        agent_config = load_agent_config(name)
        orchestrator_cmd = f"python3 {ORCHESTRATOR_CLIENT}"
        injected += f"""
---

## Orchestrator Communication
You were spawned by the master orchestrator. Master session ID: `{master_session_id}`

To send messages back to the orchestrator:
```bash
# Report completion or status to master
{orchestrator_cmd} \\
  send --from {name} --to master --message "your message"

# Notify user via Telegram
{orchestrator_cmd} \\
  send --from {name} --to telegram --message "user notification"

# List available agents
{orchestrator_cmd} agents

# Spawn another agent
{orchestrator_cmd} \\
  spawn --from {name} --agent <agent-name> --task "task description"
```

IMPORTANT: When you complete your task, always report back:
```bash
{orchestrator_cmd} \\
  send --from {name} --to master --message "task complete: <brief summary>"
```
"""

    return injected


def send_telegram(message: str) -> bool:
    """Send a message to Telegram using tgbot credentials."""
    import sqlite3 as _sqlite3

    # Try environment variables first
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")

    # Fall back to SQLite DB (where tgbot stores credentials)
    if not token or not chat_id:
        db_env = os.environ.get("CONNECTOR_DB_PATH", "").strip()
        db_path = Path(db_env) if db_env else FRAMEWORK_ROOT / "connector.db"
        if db_path.exists():
            try:
                conn = _sqlite3.connect(str(db_path), timeout=5)
                # Get bot token
                row = conn.execute(
                    "SELECT value FROM credentials WHERE key = 'TELEGRAM_BOT_TOKEN'"
                ).fetchone()
                if row:
                    token = row[0]
                # Get chat_id from ALLOWED_USERS (first entry) or sessions table
                if not chat_id:
                    row = conn.execute(
                        "SELECT value FROM credentials WHERE key = 'ALLOWED_USERS'"
                    ).fetchone()
                    if row:
                        # ALLOWED_USERS may be comma-separated; take first
                        chat_id = str(row[0]).split(",")[0].strip()
                if not chat_id:
                    row = conn.execute(
                        "SELECT chat_id FROM sessions LIMIT 1"
                    ).fetchone()
                    if row:
                        chat_id = str(row[0])
                conn.close()
            except Exception:
                pass

    # Fall back to reading from tgbot .env file (legacy)
    if not token or not chat_id:
        for env_candidate in [
            FRAMEWORK_ROOT / ".env",
            Path.home() / ".env",
        ]:
            if env_candidate.exists():
                for line in env_candidate.read_text().splitlines():
                    if "=" in line and not line.startswith("#"):
                        k, _, v = line.partition("=")
                        k, v = k.strip(), v.strip().strip('"').strip("'")
                        if k == "TELEGRAM_BOT_TOKEN":
                            token = v
                        elif k == "TELEGRAM_CHAT_ID":
                            chat_id = v
                break

    if not token or not chat_id:
        print("WARNING: Telegram credentials not found, skipping notification", file=sys.stderr)
        return False

    payload = json.dumps({"chat_id": chat_id, "text": message, "parse_mode": "Markdown"})
    result = subprocess.run(
        ["curl", "-s", "-X", "POST",
         f"https://api.telegram.org/bot{token}/sendMessage",
         "-H", "Content-Type: application/json",
         "-d", payload],
        capture_output=True, text=True, timeout=15
    )
    return result.returncode == 0


def compact_context(name: str, run_output: str) -> None:
    """Ask Haiku to summarize the run into a compact CONTEXT.md update."""
    d = agent_dir(name)
    config = load_agent_config(name)
    current_context = read_file(d / "CONTEXT.md")

    compact_prompt = f"""The following is the output from a system-handler agent run.
Please write a concise CONTEXT.md update (max 20 lines) that captures:
- What task was performed
- Key findings (services checked, issues found)
- What was fixed (if anything)
- Current status (completed / needs-followup)
- Any open items

Previous context:
{current_context}

Agent run output (last 3000 chars):
{run_output[-3000:]}

Write ONLY the markdown content for CONTEXT.md, nothing else."""

    runtime = get_runtime(config)
    compacted = ""

    if runtime == "claude":
        result = subprocess.run(
            [CLAUDE_BIN, "-p",
             "--model", config.get("model", "claude-haiku-4-5-20251001"),
             "--no-session-persistence",
             compact_prompt],
            capture_output=True, text=True, timeout=120
        )
        if result.returncode == 0 and result.stdout.strip():
            compacted = result.stdout.strip()
        else:
            print(
                f"[spawn] WARNING: Context compaction failed: {result.stderr[:200]}",
                file=sys.stderr
            )
            return
    else:
        with tempfile.NamedTemporaryFile(delete=False) as tmp_file:
            tmp_path = Path(tmp_file.name)
        try:
            result = subprocess.run(
                [
                    CODEX_BIN,
                    "exec",
                    "--skip-git-repo-check",
                    "--dangerously-bypass-approvals-and-sandbox",
                    "--model", config.get("model", "gpt-5.3-codex"),
                    "-o", str(tmp_path),
                    compact_prompt,
                ],
                capture_output=True,
                text=True,
                timeout=180,
                cwd=str(d)
            )
            if result.returncode == 0 and tmp_path.exists():
                compacted = tmp_path.read_text(encoding="utf-8").strip()
            else:
                err = (result.stderr or result.stdout)[:200]
                print(f"[spawn] WARNING: Context compaction failed: {err}", file=sys.stderr)
                return
        finally:
            tmp_path.unlink(missing_ok=True)

    write_file(d / "CONTEXT.md", compacted)
    print(f"[spawn] CONTEXT.md compacted ({len(compacted)} chars)")


# ── Main spawn function ───────────────────────────────────────────────────────

def spawn_agent(name: str, task: str, new_session: bool = False,
                notify_telegram: bool = False, compact: bool = True,
                master_session_id: str | None = None) -> int:
    """
    Spawn an agent to handle a task.

    Args:
        master_session_id: If set, injects orchestrator communication
                           instructions so the sub-agent can report back.

    Returns:
        0 on success, non-zero on failure
    """
    config = load_agent_config(name)
    runtime = get_runtime(config)
    default_model = "claude-haiku-4-5-20251001" if runtime == "claude" else "gpt-5.3-codex"
    model = config.get("model", default_model)
    d = agent_dir(name)

    print(f"[spawn] Agent: {name} ({config.get('display_name', name)})")
    print(f"[spawn] Runtime: {runtime}")
    print(f"[spawn] Model: {model}")
    print(f"[spawn] Task:  {task[:80]}{'...' if len(task) > 80 else ''}")
    if master_session_id:
        print(f"[spawn] Master session: {master_session_id}")

    # Build system prompt
    system_prompt = build_system_prompt(name, master_session_id)

    # Determine session to resume
    resume_id = None
    if not new_session:
        resume_id = get_last_session_id(name, runtime=runtime)
        if resume_id:
            print(f"[spawn] Resuming session: {resume_id}")
        else:
            print("[spawn] Starting new session (no prior session found)")

    prompt = f"""Follow the system instructions exactly.

<SYSTEM_PROMPT>
{system_prompt}
</SYSTEM_PROMPT>

<TASK>
{task}
</TASK>
"""

    codex_last_message_path = None

    if runtime == "claude":
        cmd = [
            CLAUDE_BIN,
            "-p",
            "--model", model,
            "--output-format", "json",
            "--dangerously-skip-permissions",
            "--system-prompt", system_prompt,
        ]
        if resume_id:
            cmd += ["--resume", resume_id]
        cmd.append(task)
    else:
        try:
            ensure_codex_mcp_servers(config)
        except Exception as exc:
            print(f"[spawn] ERROR: MCP setup failed: {exc}", file=sys.stderr)
            return 1
        codex_overrides = codex_mcp_overrides(config)

        if resume_id:
            cmd = [
                CODEX_BIN,
                "exec",
                "resume",
                resume_id,
                "--skip-git-repo-check",
                "--dangerously-bypass-approvals-and-sandbox",
                "--model", model,
            ] + codex_overrides + [prompt]
        else:
            with tempfile.NamedTemporaryFile(delete=False) as tmp_file:
                codex_last_message_path = Path(tmp_file.name)
            cmd = [
                CODEX_BIN,
                "exec",
                "--skip-git-repo-check",
                "--dangerously-bypass-approvals-and-sandbox",
                "--model", model,
                "-o", str(codex_last_message_path),
            ] + codex_overrides + [prompt]

    print(f"[spawn] Running {runtime}...")
    start_time = datetime.now(timezone.utc)

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=600,  # 10 min max
            cwd=str(d)    # Run with agent dir as working directory
        )
    except subprocess.TimeoutExpired:
        print("[spawn] ERROR: Agent timed out after 10 minutes", file=sys.stderr)
        if notify_telegram:
            send_telegram(f"⚠️ *{name}* timed out after 10 minutes.")
        if codex_last_message_path:
            codex_last_message_path.unlink(missing_ok=True)
        return 1
    except FileNotFoundError:
        missing = CLAUDE_BIN if runtime == "claude" else CODEX_BIN
        print(f"[spawn] ERROR: '{missing}' not found. Is the runtime installed?", file=sys.stderr)
        if codex_last_message_path:
            codex_last_message_path.unlink(missing_ok=True)
        return 1

    elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
    print(f"[spawn] Completed in {elapsed:.1f}s (exit code: {result.returncode})")

    # Parse JSON output to extract session ID and result text
    output_text = ""
    new_session_id = None

    if result.stdout:
        if runtime == "claude":
            try:
                output_json = json.loads(result.stdout)
                output_text = output_json.get("result", output_json.get("text", result.stdout))
                new_session_id = output_json.get("session_id")
            except json.JSONDecodeError:
                # Fallback: treat stdout as plain text
                output_text = result.stdout
        else:
            output_text = result.stdout
            if codex_last_message_path and codex_last_message_path.exists():
                output_text = codex_last_message_path.read_text(encoding="utf-8").strip()

    if result.stderr:
        print(f"[spawn] stderr: {result.stderr[:500]}", file=sys.stderr)
        if runtime == "codex" and not new_session_id:
            new_session_id = parse_session_id(result.stderr)

    if runtime == "codex" and not output_text:
        # codex exec often writes progress logs to stderr and final text to stdout;
        # fall back to stderr if stdout is empty.
        output_text = result.stderr

    if runtime == "codex" and not new_session_id and result.stdout:
        new_session_id = parse_session_id(result.stdout)

    if codex_last_message_path:
        codex_last_message_path.unlink(missing_ok=True)

    # Save session ID for future resumes
    if new_session_id:
        save_session_id(name, new_session_id, task, runtime=runtime)
        print(f"[spawn] Session ID saved: {new_session_id}")

    # Print agent output
    if output_text:
        print("\n" + "─" * 60)
        print(output_text)
        print("─" * 60 + "\n")

    # Send Telegram notification
    if notify_telegram and output_text:
        # Truncate if too long for Telegram (4096 char limit)
        tg_msg = f"🤖 *{config.get('display_name', name)}*\n\n{output_text}"
        if len(tg_msg) > 4000:
            tg_msg = tg_msg[:3900] + "\n\n_[truncated]_"
        if send_telegram(tg_msg):
            print("[spawn] Telegram notification sent")

    # Compact context after run
    if compact and output_text:
        compact_context(name, output_text)

    return result.returncode


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Spawn a named sub-agent via configured runtime (Claude/Codex)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 spawn.py --agent system-handler --task "Run nightly health check"
  python3 spawn.py --agent system-handler --task "Fix PulseAudio" --notify-telegram
  python3 spawn.py --agent system-handler --task "..." --new-session
  python3 spawn.py --list-agents
  python3 spawn.py --agent system-handler --compact-context
        """
    )
    parser.add_argument("--agent", "-a", help="Agent name (subdirectory under agents/)")
    parser.add_argument("--task", "-t", help="Task description to send to the agent")
    parser.add_argument("--new-session", action="store_true",
                        help="Force a new session instead of resuming the last one")
    parser.add_argument("--notify-telegram", action="store_true",
                        help="Send results to Telegram after run")
    parser.add_argument("--no-compact", action="store_true",
                        help="Skip context compaction after run")
    parser.add_argument("--master-session-id", default=None,
                        help="Master session ID — injects orchestrator communication instructions")
    parser.add_argument("--list-agents", action="store_true",
                        help="List all available agents")
    parser.add_argument("--compact-context", action="store_true",
                        help="Only run context compaction (no task)")

    args = parser.parse_args()

    if args.list_agents:
        agents = list_agents()
        if agents:
            print("Available agents:")
            for a in agents:
                cfg = load_agent_config(a) if (AGENTS_DIR / a / "agent.json").exists() else {}
                print(f"  {a:20s} — {cfg.get('description', 'no description')[:60]}")
        else:
            print("No agents found in", AGENTS_DIR)
        return 0

    if not args.agent:
        parser.error("--agent is required (or use --list-agents)")

    if args.compact_context:
        # Run compaction with a summary of recent logs
        d = agent_dir(args.agent)
        context = read_file(d / "CONTEXT.md")
        compact_context(args.agent, context)
        return 0

    if not args.task:
        parser.error("--task is required")

    return spawn_agent(
        name=args.agent,
        task=args.task,
        new_session=args.new_session,
        notify_telegram=args.notify_telegram,
        compact=not args.no_compact,
        master_session_id=args.master_session_id,
    )


if __name__ == "__main__":
    sys.exit(main())
