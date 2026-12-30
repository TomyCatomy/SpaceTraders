# Supervisor: one command for a whole run

```
python -m scripts.supervise --symbol AGENT --faction COSMIC --token-file tokens/AGENT.token [--dir run-AGENT] [--port 8000]
```

The account token is read as `scripts.startup` reads it (`--account-token-file`, `$SPACETRADERS_ACCOUNT_TOKEN`, `.env`).
`--startup-config` / `--expand-config` are passed on.

Phases (kept in `DIR/supervise.json`): REGISTER (`scripts.startup --register-only`) -> STARTUP (`scripts.startup --hq`
against the supervised HQ until the gate is complete) -> HANDOVER -> EXPAND (`scripts.expand --hq`, which hauls) ->
DONE once the server's reset time (`GET /`) has come: everything is stopped.

- HQ is `python -m hq` on `DIR/run-AGENT.db`, 127.0.0.1 only; the agent token is passed in its environment. A port
  something else already answers on is refused.
- A process that ends is started again after 5 s, doubling to 5 min (reset by a run of 10 min). HQ is also restarted
  when `/health` fails 4 times in a row, after 5 min of grace.
- Handover: the survey rules are deleted (extraction ends). Everything else is expand's (`expand.md`, `growth.md`):
  watches, feeds, extraction; contracts and shuttles go on until shuttles are sold (`growth.md`).
- Output of each process: `DIR/logs/NAME.log`.
- Resume: run the same command again. Processes an earlier supervisor left running (recorded pids whose command line
  is still the same) are ended first. A lock file keeps two supervisors apart. Ctrl-C or SIGTERM stops the children
  (scripts first, then HQ).
- **What it cannot do:** survive the machine or container stopping, or start itself after it. Run it under something
  that does (systemd, a container restart policy, cron `@reboot`); the same command resumes. After a server reset it
  ends; a new run needs a new agent and a new `--dir`.
