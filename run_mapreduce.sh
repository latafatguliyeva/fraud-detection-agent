#!/bin/bash
# The same analysis as classic MapReduce jobs (mrjob local runner), to compare with Spark. Needs data/raw/paysim.csv.
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
  .venv/bin/pip install --default-timeout=180 -r requirements.txt
fi
exec "$PWD/.venv/bin/python" "$PWD/src/mapreduce_analysis.py" "$@"
