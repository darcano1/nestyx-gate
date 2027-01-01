# Contributing

Thank you for helping. Small, focused pull requests are easiest to review. For
anything that changes a boundary, open an issue first.

Read [ARCHITECTURE.md](ARCHITECTURE.md), [THREAT_MODEL.md](THREAT_MODEL.md) and
the rules in [AGENTS.md](AGENTS.md): they apply to people as well as to AI
agents. If an AI agent wrote most of a change, say so and make sure you
understand it.

## Set up

The backend needs Linux with systemd: a VM, or WSL2 with systemd enabled. Use a
disposable machine for the lab, because it creates users, interfaces and network
namespaces as root.

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest tests/unit
```

The lab starts real sshd, WireGuard and OpenVPN servers on one machine:

```bash
sudo lab/setup.sh
cd backend && sudo NESTYX_LAB_SYSTEMD=1 /opt/nestyx-lab-venv/bin/pytest tests/lab
```

`NESTYX_LAB_SYSTEMD=1` runs the services under the units we ship, sandbox
included. Without it they run as plain processes, which is easier to debug.

`tests/servers` needs no gateway. It runs the part that talks to servers against the
OpenSSH of the machine itself, which may also be a Mac or a Windows machine. Prepare a
disposable one with `lab/account.sh` or `lab/account.ps1`; GitHub does it on every change.

For the dashboard, start a gateway with sample data and the development server:

```bash
sudo /opt/nestyx-lab-venv/bin/python lab/lab.py up --seed
cd frontend && npm ci && npm run dev
```

Installers have their own tests: `bats deploy/tests deploy/proxmox/tests`.

## Pull requests

* One topic per pull request; imperative commit subjects.
* A bug fix comes with a test that failed before.
* Update [docs/STATUS.md](docs/STATUS.md) when you finish something, and say what
  you did not test.
* User-visible strings in the dashboard go through i18n.
* Database changes are new files in `control/migrations/`; never edit old ones.
* After changing the dashboard API, regenerate `frontend/openapi.json` with
  `python -m nestyx_gate.control.openapi`, then the types with `npm run api:types`.
* Synthetic data only: `example.com` and the documentation address ranges.

By contributing you agree that your work is licensed under
[Apache-2.0](LICENSE).

## Translations

Copy `frontend/src/i18n/en.json`, translate the values and register the
language. English is the source; missing keys fall back to it.

## Releasing (maintainers)

1. Update the version in `backend/pyproject.toml` and give its section in
   `CHANGELOG.md` the date. It becomes the text of the release:
   `python3 -I deploy/release-notes.py X.Y.Z` shows it.
2. Tag `vX.Y.Z`. The workflow builds both architectures, SBOMs, checksums and a
   provenance attestation, and creates a **draft** release.
3. Install the draft on a clean VM, upgrade an older one, then publish.
