#!/usr/bin/env bash
# Deploy the AURA-X5 face-follow feature to the RDK X5 board.
# Usage: scripts/deploy_face_follow.sh [RDK_HOST]
set -euo pipefail

HOST="${1:-${RDK_HOST:-192.168.175.219}}"
USER="${RDK_USER:-root}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REMOTE="/opt/aura_x5"

echo "==> target ${USER}@${HOST}"

echo "==> syncing face_follow package"
ssh -o BatchMode=yes -o ConnectTimeout=10 "${USER}@${HOST}" "mkdir -p ${REMOTE}/firmware/face_follow ${REMOTE}/firmware/tests ${REMOTE}/models"
scp -o BatchMode=yes "${ROOT}"/firmware/face_follow/*.py "${USER}@${HOST}:${REMOTE}/firmware/face_follow/"

echo "==> syncing web console"
scp -o BatchMode=yes "${ROOT}/ui_web/face_follow.html" "${USER}@${HOST}:${REMOTE}/ui_web/"

echo "==> syncing modified server + HAL"
scp -o BatchMode=yes "${ROOT}/firmware/hdmi_server.py" "${ROOT}/firmware/hal_devices.py" \
    "${ROOT}/firmware/turntable_controller.py" "${ROOT}/firmware/screen_ocr.py" "${USER}@${HOST}:${REMOTE}/firmware/"

echo "==> syncing tests"
scp -o BatchMode=yes "${ROOT}/firmware/tests/test_follow_logic.py" "${USER}@${HOST}:${REMOTE}/firmware/tests/"

echo "==> syncing YuNet model (skipped if already present)"
if [ -f "${ROOT}/models/face_detection_yunet_2023mar.onnx" ]; then
  ssh -o BatchMode=yes "${USER}@${HOST}" \
    "test -s ${REMOTE}/models/face_detection_yunet_2023mar.onnx" \
    || scp -o BatchMode=yes "${ROOT}/models/face_detection_yunet_2023mar.onnx" "${USER}@${HOST}:${REMOTE}/models/"
fi

echo "==> running logic tests on board"
ssh -o BatchMode=yes "${USER}@${HOST}" "cd ${REMOTE}/firmware && python3 tests/test_follow_logic.py | tail -5"

echo "==> releasing the serial port (standalone yb-cam viewer must not hold /dev/ttyUSB0)"
ssh -o BatchMode=yes "${USER}@${HOST}" "systemctl disable --now yb-cam.service 2>/dev/null || true"

echo "==> restarting AURA-X5 console"
ssh -o BatchMode=yes "${USER}@${HOST}" "systemctl restart aura-x5-hdmi.service && sleep 6 && systemctl is-active aura-x5-hdmi.service"

echo "==> verifying"
ssh -o BatchMode=yes "${USER}@${HOST}" "curl -s http://127.0.0.1:18080/api/follow/status | head -c 900; echo"

echo
echo "Face-follow console: http://${HOST}:18080/face_follow.html"
