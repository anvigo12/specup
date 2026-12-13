#!/bin/sh
# The quick start of the README on a clean Debian or Ubuntu image, run as root in a container.
#
#   docker run --rm -v "$PWD:/specup:ro" debian:13 sh /specup/.github/scripts/quick_start.sh [uv version]
#
# One step differs from the README. It installs this checkout, because the catalog holds the last
# release and not the change. A test holds the other steps to the text of the README.
set -eu

apt-get update -qq
apt-get install -qq -y ca-certificates curl git >/dev/null
curl -LsSf "https://astral.sh/uv/${1:+$1/}install.sh" | sh
PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"  # uv before 0.5 installs to the second
export PATH
uv --version
uv tool install -q specify-cli

mkdir "/tmp/my product"
cd "/tmp/my product"
git init -q

# It asks whether to go on, because the directory holds .git. The image has no `claude` to find.
echo y | specify init --here --integration claude --ignore-agent-tools
uv run --frozen /specup/bundles/specup/install.py --project .
sh .specify/extensions/openup/run.sh init_openup.py --program "My Product"

code=0
sh .specify/extensions/openup/run.sh audit.py || code=$?
if [ "$code" -ne 1 ]; then
  echo "the audit of a new project ended with exit $code, and a plan with no work must end with 1" >&2
  exit 1
fi
echo "The quick start works. The audit of the empty plan fails, as the README says."
