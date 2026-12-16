#!/bin/sh
# Tell the phone (through ntfy) that a GAPA job failed. Run by gapa-alert@.service as root, e.g.
#   gapa-alert@gapa-update.service.service  ->  sh alert.sh gapa-update.service
# Uses plain curl, not the Python app, so it still works when a failed update broke the app's libraries.
set -eu
unit=$1
url_file=/etc/gapa/ntfy_url
token_file=/etc/gapa/ntfy_token

if [ ! -s "$url_file" ]; then
    echo "ntfy is not set up ($url_file is missing): can't send an alert about $unit" >&2
    exit 0
fi

# The topic URL and token go in through stdin, so they never appear in the process list
{
    printf 'url = "%s"\n' "$(cat "$url_file")"
    if [ -s "$token_file" ]; then
        printf 'header = "Authorization: Bearer %s"\n' "$(cat "$token_file")"
    fi
} | curl --silent --show-error --fail --max-time 30 --config - \
    -H "Title: GAPA: $unit failed" \
    -H "Priority: high" \
    -H "Tags: warning" \
    -d "$unit failed on $(hostname). On the server run: journalctl -u $unit -n 50" >/dev/null
echo "Sent an ntfy alert about $unit"
