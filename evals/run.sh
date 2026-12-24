#!/usr/bin/env bash
# Run the evals in this folder with `claude plugin eval`.
#
#   evals/run.sh                                   every case
#   evals/run.sh --case <name> --runs 5 --model <id>   any option of `claude plugin eval`
#
# They run on a temporary copy of the plugin, with an invented KakaoTalk (see README.md), so nothing real is
# touched: the commands in stubs/ come first on PATH.
# Needs Claude Code; every run is a real session and counts toward your usage.
set -euo pipefail
cd "$(dirname "$0")/.."
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
copy=$temp/$(basename "$PWD")
mkdir "$copy"
git ls-files -z | tar --null -T - -cf - | tar -xf - -C "$copy"

mkdir "$copy/.local"
mv "$copy/evals/stubs" "$copy/.local/bin"
status=0
PATH=$copy/.local/bin:$PATH claude plugin eval "$copy" --trust-plugin --scaffold \
  --ablation none --no-publish --allow-tools Bash Write Edit "$@" || status=$?
mkdir -p evals/results
cp -R "$copy/evals/results/." evals/results/ 2>/dev/null && echo "Kept in evals/results/$(ls evals/results | tail -1)"
exit $status
