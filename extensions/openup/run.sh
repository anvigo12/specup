#!/bin/sh
# Run one SpecUP script with the packages that uv.lock names. The system Python does not change.
#
#   sh .specify/extensions/openup/run.sh audit.py --json
#
# The exit code is the script's: 0 pass, 1 a governance failure, 2 could not evaluate. uv itself
# exits 1 when it cannot get a package, and a workflow reads 1 as a gate that failed. So the
# packages are prepared first, and a failure there is 2 (NON-FR-CORE-0002). uv before 0.5.25 also
# exits 1 when a signal ends the script, so the launcher refuses it.
#
# It makes no virtual environment in the project. uv keeps the packages in its own cache, so the
# first run needs the network and the next ones do not.
set -u

here=$(dirname "$0")
script=${1:-}

# Say why the script did not start, and exit 2. The file that `--out` names gets an ERROR record,
# because a verdict of an earlier run must not survive this one (NON-FR-CORE-0003).
refuse() {
  echo "ERROR: $1" >&2
  record "$@" || echo "ERROR: could not write the verdict to --out" >&2
  exit 2
}

# Put an ERROR record with the message $1 in the file that `--out` names, if a later argument names one.
record() {
  message=$1
  shift
  out=
  while [ $# -gt 0 ]; do
    case $1 in
      --out=*) out=${1#--out=}; break ;;
      --out) out=${2:-}; break ;;
    esac
    shift
  done
  case $out in "" | /*) ;; *) out=./$out ;; esac
  [ -z "$out" ] || {
    [ ! -d "$out" ] && mkdir -p "$(dirname "$out")" \
      && printf '{\n  "validator": "%s",\n  "status": "ERROR",\n  "error": "%s"\n}\n' \
        "$(escape "$script")" "$(escape "$message")" > "$out.$$.tmp" \
      && replace "$out.$$.tmp" "$out"
  }
}

# A link stays a link, and the file that it names gets the record, as the scripts do it.
replace() {
  if [ -L "$2" ]; then cat "$1" > "$2" && rm "$1"; else mv "$1" "$2"; fi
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

version=$(uv --version)
release=${version%% (*}
case ${release%%+*} in
  "uv 0."[0-4].* | "uv 0.5."[0-9] | "uv 0.5."1[0-9] | "uv 0.5."2[0-4])
    refuse "$version is too old. The launcher needs uv 0.5.25 or later" "$@" ;;
esac
grep -q '^if __name__ == "__main__":' "$here/scripts/python/$script" \
  || refuse "$script is a module of the engine and not a command" "$@"

# The last line must find each package in the cache, so the cache must stay after this step. The
# other three variables stop every run of this command.
unset UV_NO_CACHE UV_NO_SYNC UV_NO_PROJECT UV_LOCKED
prepare() {
  uv run --quiet --isolated --frozen "$@" --project "$here" python -E -s -c ""
}
prepare --offline 2>/dev/null || { prepare && prepare --offline; } \
  || refuse "uv could not prepare the packages that $here/uv.lock names" "$@"

# The script replaces this record with its verdict. The record stays when the script does not
# finish, or when uv exits 1 because its cache lost a package after the step above. Then no verdict
# of an earlier run stays either, and record_override.py refuses a record that is not FAIL.
record "$script did not give a verdict: it did not start, or it did not finish" "$@" 2>/dev/null
shift
exec uv run --quiet --isolated --frozen --offline --project "$here" \
  python -E -s "$here/scripts/python/$script" "$@"
