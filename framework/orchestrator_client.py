#!/usr/bin/env python3
"""
orchestrator_client.py — Orchestrator Client for Sub-Agents
=============================================================

Sub-agents use this to communicate back to the orchestrator and trigger
actions (route messages, spawn agents, notify Telegram).

Usage:
  python3 orchestrator_client.py send --from myagent --to master --message "done"
  python3 orchestrator_client.py send --from myagent --to telegram --message "✅ all clear"
  python3 orchestrator_client.py send --from myagent --to system-handler --message "recheck"
  python3 orchestrator_client.py spawn --agent email-summarizer --task "summarize inbox"
  python3 orchestrator_client.py agents         # List all registered agents
  python3 orchestrator_client.py queue          # Show recent queue messages
"""

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

# ── Paths ─────────────────────────────────────────────────────────────────────

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "task-queue.db"
AGENTS_DIR = BASE_DIR / "agents"


# ── DB helpers ────────────────────────────────────────────────────────────────

def get_db() -> sqlite3.Connection:
    if not DB_PATH.exists():
        print(f"ERROR: Queue DB not found at {DB_PATH}", file=sys.stderr)
        print("Start the orchestrator first: python3 orchestrator.py start", file=sys.stderr)
        sys.exit(1)
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def enqueue(from_agent: str, to_agent: str, message: str,
            metadata: dict | None = None) -> int:
    """Insert a pending message into the queue. Returns row ID."""
    now = datetime.now(timezone.utc).isoformat()
    meta_str = json.dumps(metadata) if metadata else None
    with get_db() as conn:
        cur = conn.execute(
            """INSERT INTO messages (from_agent, to_agent, message, metadata, status, created_at)
               VALUES (?, ?, ?, ?, 'pending', ?)""",
            (from_agent, to_agent, message, meta_str, now)
        )
        return cur.lastrowid


# ── Commands ──────────────────────────────────────────────────────────────────

def cmd_send(from_agent: str, to_agent: str, message: str,
             metadata: dict | None = None) -> int:
    row_id = enqueue(from_agent, to_agent, message, metadata)
    print(f"Queued message #{row_id}: {from_agent} → {to_agent}")
    return 0


def cmd_spawn(from_agent: str, agent: str, task: str,
              master_session_id: str | None = None) -> int:
    """Queue a spawn request via the orchestrator."""
    payload = {"agent": agent, "task": task}
    if master_session_id:
        payload["master_session_id"] = master_session_id
    row_id = enqueue(from_agent, "spawn", json.dumps(payload))
    print(f"Queued spawn request #{row_id}: spawn '{agent}' with task: {task[:60]}")
    return 0


def cmd_agents() -> int:
    """List all registered agents with their session IDs."""
    if not AGENTS_DIR.exists():
        print(f"No agents directory found at {AGENTS_DIR}")
        return 1

    agents = []
    for agent_dir in sorted(AGENTS_DIR.iterdir()):
        config_path = agent_dir / "agent.json"
        if agent_dir.is_dir() and config_path.exists():
            try:
                config = json.loads(config_path.read_text(encoding="utf-8"))
                session_id = _get_last_session(agent_dir.name)
                agents.append({
                    "name": config.get("name", agent_dir.name),
                    "display_name": config.get("display_name", agent_dir.name),
                    "model": config.get("model", "?"),
                    "description": config.get("description", ""),
                    "session_id": session_id,
                })
            except (json.JSONDecodeError, OSError):
                pass

    if not agents:
        print("No agents registered.")
        return 0

    print(f"\nRegistered Agents ({len(agents)}):")
    print("─" * 70)
    for a in agents:
        print(f"  Name:        {a['name']}")
        print(f"  Model:       {a['model']}")
        print(f"  Description: {a['description'][:60]}")
        print(f"  Session ID:  {a['session_id'] or '(none)'}")
        print()
    return 0


