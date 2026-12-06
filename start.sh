#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

CHECK_ONLY=0
if [[ "${1:-}" == "--check" ]]; then
  CHECK_ONLY=1
fi

find_python() {
  for candidate in python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
      if "$candidate" -c 'import sys; exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
        echo "$candidate"
        return 0
      fi
    fi
  done
  return 1
}

if ! PY_BIN="$(find_python)"; then
  echo "❌ Требуется Python 3.11 или 3.12 (не найден в PATH)." >&2
  exit 1
fi

if [[ ! -d ".venv" ]]; then
  echo "📦 Создаю виртуальное окружение .venv ($PY_BIN)..."
  "$PY_BIN" -m venv .venv
fi

calc_hash() {
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 requirements.txt | awk '{print $1}'
  elif command -v sha256sum >/dev/null 2>&1; then
    sha256sum requirements.txt | awk '{print $1}'
  else
    "$PY_BIN" -c "import hashlib; print(hashlib.sha256(open('requirements.txt','rb').read()).hexdigest())"
  fi
}

REQ_HASH="$(calc_hash)"
HASH_FILE=".venv/.req_hash"
NEED_INSTALL=0

if [[ ! -f "$HASH_FILE" ]] || [[ "$(cat "$HASH_FILE")" != "$REQ_HASH" ]]; then
  if .venv/bin/python -c "import aiogram, aiohttp, certifi, ortools, openpyxl, aiosqlite, pydantic, dotenv, reportlab" >/dev/null 2>&1; then
    echo "$REQ_HASH" > "$HASH_FILE"
  else
    NEED_INSTALL=1
  fi
fi

if [[ "$NEED_INSTALL" -eq 1 ]]; then
  echo "⬇️ Устанавливаю зависимости из requirements.txt..."
  .venv/bin/pip install --upgrade pip >/dev/null
  .venv/bin/pip install -r requirements.txt
  echo "$REQ_HASH" > "$HASH_FILE"
fi

if [[ "$CHECK_ONLY" -eq 1 ]]; then
  .venv/bin/python scripts/doctor.py --allow-missing-token
  exit $?
fi

.venv/bin/python scripts/setup_wizard.py
.venv/bin/python scripts/doctor.py
echo "🚀 Запускаю school-tg-bot..."
exec .venv/bin/python run.py
