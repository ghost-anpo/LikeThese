#!/usr/bin/env bash
set -euo pipefail

base="${HOME}/.local/share/image-library"
venv="${base}/venvs/photo-safety"
nudenet_dir="${base}/models/nudenet-320n/3.4.2"
marqo_revision="0c26ec22111b83f106d72a55f611ec35962bcb65"
marqo_dir="${base}/models/marqo-nsfw-image-detection-384/${marqo_revision}"
nudenet_wheel_sha="5937dbd84e5d8e5de038f08ffea5a1bb50a08475776bf2b4795914ce0eaf0331"
nudenet_model_sha="c15d8273adad2d0a92f014cc69ab2d6c311a06777a55545f2c4eb46f51911f0f"

python3 -m venv --system-site-packages "${venv}"
"${venv}/bin/python" -m pip install --disable-pip-version-check 'timm==1.0.24'

temporary="$(mktemp -d)"
trap 'rm -rf -- "${temporary}"' EXIT
"${venv}/bin/python" -m pip download --no-deps --dest "${temporary}" 'nudenet==3.4.2'
wheel="$(find "${temporary}" -maxdepth 1 -type f -name 'nudenet-3.4.2-*.whl' -print -quit)"
printf '%s  %s\n' "${nudenet_wheel_sha}" "${wheel}" | sha256sum --check --status
mkdir -p "${nudenet_dir}"
WHEEL="${wheel}" TARGET="${nudenet_dir}/320n.onnx" "${venv}/bin/python" - <<'PY'
import os, zipfile
with zipfile.ZipFile(os.environ["WHEEL"]) as archive:
    data = archive.read("nudenet/320n.onnx")
with open(os.environ["TARGET"], "wb") as stream:
    stream.write(data)
PY
printf '%s  %s\n' "${nudenet_model_sha}" "${nudenet_dir}/320n.onnx" | sha256sum --check --status

mkdir -p "${marqo_dir}"
"${venv}/bin/python" - <<PY
from huggingface_hub import hf_hub_download
for filename in ("config.json", "model.safetensors"):
    hf_hub_download(
        repo_id="Marqo/nsfw-image-detection-384",
        filename=filename,
        revision="${marqo_revision}",
        local_dir="${marqo_dir}",
    )
PY

test -s "${marqo_dir}/config.json"
test -s "${marqo_dir}/model.safetensors"
printf '%s\n' "photo-safety runtime installed: ${venv}"
printf '%s\n' "NudeNet 320n: ${nudenet_dir}"
printf '%s\n' "Marqo NSFW 384: ${marqo_dir}"
