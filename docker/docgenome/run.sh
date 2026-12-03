#!/bin/bash
# Run DocGenome on the paper mounted at /paper. The main tex file comes from
# 00README.json (usage == toplevel) when present, else the first .tex with a
# \documentclass. main.py chdirs into the paper directory, so the path passed
# to --file_name must be absolute.
set -u

main_tex=""
if [ -f /paper/00README.json ]; then
    main_tex=$(/opt/venv/bin/python -c "
import json
for source in json.load(open('/paper/00README.json')).get('sources', []):
    if source.get('usage') == 'toplevel':
        print(source['filename'])
        break
")
fi
if [ -z "$main_tex" ]; then
    main_tex=$(grep -l '\\documentclass' /paper/*.tex 2>/dev/null | head -1 | xargs -r basename)
fi
if [ -z "$main_tex" ]; then
    echo "no main tex file found in /paper" >&2
    exit 1
fi

# No exec: timeout exits 125 when it becomes PID 1 under docker, so bash
# stays PID 1 and timeout runs as its child.
timeout "${DOCGENOME_TIMEOUT:-3600}" \
    /opt/venv/bin/python /opt/DocGenome/DocParser/main.py --file_name "/paper/$main_tex"
