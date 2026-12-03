#!/bin/sh
set +x
set -eu

[ "${1:-}" = get ] || exit 0
protocol=
host=
while IFS= read -r field && [ -n "$field" ]; do
  case "$field" in
    protocol=*) protocol=${field#protocol=} ;;
    host=*) host=${field#host=} ;;
  esac
done
[ "$protocol" = https ] && [ "$host" = git.dcunha.io ] || exit 0

token=$(cat /run/paseo-git-secret/FORGEJO_TOKEN)
[ -n "$token" ] || exit 1
printf 'username=Exikle\npassword=%s\n\n' "$token"
