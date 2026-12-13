#!/usr/bin/env bash
set -euo pipefail

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
source "$repo/tools/python.sh"
mkdir -p -- "$data_root"
TMPDIR="$data_root" PIP_NO_CACHE_DIR=1 "$python" "$repo/wsl/cli.py" setup

bin="$repo/bin"
mkdir -p -- "$bin"
printf '#!/usr/bin/env bash\nexec %q %q "$@"\n' \
    "$data_root/venv-core/bin/python" "$repo/wsl/cli.py" > "$bin/image-library"
chmod +x "$bin/image-library"

printf '想在任意目录用 image-library，把 %s 加进 PATH\n' "$bin"
