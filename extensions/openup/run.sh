#!/bin/sh
# Run one SpecUP script with the packages that uv.lock names. The system Python does not change.
#
#   sh .specify/extensions/openup/run.sh audit.py --json
#
# The exit code is the script's: 0 pass, 1 a governance failure, 2 could not evaluate. uv itself
# exits 1 when it cannot get a package, and a workflow reads 1 as a gate that failed. So the
# packages are prepared first, and a failure there is 2 (NON-FR-CORE-0002).
#
# It makes no virtual environment in the project. uv keeps the packages in its own cache, so the
# first run needs the network and the next ones do not.
set -u

here=$(dirname "$0")
script=${1:-}

# Say why the script did not start, and exit 2. The file that `--out` names gets an ERROR record,
# because a verdict of an earlier run must not survive this one (NON-FR-CORE-0003).
refuse() {
  message=$1
  shift
  echo "ERROR: $message" >&2
  out=
  while [ $# -gt 0 ]; do
    case $1 in
      --out=*) out=${1#--out=}; break ;;
      --out) out=${2:-}; break ;;
    esac
    shift
  done
  if [ -n "$out" ]; then
    { mkdir -p "$(dirname "$out")" \
      && printf '{\n  "validator": "%s",\n  "status": "ERROR",\n  "error": "%s"\n}\n' \
        "$(escape "$script")" "$(escape "$message")" > "$out.$$.tmp" \
      && mv "$out.$$.tmp" "$out"; } || echo "ERROR: could not write the verdict to --out" >&2
  fi
  exit 2
}

escape() {
  printf %s "$1" | tr '\000-\037' ' ' | sed 's/[\\"]/\\&/g'
}

case $script in
  "" | -* | */*) refuse "name a script of $here/scripts/python, such as audit.py" "$@" ;;
esac
[ -f "$here/scripts/python/$script" ] || refuse "$here/scripts/python has no $script" "$@"
command -v uv >/dev/null 2>&1 \
  || refuse "uv is not on the PATH. See https://docs.astral.sh/uv/getting-started/installation/" "$@"

uv run --quiet --isolated --frozen --project "$here" python -c "" \
  || refuse "uv could not prepare the packages that $here/uv.lock names" "$@"
shift
exec uv run --quiet --isolated --frozen --offline --project "$here" \
  python -E -s "$here/scripts/python/$script" "$@"
