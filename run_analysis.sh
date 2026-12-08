#!/bin/bash
# Full local Spark job. Needs Java 17 (JAVA_HOME) and data/raw/paysim.csv.
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
  .venv/bin/pip install --default-timeout=180 -r requirements.txt
fi
if [[ -z "${JAVA_HOME:-}" ]]; then
  HOME_DIR="$(find "$PWD/.tools" -type d -name Home -print -quit 2>/dev/null || true)"
  if [[ -z "$HOME_DIR" ]]; then
    for candidate in \
      /opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home \
      /usr/local/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home
    do
      if [[ -x "$candidate/bin/java" ]]; then
        HOME_DIR="$candidate"
        break
      fi
    done
  fi
  if [[ -n "$HOME_DIR" ]]; then
    export JAVA_HOME="$HOME_DIR"
    export PATH="$JAVA_HOME/bin:$PATH"
  fi
fi
export PYSPARK_PYTHON="$PWD/.venv/bin/python"
exec "$PWD/.venv/bin/python" "$PWD/src/spark_analysis.py"
