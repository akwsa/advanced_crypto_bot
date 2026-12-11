# DryRun equity and circuit-breaker audit

The previous guard added gross open position value to the unchanged paper
seed. A paper position worth Rp4,364,327 could raise the old metric from
Rp10,000,000 to Rp14,364,327 and a flat exit could look like a 30.4% loss.
Separately, /start could overwrite the stored account balance. A matching
alert is not proof that either path occurred in production.

## Safe operation

- The audited ledger epoch uses baseline equity + net realized P/L + remaining
  paper unrealized P/L less allocated entry fees. Paper and real positions
  are not interchangeable. A bounded price-data failure defers the check;
  a subsequent valid reading can pass without clearing a persisted halt.
- Fresh accounts without historical runtime state can initialize a verified
  empty ledger. A legacy peak, trade, or pending order is **not** a trustworthy
  baseline. The new check holds new AutoTrade activity for that account rather
  than resetting any balance or peak.
- A verified 10% drawdown and an operator pause persist across restart.
  /reset_drawdown is paper-only and restricted to the triggering admin; it
  deliberately leaves the operator pause set. /start_trading is separate.
- /sync is admin-only and cannot import exchange history into DryRun.
  /emergency_stop closes only paper rows in DryRun. In real mode it halts
  AutoTrade without sending new sell/cancel requests: verify current orders
  and holdings directly in Indodax. Scalper remains a separate lane.
- Numeric /cancel cannot treat a local SQLite row ID as an exchange order ID.
  Use Indodax for cancellation of a single order. A Scalper reset in real
  mode refuses if an exchange check failed, if open orders exist, or if local
  positions are still tracked.

## Before deploying to an existing account

1. Verify VPS commit, service mode, and confirm the account whose alert fired.
   Keep its current hold. Take a consistent SQLite backup before migration.
2. On a read-only connection, run from the project directory:

   ```bash
   python -m scripts.audit_dryrun_equity --db /path/to/snapshot.sqlite --user-id <verified-user-id>
   ```

   The output preserves the old seed/peak and counts confidently tagged paper
   records; it does not write or trade. Reconcile retained rows, paper/real
   source, close/partial-close timestamps, and older backups. Retention,
   previous data resets, and incorrect historical P/L can prevent a complete
   reconstruction.
3. Do not declare an existing account ready or adopt a new baseline until the
   account has a reconciled checkpoint and reviewed risk status. This patch
   does not include a command that overwrites a legacy balance or peak.
