#!/usr/bin/env bash
set -euo pipefail

export GIT_TERMINAL_PROMPT=0
export GIT_ASKPASS=/bin/true

REPO_ROOT="$(git rev-parse --show-toplevel)"
cd "$REPO_ROOT"

BRANCH="$(git symbolic-ref --short HEAD 2>/dev/null || echo main)"
REMOTE="origin"

if ! git config --get "remote.${REMOTE}.url" >/dev/null 2>&1; then
  echo "ERROR: Git remote '$REMOTE' is not configured." >&2
  exit 1
fi

STATUS_OUTPUT="$(git status --porcelain)"
HAS_DIFF=0
if [ -n "$STATUS_OUTPUT" ]; then
  HAS_DIFF=1
fi

if [ "$HAS_DIFF" -eq 1 ]; then
  git add -A

  # Safety guard: refuse to commit secret .env files (allow .env.example)
  SECRET_FILES="$(git diff --cached --name-only | grep -E '(^|/)\.env($|\.)' | grep -vE '(^|/)\.env\.example$' || true)"
  if [ -n "$SECRET_FILES" ]; then
    git reset -q
    echo "ERROR: Refusing to commit secret env files:" >&2
    echo "$SECRET_FILES" >&2
    exit 2
  fi

  if ! git diff --cached --quiet; then
    CHANGED_COUNT="$(git diff --cached --name-only | wc -l | tr -d ' ')"
    TIMESTAMP="$(date '+%Y-%m-%d %H:%M:%S')"
    git commit -m "chore: auto-sync ${TIMESTAMP} (${CHANGED_COUNT} files)"
  fi
fi

# Determine whether there are commits to push
NEED_PUSH=0
if ! git rev-parse --verify HEAD >/dev/null 2>&1; then
  echo "No commits in repository; nothing to push."
  exit 0
fi

if git rev-parse --abbrev-ref --symbolic-full-name "@{u}" >/dev/null 2>&1; then
  AHEAD_COUNT="$(git rev-list --count "@{u}..HEAD")"
  if [ "$AHEAD_COUNT" -gt 0 ]; then
    NEED_PUSH=1
  fi
else
  NEED_PUSH=1
fi

if [ "$NEED_PUSH" -eq 0 ]; then
  echo "No diff or unpushed commits on '$BRANCH'; skipped push."
  exit 0
fi

git push -u "$REMOTE" "$BRANCH" </dev/null
echo "Pushed '$BRANCH' to '$REMOTE' successfully ($(git rev-parse --short HEAD))."
