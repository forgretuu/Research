#!/usr/bin/env bash
# citelens: GROBID (Docker) を起動し、ローカルWebサーバーを立ててブラウザで開く。
set -euo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-8790}"

if ! docker info >/dev/null 2>&1; then
  echo "Docker が起動していません。Docker Desktop を起動します…"
  open -a Docker || { echo "Docker Desktop を起動してから再実行してください"; exit 1; }
  for _ in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 2; done
  docker info >/dev/null 2>&1 || { echo "Docker が起動しませんでした"; exit 1; }
fi

docker compose up -d
echo -n "GROBID の起動を待っています"
for _ in $(seq 1 90); do
  [ "$(curl -s http://127.0.0.1:8070/api/isalive || true)" = "true" ] && break
  echo -n "."; sleep 2
done
echo

if [ ! -x .venv/bin/python ]; then
  echo "Python 環境を作成します…"
  if command -v uv >/dev/null; then uv venv -q .venv && uv pip install -q -p .venv -r requirements.txt
  else python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; fi
fi

if command -v ollama >/dev/null && ! curl -s http://127.0.0.1:11434/api/tags >/dev/null; then
  echo "ollama が起動していません（引用目的の分類を使うなら別ターミナルで: ollama serve）"
fi

(sleep 2; open "http://127.0.0.1:${PORT}") &
echo "http://127.0.0.1:${PORT} で起動します（Ctrl+C で停止。GROBID を止めるには: docker compose stop）"
exec .venv/bin/uvicorn citelens.app:app --host 127.0.0.1 --port "$PORT"
