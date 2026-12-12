# Changelog

All notable changes to this project are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]


## [1.0.1] — 2026-12-12

### Fixed

- **`bssh ping` / `bssh health` now probe IPv6 hosts.** Availability checks
  resolve the host with `getaddrinfo` and try every address (IPv4 and IPv6)
  in order, instead of an IPv4-only socket that reported DNS error for a
  host with only AAAA records.
- **Password clipboard works without a clipboard helper.** When pyperclip
  finds no mechanism (common on minimal Linux installs without
  wl-clipboard/xclip/xsel), the password is delivered with the OSC 52
  terminal escape on real TTYs, instead of falling straight through to the
  `show-pass` hint. Captured (non-TTY) output is never polluted.
- **Missing-ssh install hint on BSD.** FreeBSD and friends now get a
  `pkg install openssh-portable` hint instead of Linux apt/dnf/pacman
  instructions.


## [1.0.0] — 2026-12-12

First stable release. The CLI surface, the query grammar, the stored
profile, the JSON store format and the exit-code contract are now stable:
breaking changes will wait for a major version and be called out in this
file. Requires **Python 3.12+** and an OpenSSH client, as before.

### Security

- **No more silent plaintext fallback.** When encryption is enabled and a
  password cannot be encrypted (SSH key missing or unreadable), the save
  now aborts with a clear error and the previous `servers.json` is left
  untouched. Releases before 1.0.0 suppressed the encryption error and
  wrote the password in the clear while `settings.json` still claimed
  encryption was on.
- **Corrupt `settings.json` fails loudly.** A settings file that exists
  but cannot be parsed (or is not a JSON object) aborts the command with
  exit 1 and recovery guidance, instead of silently reverting to defaults
  — which disabled encryption and minted a fresh salt, orphaning every
  stored ciphertext.
- **`bssh export` no longer downgrades silently.** If re-encryption for an
  encrypted export fails, the export aborts with exit 1 and writes no
  file, instead of writing plaintext passwords into a file whose metadata
  claimed `passwords_encrypted: true`.

### Added

- **`bssh --version`** prints the installed version
  (`better-ssh 1.0.0`) and exits 0.
- **`bssh exec --max-concurrency N`** (default 20) caps how many `ssh`
  processes run at once, so a fleet-wide sweep cannot exhaust local file
  descriptors or hit every host simultaneously.

### Changed

- **`servers.json` and `settings.json` are written atomically** (temp file
  in the same directory, fsync, then replace), so a crash or power loss
  mid-save can no longer leave a truncated store behind.
- Dead configuration removed: the duplicated `[tool.pytest.ini_options]`
  and `[tool.coverage]` blocks in `pyproject.toml` were silently ignored
  (`pytest.ini` and `.coveragerc` are the live files) and are gone, so
  there is one place to look for each tool's settings.
- Documentation corrected: the 0.2.0 entry below claimed `bssh put`/`get`
  used `BatchMode=yes`; they never did, and still prompt for a password
  like `connect` does. The README already described this correctly.


## [0.3.0] — 2026-04-25

### Added

- **`bssh sftp <query>`** — interactive SFTP session against a saved server.
  Drops you into the `sftp>` prompt with the server's full profile applied
  (port, key, cert, jump chain, keep-alive) and honors pre/post-connect hooks
  the same way `bssh connect` does. Fills the gap between `bssh put`/`get`
  (one-shot, known path) and raw `sftp user@host -P port -i key -J jump`
  (retype everything). `--copy/--no-copy` flag mirrors `bssh connect`.

- **Landing page** — <https://aa-blinov.github.io/better-ssh/>. Separate
  from the README: the site pitches the "why" (problem, before/after
  comparison, feature highlights), the README stays the reference manual
  for users already committed. Deployed via GitHub Pages on every
  `docs/**` change.

### Changed

- README documentation sweep for accuracy:
  - `bssh list --help` short-help now advertises `jump/id-prefix` among
    matchable fields (it matched them already; the help string lagged).
  - Forward-flag reference table shows both short and long forms
    (`--local-forward` / `-L`, etc. — long forms added in 0.2 polish).
  - The paragraph on interactive `bssh add` now reflects the
    direct-prompt style for note/tags (no more "Add a note? [y/N]" trap).
  - Before/after code block on the landing page had `-J` before `-L`
    in a quoted SSH command; actual `connect()` emits `-L` first. Swapped.

### Infrastructure

