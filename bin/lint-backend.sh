#!/bin/bash
# Lint checks
set -euxo pipefail

####################
###### Python ######
####################
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run vulture --exclude "*/.venv/*.py,*/.tox/*.py,*/node_modules/*.py,*/tests/*.py" .

#############################################
##### JSON, Markdown, Shell, TOML, YAML #####
#############################################
npm run lint
# Syntax and duplicate keys, which prettier doesn't check
for hook in check-json check-toml check-yaml; do
  uv run pre-commit run "$hook" --all-files
done
