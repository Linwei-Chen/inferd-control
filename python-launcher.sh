#!/bin/zsh
set -eu
python="${INFERD_VENV:-$HOME/.venvs/inferd}/bin/python"
if [[ ${1:-} == -I && ${2:-} == frontend/serve.py ]]; then
  shift
  exec "$python" -I "${0:A:h}/observe.py" "$@"
fi
exec "$python" "$@"
