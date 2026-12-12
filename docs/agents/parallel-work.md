# Parallel work in worktrees

How multi-agent skills (`implement-spec` and similar) run in this repo. The
CLAUDE.md rules on branches and commits shape the protocol.

## Integration branch

The integration branch is the current branch, usually `main`. Create no
integration branch and open no PR.

## Implementer subagents

- Each runs in its own worktree. First it compares `git log -1` with the main
  checkout's current branch tip and runs `git reset --hard <that branch>` if they
  differ: worktrees branch from `origin/main`, which lags when the branch is
  unpushed.
- `.env` is copied in by `.worktreeinclude`. `uv run` builds the worktree's own
  `.venv`; its `VIRTUAL_ENV` mismatch warning is harmless.
- Tests run against a test database of their own:
  `POSTGRES_DB=hive_decide_wt<NN> uv run pytest`, with `<NN>` the ticket number.
  pytest-django derives the test database from `POSTGRES_DB`, so parallel runs
  stay apart.
- Implementers leave their changes uncommitted in the worktree and report the
  files changed.

## Main session

- Copy each implementer's files onto the integration branch and rerun the
  checks; this replaces the merger subagent.
- After code review and the thesis notes step (`docs/agents/thesis.md`), show
  the proposed commits (one per ticket) and wait for confirmation.
- Remove the worktrees and their `worktree-agent-*` branches at the end.
