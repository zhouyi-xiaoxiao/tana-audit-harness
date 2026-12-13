#!/usr/bin/env bash
# Leak check: scan tracked files for home paths, private IPs and credential-like strings.
# Exits 1 on any hit. Patterns are assembled from fragments and this script excludes
# itself, so it never matches its own source.
set -euo pipefail

cd "$(dirname "$0")/.."
SELF="scripts/leak_check.sh"

if git rev-parse --is-inside-work-tree >/dev/null 2>&1 && [ -n "$(git ls-files | head -n 1)" ]; then
  FILES=$(git ls-files)
else
  # Not a git checkout yet (or nothing tracked): scan the source tree instead.
  FILES=$(find . -type f \
    -not -path './.git/*' -not -path './.venv/*' -not -path '*/__pycache__/*' \
    -not -path './.pytest_cache/*' -not -path '*.egg-info/*' -not -path './build/*' \
    -not -path './dist/*' | sed 's|^\./||')
fi

U="Us""ers"; H="ho""me"
PATTERNS=(
  "/${U}/"                                                  # macOS home paths
  "/${H}/[a-z]"                                             # Linux home paths
  "(^|[^0-9.])10\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}"       # RFC1918 10/8
  "(^|[^0-9.])192\.168\.[0-9]{1,3}\.[0-9]{1,3}"             # RFC1918 192.168/16
  "(^|[^0-9.])172\.(1[6-9]|2[0-9]|3[01])\.[0-9]{1,3}\.[0-9]{1,3}"  # RFC1918 172.16/12
  "(^|[^0-9.])100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]{1,3}\.[0-9]{1,3}"  # CGNAT 100.64/10
  "s""k-[A-Za-z0-9_-]{16,}"                                 # sk- style API keys
  "BEGIN [A-Z ]*PRIV""ATE KEY"                              # private key blocks
  "gh""p_[A-Za-z0-9]{20,}"                                  # GitHub tokens
  "gh[ousr]""_[A-Za-z0-9]{30,}"
  "[Bb]ea""rer [A-Za-z0-9._~+/=-]{20,}"                     # bearer tokens
  "xox[abposr]""-[A-Za-z0-9-]{10,}"                         # chat-workspace tokens
  "AK""IA[0-9A-Z]{16}"                                      # cloud access key ids
)

hits=0
while IFS= read -r f; do
  [ -z "$f" ] && continue
  [ "$f" = "$SELF" ] && continue
  [ -f "$f" ] || continue
  for p in "${PATTERNS[@]}"; do
    if out=$(grep -nIE -- "$p" "$f" 2>/dev/null); then
      while IFS= read -r line; do
        echo "LEAK? ${f}:${line%%:*}: matches /${p}/"
      done <<<"$out"
      hits=$((hits + 1))
    fi
  done
done <<<"$FILES"

n=$(printf '%s\n' "$FILES" | grep -c . || true)
if [ "$hits" -gt 0 ]; then
  echo "leak_check: FAILED (${hits} pattern hit(s) across ${n} file(s))"
  exit 1
fi
echo "leak_check: OK (${n} file(s) scanned, 0 hits)"
