#!/usr/bin/env bash
set -euo pipefail

base="${HOME}/.local/share/image-library"
venv="${base}/venvs/text-scan"
det_revision="61323801669c338b7891481ec7bac61ce31b576a"
rec_revision="50c7eacafc52fa7bcf4194e8cd08e46f8558504b"
det_dir="${base}/models/pp-ocrv6-medium/det/${det_revision}"
rec_dir="${base}/models/pp-ocrv6-medium/rec/${rec_revision}"

python3 -m venv "${venv}"
"${venv}/bin/python" -m pip install --disable-pip-version-check \
  'paddleocr==3.7.0' \
  'paddlex==3.7.2' \
  'onnxruntime-gpu[cuda,cudnn]==1.26.0' \
  'pillow==12.3.0' \
  'huggingface-hub==1.26.0'

"${venv}/bin/hf" download PaddlePaddle/PP-OCRv6_medium_det_onnx \
  inference.onnx inference.json inference.yml \
  --revision "${det_revision}" \
  --local-dir "${det_dir}"

"${venv}/bin/hf" download PaddlePaddle/PP-OCRv6_medium_rec_onnx \
  inference.onnx inference.json inference.yml \
  --revision "${rec_revision}" \
  --local-dir "${rec_dir}"

test -s "${det_dir}/inference.onnx"
test -s "${rec_dir}/inference.onnx"
printf '%s\n' "text-scan runtime installed: ${venv}"
printf '%s\n' "PP-OCRv6-medium models installed under: ${base}/models/pp-ocrv6-medium"