- `.pre-commit-config.yaml` — ruff lint/format, trailing-whitespace,
  EOF, line-ending normalization, YAML/TOML syntax checks. Runs
  per-PR via pre-commit.ci (enable at <https://pre-commit.ci>) and
  locally via `uv run pre-commit install`.
- `.github/dependabot.yml` — weekly grouped Python-dep bumps (minor +
  patch bundled, majors individual), monthly grouped GitHub Actions.
- `.github/pull_request_template.md` — PR checklist pointing
  contributors at pytest, ruff, README, and CHANGELOG.
- `.github/workflows/release.yml` — removed the broken PyPI publish
  job (trusted publishing was never configured); GitHub Release asset
  upload now runs directly after build.
- Repo metadata (description, homepage, topics) populated on GitHub
  for discoverability.


## [0.2.0] — 2026-04-24

First tagged release (Beta). `0.1.0` was the initial scaffold and was
never published; this release is the point where the CLI surface
stabilizes. Requires **Python 3.12+** and an OpenSSH client.

### Installation

```bash
# Recommended: install as a uv tool (isolated environment)
uv tool install https://github.com/aa-blinov/better-ssh/releases/download/v0.2.0/better_ssh-0.2.0-py3-none-any.whl

# Or via pip (into the current environment):
pip install https://github.com/aa-blinov/better-ssh/releases/download/v0.2.0/better_ssh-0.2.0-py3-none-any.whl

# Or from source at this tag:
uv tool install git+https://github.com/aa-blinov/better-ssh.git@v0.2.0
```

Both `bssh` and `better-ssh` are registered as entry points and behave
identically. Verify with `bssh --help`.

### Core commands

- `bssh` (interactive picker), `bssh <query>` (direct connect when the
  query uniquely matches), `bssh connect` / `c`
- `bssh add` / `a`, `bssh edit` / `e`, `bssh remove` / `rm`,
  `bssh view` / `v`, `bssh list` / `ls`
- `bssh ping` / `p`, `bssh health` / `h`
- `bssh pin`, `bssh unpin`, `bssh recent` / `r`
- `bssh copy-pass` / `cp`, `bssh show-pass` / `sp`
- `bssh encrypt` / `enc`, `bssh decrypt` / `dec`,
  `bssh encryption-status` / `es`
- `bssh import` / `im`, `bssh export` / `ex`,
  `bssh import-ssh-config` / `isc`, `bssh export-ssh-config` / `esc`
- `bssh put`, `bssh get` (scp wrappers), `bssh exec` (parallel broadcast)

### Connection features

- ProxyJump / bastion chain support (`-J` under the hood)
- Port forwarding — local (`-L`), remote (`-R`), dynamic SOCKS (`-D`)
- X11 forwarding (`-X`) per server
- Per-server SSH keep-alive (`ServerAliveInterval`)
- Per-server `SetEnv` environment variables
- Pre- and post-connect local shell hooks (VPN setup, cleanup, etc.)
- SSH key and certificate authentication
- Automatic password clipboard integration (Windows / macOS / Linux)

### Storage & crypto

- Password encryption via your SSH private key (Fernet + PBKDF2-HMAC-SHA256,
  100k iterations, random per-installation salt)
- Transparent encrypt-on-save / decrypt-on-load
- Graceful handling of irrecoverable passwords (key rotation, etc.)
- Round-trip with OpenSSH config — `isc` imports Host blocks via `ssh -G`,
  `esc` writes them back out for other tools to consume

### UX

- Unified query semantics across every single-target command — matches by
  id, name, host, username, tag, or jump host
- Interactive pickers prioritize recently-used servers
- Pinned favorites stay above the normal list
- Per-server last-used timestamp surfaced in `ls` and `recent`
- Direct prompts for free-text optional fields (note, tags) — no more
  "Add a note? [y/N]: my note" trap
- Confirm-then-prompt for shell commands (pre/post) so a stray `n` doesn't
  become a command that runs on every connect
- Explicit destructive prompts on `import`: `DELETE all 12 existing
  server(s) and import 3 from 'backup.json'?`

### Non-interactive / scripting

- `--skip/-s` on `add` and `edit` — apply only the flags, skip prompts
- `--yes/-y` on `encrypt`, `decrypt`, `remove`, `import`, `isc`
- `--force/-f` on `export`, `esc` — overwrite without prompting;
  rc=1 when the user declines (scripts can tell whether the file was
  actually written)
- `--merge` / `--replace` on `import` / `isc` — pre-pick the mode
- `--no-forwards` / `--no-env` / `--no-pre` / `--no-post` clear flags
  (friendly to PowerShell, which eats `--flag ""`)
- Every destructive operation surfaces a meaningful exit code

### Parallelism

- `bssh exec` runs commands across matched servers concurrently with
  per-host colored output and an aggregated summary
- `bssh health` probes all servers in parallel — wall time is
  `~max(timeout, slowest_host)` instead of `N × timeout`

### Cross-platform

- Windows 10/11, macOS 10.15+, Linux (any distro with Python 3.12+)
- Platform-specific paste hints, clipboard fallback messages,
  SSH-client-missing install instructions

### Known limitations

- **`bssh` does not forward bastion auth through `ssh -J`.** Only
  `user@host:port` is passed for each hop; OpenSSH resolves bastion
  credentials through its own mechanisms (`~/.ssh/config`, ssh-agent,
  default keys). A `key_path` or `password` stored on the bastion entry
  in `bssh` is not used during a jump connection.
- **Password clipboard covers only the target server**, not the bastion.
  Users are prompted for the bastion password separately.
- **Multi-hop `ProxyJump h1,h2` and inline `user@host:port`** specs in
  `~/.ssh/config` are skipped on `bssh isc`. Only single-hop alias
  references to other imported hosts are preserved; multi-hop chains
  must be rebuilt manually via per-hop `jump_host` references.
- **`bssh exec` and `bssh put`/`get` use `-o BatchMode=yes`** to avoid
  interleaved password prompts in parallel runs. Password-only servers
  fail fast — use key/cert auth or ssh-agent for these commands.

### Testing

- Extensive test suite (~85% branch coverage), GitHub Actions CI,
  Codecov integration.

[1.0.1]: https://github.com/aa-blinov/better-ssh/releases/tag/v1.0.1
[1.0.0]: https://github.com/aa-blinov/better-ssh/releases/tag/v1.0.0
[0.3.0]: https://github.com/aa-blinov/better-ssh/releases/tag/v0.3.0
[0.2.0]: https://github.com/aa-blinov/better-ssh/releases/tag/v0.2.0
