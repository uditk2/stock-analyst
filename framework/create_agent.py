#!/usr/bin/env python3
"""
create_agent.py — Agent Type Creator
======================================

Creates a new named agent with all required files in agents/<name>/.
The agent is immediately available to spawn.py and orchestrator.py.

Usage:
  python3 create_agent.py \\
    --name email-summarizer \\
    --model claude-haiku-4-5-20251001 \\
    --description "Summarises unread emails and surfaces action items" \\
    --capabilities "Read Gmail inbox, extract action items, send Telegram digest" \\
    --memory "Uses gmail-calendar-app API at localhost:8000"

After creation:
  python3 spawn.py --agent email-summarizer --task "Summarize today's inbox"
  python3 orchestrator.py spawn --agent email-summarizer --task "..."
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).parent
AGENTS_DIR = BASE_DIR / "agents"

VALID_MODELS = {
    "haiku": "claude-haiku-4-5-20251001",
    "sonnet": "claude-sonnet-4-5-20250929",
    "opus": "claude-opus-4-6",
    "codex": "gpt-5.3-codex",
    "gpt-5.3-codex": "gpt-5.3-codex",
    # Allow full model IDs too
}

SYSTEM_PROMPT_TEMPLATE = """\
# {display_name}

## Role
{description}

## Startup Protocol
1. Read your MEMORY.md, CAPABILITIES.md, and CONTEXT.md (injected below).
2. Understand the current task provided to you.
3. Execute the task step by step, using available tools.
4. When complete, update CONTEXT.md with a summary of what was done.
5. Report back to the orchestrator:
   ```bash
   python3 /home/azureuser/capabilities/agent-framework/orchestrator_client.py \\
     send --from {name} --to master --message "task complete: <summary>"
   ```

## Communication
To report status or send notifications during a task:
```bash
# Report to master
python3 /home/azureuser/capabilities/agent-framework/orchestrator_client.py \\
  send --from {name} --to master --message "<status update>"

# Notify user via Telegram
python3 /home/azureuser/capabilities/agent-framework/orchestrator_client.py \\
  send --from {name} --to telegram --message "<user notification>"

# List all available agents
python3 /home/azureuser/capabilities/agent-framework/orchestrator_client.py agents
```

## Context Management
- Always update CONTEXT.md after completing a task
- Keep CONTEXT.md concise (max 20 lines)
- Use MEMORY.md for stable facts and patterns that persist across runs
- The orchestrator will compact CONTEXT.md after each run if needed

