# Winter Platform — System Capabilities
# ======================================
# This file is auto-injected into every agent's system prompt.
# It describes all available platform capabilities on this machine.

## Platform Overview
- **Host:** Linux Azure server
- **User:** azureuser
- **Identity:** Winter — personal AI assistant platform
- **Primary email:** winterbotagent@gmail.com

---

## 1. Gmail & Calendar API
**Service:** `gmail-calendar-app.service` | **Port:** 8000
**Status check:** `curl -s http://localhost:8000/health`

### Email
```bash
# Send email
curl -s -X POST http://localhost:8000/email/send \
  -H "Content-Type: application/json" \
  -d '{"to": "addr@example.com", "subject": "...", "body": "..."}'

# Read inbox (most recent)
curl -s http://localhost:8000/email/inbox

# Search emails
curl -s "http://localhost:8000/email/search?q=<query>"

# Get specific message
curl -s http://localhost:8000/email/<msg_id>
```

### Calendar
```bash
# List upcoming events
curl -s http://localhost:8000/calendar/events

# Create event
curl -s -X POST http://localhost:8000/calendar/events \
  -H "Content-Type: application/json" \
  -d '{"summary": "...", "start": "2026-01-01T10:00:00", "end": "2026-01-01T11:00:00"}'

# Delete event
curl -s -X DELETE http://localhost:8000/calendar/events/<event_id>
```

---

## 2. Email Service (Direct Send)
**Service:** `email-service.service` | **Port:** 8003
**Status check:** `curl -s http://localhost:8003/health`

```bash
# Send email directly
curl -s -X POST http://localhost:8003/send \
  -H "Content-Type: application/json" \
  -d '{"to": "addr@example.com", "subject": "...", "body": "..."}'
```

---

## 3. Telegram Bot
**Service:** `tgbot.service`
**Log:** `/home/azureuser/connector/tgbot/bot.log`

### Sending Telegram Messages (via orchestrator)
```bash
python3 /home/azureuser/capabilities/agent-framework/orchestrator_client.py \
  send --from <your-agent-name> --to telegram --message "<message>"
```

### Sending Telegram Messages (direct API)
Credentials in: `/home/azureuser/connector/tgbot/.env` (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)
```bash
TOKEN=$(grep TELEGRAM_BOT_TOKEN /home/azureuser/connector/tgbot/.env | cut -d= -f2)
CHAT=$(grep TELEGRAM_CHAT_ID /home/azureuser/connector/tgbot/.env | cut -d= -f2)
curl -s -X POST "https://api.telegram.org/bot${TOKEN}/sendMessage" \
  -d "chat_id=${CHAT}&text=<message>&parse_mode=Markdown"
```

---

## 4. Google Meet Bot
**Service:** `meetbot.service` | **Port:** 8001
**Status check:** `curl -s http://localhost:8001/health`

```bash
# Check meeting status
curl -s http://localhost:8001/status

# Get today's upcoming meetings
curl -s http://localhost:8001/upcoming

# Join a meeting
curl -s -X POST http://localhost:8001/join \
  -H "Content-Type: application/json" \
  -d '{"url": "https://meet.google.com/xxx-xxxx-xxx"}'

# Leave current meeting
curl -s -X POST http://localhost:8001/leave

# Voice command status
curl -s http://localhost:8001/voice-command/status
```

---

## 5. Transcription Service
**Port:** 8002

```bash
# Check status
curl -s http://localhost:8002/health
```

---

## 6. Agent Framework
**Location:** `/home/azureuser/capabilities/agent-framework/`

### Spawn an agent
```bash
python3 /home/azureuser/capabilities/agent-framework/spawn.py \
  --agent <name> --task "<task description>"
```

### Orchestrator client (for sub-agents)
```bash
# Send message to master
python3 /home/azureuser/capabilities/agent-framework/orchestrator_client.py \
  send --from <your-name> --to master --message "<message>"

# Notify user via Telegram
python3 /home/azureuser/capabilities/agent-framework/orchestrator_client.py \
  send --from <your-name> --to telegram --message "<message>"

# Spawn another agent
python3 /home/azureuser/capabilities/agent-framework/orchestrator_client.py \
  spawn --from <your-name> --agent <agent-name> --task "<task>"

# List all registered agents
python3 /home/azureuser/capabilities/agent-framework/orchestrator_client.py agents
```

### Create a new agent type
```bash
python3 /home/azureuser/capabilities/agent-framework/create_agent.py \
  --name <slug> --model haiku --description "<description>"
```

---

## 7. Systemd Services
Key services and how to manage them:

| Service | Port | Description |
|---------|------|-------------|
| `gmail-calendar-app.service` | 8000 | Gmail + Calendar REST API |
| `meetbot.service` | 8001 | Google Meet auto-join bot |
| `email-service.service` | 8003 | Direct email sending |
| `tgbot.service` | — | Telegram bridge bot |
| `orchestrator.service` | — | Agent orchestrator daemon |

```bash
# Check service status
systemctl status <service-name>

# Restart a service
sudo systemctl restart <service-name>

# View logs
journalctl -u <service-name> -n 50 --no-pager
```

---

## 8. PulseAudio (for meetbot audio)
```bash
# Full repair (if audio broken)
/home/azureuser/capabilities/meetbot/setup_pulseaudio.sh

# Check status only
/home/azureuser/capabilities/meetbot/setup_pulseaudio.sh --check

# Fix socket only
/home/azureuser/capabilities/meetbot/setup_pulseaudio.sh --fix-socket
```

**Known sinks:**
- `auto_null` — Default capture sink (meeting audio)
- `tts_output` — TTS playback sink (Winter's voice)
- Loopback: `tts_output.monitor` → virtual mic → Meet

---

## 9. VNC Display
- Display: `:99` (TigerVNC + Fluxbox)
- Environment var: `DISPLAY=:99`
- Used by meetbot for headed Chromium

---

## OAuth / Credentials
- **Master OAuth:** `~/connector/credentials.json` + `~/connector/token.pickle`
- **Gmail app:** `~/gmail-calendar-app/config/client_secret.json` (copy of above)
- **Telegram:** `~/connector/tgbot/.env` (BOT_TOKEN + CHAT_ID)
