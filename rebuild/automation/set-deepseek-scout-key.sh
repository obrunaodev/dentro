#!/usr/bin/env bash
set -euo pipefail
umask 077
directory="$HOME/.config/dentro-deepseek-scout"
mkdir -p -m 700 "$directory"
read -rsp 'DeepSeek scout API key: ' api_key </dev/tty
printf '\n' >/dev/tty
if ! [[ $api_key =~ ^[A-Za-z0-9_-]{12,256}$ ]]; then
    echo 'Invalid key format' >&2
    exit 1
fi
pending=$(mktemp "$directory/.key.XXXXXX")
printf '%s\n' "$api_key" > "$pending"
unset api_key
mv -f "$pending" "$directory/api-key"
echo 'DeepSeek scout key saved with mode 600.'
