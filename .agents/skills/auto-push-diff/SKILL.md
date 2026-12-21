---
name: auto-push-diff
description: >-
  Check the current Git repository for uncommitted changes or unpushed commits,
  safely commit changes (excluding secret .env files), and push to the remote
  GitHub branch. Use this skill when the user asks to sync/push workspace diffs,
  or when triggered by the daily midnight (00:00) scheduled auto-push job.
---

# Auto Push Diff

Automatically checks the repository for diffs, commits them with a timestamped message, and pushes to the configured GitHub remote (`origin`).

## Safety Rules

1. Never stage or push `.env` or `.env.*` secret files (except `.env.example`).
2. Never use interactive prompts (`GIT_TERMINAL_PROMPT=0`) so unattended runs never hang.
3. If there are no local diffs and no unpushed commits, exit cleanly without creating empty commits.
4. Never force-push (`--force`). If the remote has diverged, stop and report the error.

## Steps

1. Run the helper script from the repository root:
   ```bash
   bash .agents/skills/auto-push-diff/scripts/auto_push.sh
   ```
   Script location: [auto_push.sh](./scripts/auto_push.sh)

2. Verify the output:
   - **No changes**: reports that the working tree is clean and up to date with upstream.
   - **Changes pushed**: reports the commit hash, summary, and target remote branch.
   - **Failure**: reports the exact reason (e.g., missing GitHub credentials, diverged branch, or blocked secret file) without leaking secrets.

## Scheduled Execution

This skill is designed to be invoked daily at `00:00` (`CST +0800`) via the Antigravity `schedule` daemon cron (`0 0 * * *`).
