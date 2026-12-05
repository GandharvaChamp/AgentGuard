#!/usr/bin/env bash
# Regenerate Pydantic v2 models from the frozen contract. Run after ANY change to contracts/openapi.yaml.
# Needs: pip install datamodel-code-generator
set -euo pipefail
cd "$(dirname "$0")/.."
datamodel-codegen \
  --input contracts/openapi.yaml \
  --input-file-type openapi \
  --output-model-type pydantic_v2.BaseModel \
  --use-annotated \
  --target-python-version 3.12 \
  --disable-timestamp \
  --output backend/api_models/models.py
python scripts/export_schemas.py
echo "models + JSON schemas regenerated"
