# Upgrade, rollback and backup

## Upgrade

Download and verify the new release as in [installation.md](installation.md),
extract it, then run its installer:

```bash
sudo ./nestyx-gate-<version>-linux-<arch>/install.sh upgrade
```

1. The new release is built next to the running one.
2. `mcp`, `control` and `executor` stop, and both databases are copied to
   `/var/lib/nestyx-gate/upgrade-backups/`.
3. Migrations run, `current` switches atomically and all services restart,
   including `netd`, which tears down active tunnels.
4. If migration, start or health check fails, the previous release and databases
   are restored automatically and the command exits with an error.

Plan for a short outage. Detached jobs keep running on their servers and are
reattached. The last three releases and database copies are kept.

## Rollback

```bash
sudo /opt/nestyx-gate/current/install.sh rollback
```

This returns to the release you upgraded from **and to its databases**:
everything recorded after the upgrade is lost from the live system, including
audit records and new or changed servers, secrets, agents and revocations.
Review revoked tokens afterwards. The state before the rollback is kept in
`upgrade-backups/`. Rollback is refused if there is no matching copy, or if the
master key was rotated after the upgrade.

Do not roll back by moving the `current` link yourself: an older program may not
read a newer database.

## Backup and restore

The upgrade copies are not a backup: they are on the same disk.

```bash
sudo nestyx-gate backup create /root/nestyx-$(date +%F).ngbak
```

The command asks for a passphrase (or reads `--passphrase-file` or standard
input) and writes an encrypted file. Copy it off the host and store the
passphrase separately. Without it the backup cannot be read.

Restore on a host with Nestyx Gate installed:

```bash
sudo systemctl stop nestyx-gate-mcp nestyx-gate-control nestyx-gate-executor
sudo nestyx-gate restore /root/nestyx-2026-12-30.ngbak
sudo systemctl start nestyx-gate-executor nestyx-gate-control nestyx-gate-mcp
sudo nestyx-gate doctor
```

Test a restore on a separate machine before you need it.

## Keys and certificate

```bash
sudo systemctl stop nestyx-gate-executor
sudo nestyx-gate vault rotate-key
sudo systemctl start nestyx-gate-executor

sudo nestyx-gate tls renew --host gate.example.com
sudo systemctl restart nestyx-gate-control nestyx-gate-mcp
```

Take a new backup after rotating the master key. Rotation protects the live vault
only: whoever has the old key can still read old backups and the copies in
`upgrade-backups/`. If the old key may have leaked, delete those and replace the
credentials on the servers too.
