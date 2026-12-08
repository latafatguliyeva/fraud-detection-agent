#!/bin/bash
# Open the local PaySim desk. No Dataiku.
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
  .venv/bin/python -m pip install --default-timeout=180 -r requirements.txt
fi
OLD="$(lsof -ti tcp:8501 -sTCP:LISTEN 2>/dev/null)"
if [[ -n "$OLD" ]]; then
  echo "An older copy of the desk is still running on http://127.0.0.1:8501 (process $OLD)."
  echo "Close the terminal it runs in (or press Ctrl+C there), or run:  kill $OLD"
  echo "Then run ./run_desk.sh again."
  exit 1
fi
echo "Opening the desk at http://127.0.0.1:8501"
exec .venv/bin/python -m streamlit run streamlit_app.py --server.headless true
