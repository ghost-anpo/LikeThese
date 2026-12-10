#!/usr/bin/env bash
set -euo pipefail

base="${HOME}/.local/share/image-library"
venv="${base}/venvs/joycaption"
revision="ebf414ea497a020da0f82df3913e5b6cb8e9663a"
model_dir="${base}/models/llama-joycaption-beta-one-hf-llava/${revision}"

python3 -m venv --system-site-packages "${venv}"
"${venv}/bin/python" -m pip install --disable-pip-version-check \
  'accelerate==1.9.0' \
  'bitsandbytes==0.46.1'
# Keep AutoProcessor behavior stable even if the WSL-wide ML runtime changes.
"${venv}/bin/python" -m pip install --disable-pip-version-check --no-deps --ignore-installed \
  'transformers==4.53.1'

mkdir -p "${model_dir}"
MODEL_DIR="${model_dir}" REVISION="${revision}" "${venv}/bin/python" - <<'PY'
import os
from huggingface_hub import snapshot_download

snapshot_download(
    repo_id="fancyfeast/llama-joycaption-beta-one-hf-llava",
    revision=os.environ["REVISION"],
    local_dir=os.environ["MODEL_DIR"],
    allow_patterns=[
        "*.json", "*.safetensors", "LLAMA_LICENSE", "LLAMA_USE_POLICY.md", "README.md",
    ],
)
PY

test -s "${model_dir}/config.json"
test -s "${model_dir}/model.safetensors.index.json"
test -s "${model_dir}/tokenizer.json"
for shard in 1 2 3 4; do
  formatted="$(printf '%05d' "${shard}")"
  test -s "${model_dir}/model-${formatted}-of-00004.safetensors"
done

printf '%s\n' "JoyCaption runtime: ${venv}"
printf '%s\n' "JoyCaption model: ${model_dir}"
printf '%s\n' "Inference: pinned official BF16 weights loaded locally as deterministic 4-bit NF4"