def cmd_queue(limit: int = 20) -> int:
    """Show recent queue messages."""
    try:
        with get_db() as conn:
            rows = conn.execute(
                "SELECT * FROM messages ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1

    if not rows:
        print("Queue is empty.")
        return 0

    print(f"\nRecent Messages (last {limit}):")
    print("─" * 70)
    for row in rows:
        status = row["status"]
        msg_id = row["id"]
        frm = row["from_agent"]
        to = row["to_agent"]
        msg = row["message"][:60]
        created = row["created_at"][:19]
        print(f"  #{msg_id:4d} [{status:10s}] {frm:15s} → {to:15s}  {created}")
        print(f"         {msg}")
    return 0


def cmd_error(agent_name: str, severity: str, error_type: str, message: str,
              context: str | None = None) -> int:
    """Post an error to the error queue."""
    now = datetime.now(timezone.utc).isoformat()

    # Validate severity
    if severity not in ("critical", "warning", "info"):
        print(f"ERROR: Invalid severity '{severity}'. Must be: critical, warning, or info", file=sys.stderr)
        return 1

    try:
        with get_db() as conn:
            cursor = conn.execute(
                """INSERT INTO errors (agent_name, severity, error_type, message, context, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (agent_name, severity, error_type, message, context, now)
            )
            error_id = cursor.lastrowid
    except Exception as e:
        print(f"ERROR: Failed to post error: {e}", file=sys.stderr)
        return 1

    print(f"Error #{error_id} posted: [{severity}] {agent_name} - {error_type}")
    if severity == "critical":
        print("  ⚠️  Critical error will notify master immediately")
    return 0


def cmd_errors(limit: int = 20, unresolved_only: bool = False) -> int:
    """List recent errors."""
    try:
        with get_db() as conn:
            if unresolved_only:
                rows = conn.execute(
                    "SELECT * FROM errors WHERE resolved = 0 ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM errors ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1

    if not rows:
        print("No errors found.")
        return 0

    print(f"\nRecent Errors (last {limit}):")
    print("─" * 70)
    for row in rows:
        error_id = row["id"]
        agent = row["agent_name"]
        severity = row["severity"]
        error_type = row["error_type"]
        message = row["message"][:60]
        created = row["created_at"][:19]
        resolved = "✓" if row["resolved"] else "✗"
        print(f"  #{error_id:4d} [{severity:8s}] {resolved} {agent:15s} - {error_type}")
        print(f"         {message}")
    return 0


# ── Session helper ─────────────────────────────────────────────────────────────

def _get_last_session(name: str) -> str | None:
    session_file = AGENTS_DIR / name / "session.json"
    try:
        data = json.loads(session_file.read_text(encoding="utf-8"))
        sessions = data.get("sessions", [])
        if sessions:
            return sessions[-1]["session_id"]
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return None


# ── CLI ────────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Orchestrator client — send messages from sub-agents",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Report back to master after completing a task
  python3 orchestrator_client.py send --from system-handler --to master --message "health check done, all OK"

  # Notify user via Telegram
  python3 orchestrator_client.py send --from system-handler --to telegram --message "✅ All services healthy"

  # Spawn another agent
  python3 orchestrator_client.py spawn --agent email-summarizer --task "summarize today's inbox"

  # List all agents
  python3 orchestrator_client.py agents

  # Show queue
  python3 orchestrator_client.py queue
        """
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # send
    p_send = sub.add_parser("send", help="Send a message to an agent or telegram")
    p_send.add_argument("--from", dest="from_agent", required=True, help="Sender agent name")
    p_send.add_argument("--to", dest="to_agent", default="master",
                        help="Target: 'master', 'telegram', or agent name")
    p_send.add_argument("--message", "-m", required=True, help="Message text")
    p_send.add_argument("--metadata", help="Optional JSON metadata")

    # spawn
    p_spawn = sub.add_parser("spawn", help="Queue a spawn request for an agent")
    p_spawn.add_argument("--agent", "-a", required=True, help="Agent to spawn")
    p_spawn.add_argument("--task", "-t", required=True, help="Task description")
    p_spawn.add_argument("--from", dest="from_agent", default="orchestrator-client",
                         help="Sender name (for queue tracking)")
    p_spawn.add_argument("--master-session-id", help="Master session ID to inject")

    # agents
    sub.add_parser("agents", help="List all registered agents")

    # queue
    p_queue = sub.add_parser("queue", help="Show recent queue messages")
    p_queue.add_argument("--limit", type=int, default=20, help="Number of rows to show")

    # error
    p_error = sub.add_parser("error", help="Post an error to the error queue")
    p_error.add_argument("--agent", required=True, help="Agent name that encountered the error")
    p_error.add_argument("--severity", required=True, choices=["critical", "warning", "info"],
                         help="Error severity (critical = notify master immediately)")
    p_error.add_argument("--type", dest="error_type", required=True, help="Error type (e.g., delivery_failed, api_error)")
    p_error.add_argument("--message", "-m", required=True, help="Error message")
    p_error.add_argument("--context", help="Optional context (JSON or text)")

    # errors
    p_errors = sub.add_parser("errors", help="List recent errors")
    p_errors.add_argument("--limit", type=int, default=20, help="Number of rows to show")
    p_errors.add_argument("--unresolved", action="store_true", help="Show only unresolved errors")

    args = parser.parse_args()

    if args.command == "send":
        metadata = None
        if args.metadata:
            try:
                metadata = json.loads(args.metadata)
            except json.JSONDecodeError:
                print("WARNING: --metadata is not valid JSON, ignoring", file=sys.stderr)
        return cmd_send(args.from_agent, args.to_agent, args.message, metadata)

    elif args.command == "spawn":
        return cmd_spawn(args.from_agent, args.agent, args.task, args.master_session_id)

    elif args.command == "agents":
        return cmd_agents()

    elif args.command == "queue":
        return cmd_queue(args.limit)

    elif args.command == "error":
        return cmd_error(args.agent, args.severity, args.error_type, args.message, args.context)

    elif args.command == "errors":
        return cmd_errors(args.limit, args.unresolved)

    return 0


if __name__ == "__main__":
    sys.exit(main())
