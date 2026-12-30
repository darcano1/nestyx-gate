# Community Scripts proposal (draft)

**These files are a proposal. They have not been submitted to, reviewed by or
accepted by Proxmox Community Scripts, and they have never been run.** Use the
installers in [`../proxmox`](../proxmox) instead.

Target repository: [community-scripts/DevScripts](https://github.com/community-scripts/DevScripts)
(formerly ProxmoxVED), where new scripts start. The layout follows its
`AGENTS.md`, its pull request template and existing scripts as read on
2026-12-30. The engine lives in
[community-scripts/core](https://github.com/community-scripts/core) and changes
often: re-read the current guides before submitting.

| File | Destination |
| --- | --- |
| `ct/nestyx-gate.sh` | `ct/nestyx-gate.sh` |
| `install/nestyx-gate-install.sh` | `install/nestyx-gate-install.sh` |
| `json/nestyx-gate.json` | `json/nestyx-gate.json` |

## Blocking before any submission

* The pull request template requires an application at least 6 months old, with
  1,000 or more GitHub stars and published release tarballs. Nestyx Gate does
  not meet the first two today.
* `categories` is `[0]`, a placeholder: take the id from their category list.
* `logo` is empty.
* Test on a real Proxmox VE host.

## Deviations to declare in the pull request

* Python is installed by the project's `install.sh` (a venv from hash-pinned
  wheels), not with `setup_uv`.
* The release checksum is not verified by the deploy helper; `install.sh` only
  checks the manifest inside the archive.
* The template asks for disclosure of AI assistance, and their `AGENTS.md`
  requires review by the author before submitting. These drafts were written by
  an AI agent.
