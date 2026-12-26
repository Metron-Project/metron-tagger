#!/bin/bash
# Fix common linting errors
set -euxo pipefail

################
# Ignore files #
################
bin/sortignore.sh

####################
###### Python ######
###################
uv run ruff check --fix .
uv run ruff format .

#############################################
##### JSON, Markdown, Shell, TOML, YAML #####
#############################################
npm run fix

###################
###### Shell ######
###################
#shellharden --replace ./**/*.sh
