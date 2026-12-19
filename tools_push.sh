#!/usr/bin/env bash
# Push the commit just made. If another run or a code change got in first, put our commit on top of it and try again.
# In a rebase "theirs" is the commit being replayed, so the data this run has just built wins.
set -euo pipefail
branch="${1:-main}"
for n in 1 2 3; do
  if git push origin "HEAD:$branch"; then exit 0; fi
  echo "push refused, rebasing (try $n)"
  git pull --rebase --autostash -X theirs origin "$branch"
done
git push origin "HEAD:$branch"
