#!/usr/bin/env bash
# Puts this tree on the test rig (sasquatch: soundsquatch-test on :8098, beside the throwaway lyrion-test on :9100),
# for tests/pages.py to open every page of before a release. The rig's data (~/sstest/data) stays; nothing at the house
# is touched. Settings as the rig has always run.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
HOST="${HOST:-sasquatch}"
AUTOPLAY="${AUTOPLAY:-0}"  # AUTOPLAY=1 ./rig.sh: Soundsquatch's own radio on (autoplay.py, still on trial)

python3 "$HERE/check.py"
rsync -a --delete --exclude .git --exclude data --exclude __pycache__ "$HERE/" "$HOST:sstest/src/"
ssh "$HOST" 'set -e
docker build -q -t soundsquatch:rig ~/sstest/src >/dev/null
docker rm -f soundsquatch-test >/dev/null 2>&1 || true
docker run -d --name soundsquatch-test --network host -e TZ=America/Chicago -e CAPTURE_DIR=/data/captures \
  -e LMS_URL=http://127.0.0.1:9100 -e LMS_CLI_PORT=9190 -e MUSIC_APP_PORT=8098 -e TURNTABLE_PORT=8093 \
  -e SOUNDSQUATCH_DATA=/data -e SOUNDSQUATCH_GONE_AFTER=0 -e SOUNDSQUATCH_AUTOPLAY='"$AUTOPLAY"' \
  -v ~/sstest/data:/data -v ~/sstest/music:/share/music:ro soundsquatch:rig >/dev/null
docker start squeezelite-test >/dev/null 2>&1 || true
for i in $(seq 1 30); do curl -sf http://127.0.0.1:8098/api/settings >/dev/null && break; sleep 2; done'
echo "== http://$HOST:8098/ (the rig)"
