#!/usr/bin/env bash
# Keepalive for the Cloud Shell VM.
#
# Wakes the VM, checks whether the walker is really alive, restores
# Camoufox from the standard archive if /tmp/stack was wiped by a
# recycle, and relaunches the walker if a suspend killed it.
# Logs one line per run to /root/projects/internship/logs/vm-ping.log.
set -u
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

LOG=/root/projects/internship/logs/vm-ping.log
mkdir -p "$(dirname "$LOG")"

# Persistent cs session: keeps Cloud Shell marked in-use between pings.
KEEPALIVE_PIDFILE=/root/projects/internship/logs/cs-keepalive.pid
KEEPALIVE_LOG=/root/projects/internship/logs/cs-keepalive.log
KEEPALIVE_PID=$(cat "$KEEPALIVE_PIDFILE" 2>/dev/null || true)
if [ -z "$KEEPALIVE_PID" ] || ! kill -0 "$KEEPALIVE_PID" 2>/dev/null; then
    setsid nohup cs 'while true; do sleep 30; done' >>"$KEEPALIVE_LOG" 2>&1 &
    echo $! >"$KEEPALIVE_PIDFILE"
fi

REMOTE=$(cat <<'REMOTE_EOF'
if curl -fsS --max-time 5 http://127.0.0.1:6799/api/health 2>/dev/null | grep -q '"status": "ok"'; then
    echo ALIVE
    exit 0
fi
PID=$(cat ~/hacks/leadcrawler-data/crawl-output/crawler.pid 2>/dev/null)
STATE=$(awk '{print $3}' /proc/$PID/stat 2>/dev/null)
if [ -n "$PID" ] && [ -n "$STATE" ] && [ "$STATE" != "Z" ] && \
   tr '\0' ' ' < /proc/$PID/cmdline 2>/dev/null | grep -q leadcrawler; then
    echo ALIVE
    exit 0
fi

# Camoufox lives in /tmp/stack (ephemeral). Restore from the archive.
if [ ! -e /tmp/stack/browsers/camoufox ]; then
    rm -rf ~/.cache/camoufox /tmp/stack/browsers
    mkdir -p /tmp/stack/browsers
    tar -C /tmp/stack/browsers -xzf ~/.stack/archives/camoufox.tar.gz
    ln -sfn /tmp/stack/browsers/camoufox ~/.cache/camoufox
fi

rm -f ~/hacks/leadcrawler-data/crawl-output/STOP
# Cutover launch: walkcroc daemon (toggles live in
# ~/.local/state/walkcroc/config.toml). Rollback one step: comment
# the walkcroc line and uncomment the leadcrawler mega block below.
setsid nohup env \
    PYTHONPATH=/home/g109rdparasite/hacks/walkcroc/src \
    INTERNSHIP_ROOT=/home/g109rdparasite/hacks/home-seeds \
    ~/hacks/venv/bin/python -m walkcroc.cli serve \
    --out-dir ~/hacks/leadcrawler-data/crawl-output \
    --cycle-sleep 120 \
    > ~/hacks/leadcrawler-data/walkcroc-daemon.log 2>&1 &
# setsid nohup env \
#     PYTHONPATH=/home/g109rdparasite/hacks/leadcrawler/src \
#     INTERNSHIP_ROOT=/home/g109rdparasite/hacks/home-seeds \
#     ~/hacks/venv/bin/python -m leadcrawler mega \
#     --from-project --continuous --cycle-sleep 120 \
#     --workers 10 --max-pages 25 --max-depth 3 --delay 0.5 \
#     --budget 180 --max-domains 150 \
#     --intel-dns --intel-registries --intel-hn --intel-github \
#     --github-mode clone --graph-expand-depth 2 \
#     --clone-lane --browser-workers 4 \
#     --clone-orgs Skyvern-AI,Eventual-Inc,canvas-org \
#     --out-dir ~/hacks/leadcrawler-data/crawl-output \
#     > ~/hacks/leadcrawler-data/mega.log 2>&1 &
echo RELAUNCHED
REMOTE_EOF
)

OUT=$(timeout 240 cs "$REMOTE" 2>/dev/null)
rc=$?
result=$(printf '%s' "$OUT" | grep -E 'ALIVE|RELAUNCHED' | tail -1)
echo "$(date '+%Y-%m-%d %H:%M:%S') rc=$rc result=${result:-none}" >> "$LOG"
