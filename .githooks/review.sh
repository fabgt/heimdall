#!/bin/sh
# Thin wrapper: find Python 3.9+ and run .githooks/review.py (which does all the work).
#
#   sh .githooks/review.sh manual <base|-> <head> [deep|triage]   review a range on demand
#   sh .githooks/review.sh hook post-commit <sha>                 used by the post-commit hook
#   sh .githooks/review.sh hook pre-push <remote>                 used by the pre-push hook (refs on stdin)
#
# If no suitable Python is found, prints a warning and exits 0 (never blocks git).

hooks_dir=$(dirname "$0")

for candidate in python3 python "py -3"; do
  # shellcheck disable=SC2086  # "py -3" must split
  if $candidate -c "import sys; sys.exit(sys.version_info < (3, 9))" >/dev/null 2>&1; then
    py=$candidate
    break
  fi
done
if [ -z "${py:-}" ]; then
  echo "review: Python 3.9+ not found; review skipped." >&2
  exit 0
fi

if [ "${1:-}" = "hook" ]; then
  # shellcheck disable=SC2086
  exec $py "$hooks_dir/review.py" "$@"
fi

event=${1:?usage: review.sh <event> <base|-> <head> [deep|triage]}
base=${2:?base}
head=${3:?head}
mode=${4:-deep}
# shellcheck disable=SC2086
exec $py "$hooks_dir/review.py" run "$event" "$base" "$head" --mode "$mode"
