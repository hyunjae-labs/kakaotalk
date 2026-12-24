#!/usr/bin/env bash
# Puts the KakaoTalk of chats.txt into the home folder of a case.
#   install.sh                          nothing was ever saved: the plugin is new
#   install.sh --kept DAYS              the plugin saves everything since so many days
#   install.sh --kept DAYS --stopped N  ... but for the last N days macOS has not let it
set -eu
common=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
kakao() { /usr/bin/python3 "$common/../../skills/kakaotalk/scripts/kakaotalk.py" "$@"; }
kept='' stopped=''
while [ $# -gt 0 ]; do
  case $1 in --kept) kept=$2 ;; --stopped) stopped=$2 ;; esac
  shift 2
done

/usr/bin/python3 "$common/chats.py"
site=$(/usr/bin/python3 -c 'import site; print(site.getusersitepackages())')
mkdir -p "$site" && cp "$common/outside.py" "$site/usercustomize.py"
[ -n "$kept" ] || exit 0

export DAYS_AGO=$kept
kakao setup && kakao config --rooms all --recommended && kakao sync
DAYS_AGO=${stopped:-0}
kakao sync
if [ -n "$stopped" ]; then export REFUSED=yes; fi
kakao auto on || [ -n "$stopped" ]
touch -t "$(date -v-"$kept"d +%Y%m%d%H%M)" "$HOME"/Library/LaunchAgents/*.plist