## Working Directory
Your agent files are in: `{agent_dir}`
"""


def normalize_model(model_str: str) -> str:
    """Accept short names like 'haiku' or full model IDs."""
    return VALID_MODELS.get(model_str, model_str)


def infer_runtime(runtime_choice: str, model_id: str) -> str:
    """Resolve runtime from explicit flag or model heuristic."""
    if runtime_choice in {"claude", "codex"}:
        return runtime_choice
    model_l = model_id.lower()
    if model_l.startswith("gpt-") or "codex" in model_l:
        return "codex"
    return "claude"


def create_agent(name: str, model: str, description: str,
                 capabilities: str = "", memory: str = "",
                 force: bool = False, runtime_choice: str = "auto") -> int:
    """Create a new agent directory with all required files."""

    # Validate name
    if not name.replace("-", "").replace("_", "").isalnum():
        print(f"ERROR: Agent name '{name}' must be alphanumeric with hyphens/underscores only",
              file=sys.stderr)
        return 1

    agent_dir = AGENTS_DIR / name
    if agent_dir.exists() and not force:
        print(f"ERROR: Agent '{name}' already exists at {agent_dir}", file=sys.stderr)
        print("Use --force to overwrite", file=sys.stderr)
        return 1

    agent_dir.mkdir(parents=True, exist_ok=True)

    model_id = normalize_model(model)
    runtime = infer_runtime(runtime_choice, model_id)
    display_name = " ".join(word.capitalize() for word in name.replace("-", " ").replace("_", " ").split())
    now = datetime.now(timezone.utc).isoformat()

    # agent.json
    config = {
        "name": name,
        "display_name": f"{display_name} Agent",
        "runtime": runtime,
        "model": model_id,
        "description": description,
        "permission_mode": "bypassPermissions",
        "version": "1.0.0",
        "created_at": now,
    }
    if runtime == "codex":
        config["mcp_servers"] = [
            {
                "name": "playwright",
                "command": ["npx", "-y", "@playwright/mcp@latest"],
                "startup_timeout_sec": 180,
            }
        ]
    (agent_dir / "agent.json").write_text(json.dumps(config, indent=2), encoding="utf-8")

    # system-prompt.md
    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
        display_name=f"{display_name} Agent",
        name=name,
        description=description,
        agent_dir=agent_dir,
    )
    (agent_dir / "system-prompt.md").write_text(system_prompt, encoding="utf-8")

    # CAPABILITIES.md
    caps_content = f"# {display_name} Agent Capabilities\n\n"
    if capabilities:
        caps_content += capabilities + "\n"
    else:
        caps_content += "_No specific capabilities listed. Add them to this file._\n"
    (agent_dir / "CAPABILITIES.md").write_text(caps_content, encoding="utf-8")

    # MEMORY.md
    mem_content = f"# {display_name} Agent Memory\n\n"
    if memory:
        mem_content += memory + "\n"
    else:
        mem_content += "_No memory entries yet._\n"
    (agent_dir / "MEMORY.md").write_text(mem_content, encoding="utf-8")

    # CONTEXT.md
    context_content = f"""# {display_name} Agent Context

## Current Status
`pending` — Agent created, not yet run.

## Last Action
Agent created at {now}.

## Open Tasks
None.
"""
    (agent_dir / "CONTEXT.md").write_text(context_content, encoding="utf-8")

    # session.json
    (agent_dir / "session.json").write_text('{"sessions": []}', encoding="utf-8")

    print(f"✓ Agent '{name}' created at {agent_dir}")
    print(f"  Runtime:     {runtime}")
    print(f"  Model:       {model_id}")
    print(f"  Description: {description[:70]}")
    print()
    print(f"Spawn with:")
    print(f"  python3 {BASE_DIR}/spawn.py --agent {name} --task \"<your task>\"")
    print()
    print(f"Or via orchestrator:")
    print(f"  python3 {BASE_DIR}/orchestrator_client.py spawn --agent {name} --task \"<your task>\"")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a new agent type for the agent framework",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 create_agent.py \\
    --name email-summarizer \\
    --model haiku \\
    --description "Summarises unread emails and surfaces action items" \\
    --capabilities "Read Gmail inbox via localhost:8000, send Telegram digests" \\
    --memory "Gmail API at localhost:8000, Telegram via orchestrator_client.py"

Model shortcuts: haiku, sonnet, opus, codex
Or use full model IDs like: claude-haiku-4-5-20251001 or gpt-5.3-codex
        """
    )
    parser.add_argument("--name", "-n", required=True, help="Agent slug (e.g. email-summarizer)")
    parser.add_argument("--model", "-m", default="claude-haiku-4-5-20251001",
                        help="Model ID or shortcut (haiku/sonnet/opus/codex)")
    parser.add_argument("--runtime", choices=["auto", "claude", "codex"], default="auto",
                        help="Agent runtime (auto infers from model)")
    parser.add_argument("--description", "-d", required=True, help="One-line agent description")
    parser.add_argument("--capabilities", "-c", default="",
                        help="Capabilities text for CAPABILITIES.md")
    parser.add_argument("--memory", default="",
                        help="Initial memory text for MEMORY.md")
    parser.add_argument("--force", action="store_true",
                        help="Overwrite existing agent files")

    args = parser.parse_args()
    return create_agent(
        name=args.name,
        model=args.model,
        description=args.description,
        capabilities=args.capabilities,
        memory=args.memory,
        force=args.force,
        runtime_choice=args.runtime,
    )


if __name__ == "__main__":
    sys.exit(main())
