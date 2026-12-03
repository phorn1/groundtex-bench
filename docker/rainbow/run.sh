#!/bin/bash
# Run LaTeX Rainbow v1 and EditTrans's data_maker on the e-print mounted at
# /paper/$ARXIV_ID.gz. The compilation service runs in the background on
# port 8000; annotate.py writes its outputs to /paper/out. At the end, /paper
# goes to HOST_UID:HOST_GID (default root).
set -u

cd /opt/texannotate/texcompile/service
uvicorn main:app --host 127.0.0.1 --port 8000 > /dev/null 2>&1 &
for _ in $(seq 60); do
    curl -s -o /dev/null http://127.0.0.1:8000/ && break
    sleep 1
done

# No exec: timeout exits 125 when it becomes PID 1 under docker, so bash
# stays PID 1 and timeout runs as its child.
cd /opt/texannotate
PYTHONPATH=/opt/texannotate:/opt/EditTrans/data timeout "${RAINBOW_TIMEOUT:-4800}" \
    /opt/venv/bin/python /opt/annotate.py "/paper/${ARXIV_ID}.gz" /paper/out
status=$?
chown -R "${HOST_UID:-0}:${HOST_GID:-0}" /paper
exit $status
