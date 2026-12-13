# Fed Chirp daily run (Claude Duet): environment for every command block.
# Usage, at the start of each shell call:  source /tmp/fc-run/repo/ops/duet/env.sh
# Shell state doesn't survive between tool calls, so source it every time.
export FC_RUN=/tmp/fc-run
export FC_REPO="$FC_RUN/repo"
export FC_VENV="$FC_RUN/venv"
export PLAYWRIGHT_BROWSERS_PATH="$FC_RUN/pw-browsers"
unset PLAYWRIGHT_DOWNLOAD_HOST
# Duet scoring: documents are queued as prompts and scored by the session.
export FED_CHIRP_LLM_BACKEND=queue
export FED_CHIRP_QUEUE_DIR="$FC_REPO/ops/duet/queue"
# Email is off: these dummies let `scan --dry-run` print alerts instead of
# failing. Never set GMAIL_APP_PASSWORD or a real address here.
export GMAIL_SENDER=email-off ALERT_RECIPIENT=email-off
unset GMAIL_APP_PASSWORD
