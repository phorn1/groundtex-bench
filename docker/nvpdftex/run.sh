#!/bin/sh
# Run NVpdftex on the paper mounted at /paper. The main tex file comes from
# the MAIN_TEX environment variable when set, else from 00README.json
# (usage == toplevel), else the first .tex with a \documentclass.
set -u

main_tex="${MAIN_TEX:-}"
if [ -z "$main_tex" ] && [ -f /paper/00README.json ]; then
    main_tex=$(python3 -c "
import json
for source in json.load(open('/paper/00README.json')).get('sources', []):
    if source.get('usage') == 'toplevel':
        print(source['filename'])
        break
")
fi
if [ -z "$main_tex" ]; then
    main_tex=$(grep -l '\\documentclass' /paper/*.tex 2>/dev/null | head -1)
    main_tex=${main_tex##*/}
fi
if [ -z "$main_tex" ]; then
    echo "no main tex file found in /paper" >&2
    exit 1
fi

# No exec: timeout exits 125 when it becomes PID 1 under docker, so sh
# stays PID 1 and timeout runs as its child.
timeout "${NVPDFTEX_TIMEOUT:-3600}" python3 /opt/process_latex.py "/paper/$main_tex"
