#!/bin/zsh
set -e

project_dir="$(cd "$(dirname "$0")/.." && pwd)"
[[ -x "$project_dir/.venv/bin/python" ]] || { echo "请先双击“安装依赖-macOS.command”"; exit 1; }
[[ -f "$project_dir/dist/index.html" ]] || { echo "请先安装依赖并执行 pnpm build"; exit 1; }

cd "$project_dir"
server_args=(server.app:app --host 127.0.0.1 --port 8000)
if [[ -f "$project_dir/.env" ]]; then
  server_args+=(--env-file "$project_dir/.env")
fi
.venv/bin/python -m uvicorn "${server_args[@]}" &
backend_pid=$!

cleanup() {
  kill "$backend_pid" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

for attempt in {1..40}; do
  if ! kill -0 "$backend_pid" 2>/dev/null; then
    echo "明琰AI平台启动失败，请检查端口是否被占用以及终端日志。"
    exit 1
  fi
  if curl --silent --fail --max-time 1 http://127.0.0.1:8000/api/health >/dev/null; then
    open http://127.0.0.1:8000/
    wait "$backend_pid"
    exit 0
  fi
  sleep 0.25
done

echo "明琰AI平台启动失败，请检查终端日志。"
exit 1
