"""Entry point. Imports are local so each process loads only its own code."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from . import __version__
from .common.config import load


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nestyx-gate", description="Infrastructure access gateway for AI agents"
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config", type=Path, help="path of gate.toml")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    serve = commands.add_parser("serve", help="run one component in the foreground")
    serve.add_argument("component", choices=("control", "mcp", "executor", "netd"))

    init = commands.add_parser("init", help="create configuration, keys and certificate")
    init.add_argument("--host", action="append", default=[], help="name or address clients use; repeatable")
    commands.add_parser("migrate", help="update the database schema")
    commands.add_parser("setup-token", help="print the token for creating the first administrator")
    commands.add_parser("doctor", help="check the installation")

    backup = commands.add_parser("backup", help="create an encrypted backup")
    backup.add_argument("action", choices=("create",))
    backup.add_argument("file", type=Path)
    backup.add_argument("--passphrase-file", type=Path)
    restore = commands.add_parser("restore", help="restore an encrypted backup")
    restore.add_argument("file", type=Path)
    restore.add_argument("--passphrase-file", type=Path)
    restore.add_argument(
        "--keep-config", action="store_true", help="keep this machine's gate.toml and certificate"
    )

    vault = commands.add_parser("vault", help="credential store")
    vault.add_argument("action", choices=("rotate-key",))
    tls = commands.add_parser("tls", help="certificate")
    tls.add_argument("action", choices=("renew",))
    tls.add_argument("--host", action="append", default=[], help="replace the names in the certificate")
    admin = commands.add_parser("admin", help="dashboard accounts")
    admin.add_argument("action", choices=("reset-password",))
    admin.add_argument("username")
    return parser


def main() -> None:
    args = _parser().parse_args()
    if args.config:
        os.environ["NESTYX_GATE_CONFIG"] = str(args.config)
    logging.basicConfig(
        level=os.environ.get("NESTYX_GATE_LOG_LEVEL", "INFO").upper(),
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    config = load()

    if args.command == "serve":
        if args.component == "netd":
            from .netd.server import main as netd

            netd(config.socket("netd"), config.users.uid("executor"), config.users.openvpn)
            return
        if os.geteuid() == 0:
            sys.exit(f"nestyx-gate: refusing to run '{args.component}' as root")
        if args.component == "control":
            from .control.app import main as control

            control(config)
        elif args.component == "mcp":
            from .mcp.server import main as mcp

            mcp(config)
        else:
            from .executor.service import main as executor

            executor(config)
        return

    import dataclasses

    from . import admin

    try:
        match args.command:
            case "init":
                admin.init(config, args.host)
            case "migrate":
                admin.migrate(config)
            case "setup-token":
                admin.setup_token(config)
            case "doctor":
                sys.exit(admin.doctor(config))
            case "backup":
                admin.create_backup(config, args.file, args.passphrase_file)
            case "restore":
                admin.restore_backup(config, args.file, args.passphrase_file, args.keep_config)
            case "vault":
                admin.rotate_key(config)
            case "tls":
                if args.host:
                    config = dataclasses.replace(config, public_hosts=tuple(args.host))
                    print("Remember to list the same names in public_hosts in gate.toml.")
                admin.renew_tls(config)
            case "admin":
                admin.reset_password(config, args.username)
    except (admin.AdminError, FileNotFoundError, PermissionError, RuntimeError) as exc:
        sys.exit(f"nestyx-gate: {exc}")


if __name__ == "__main__":
    main()
