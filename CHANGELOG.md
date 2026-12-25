<!-- markdownlint-configure-file {"MD024": { "siblings_only": true } } -->

# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.1/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [unreleased]

### Added

- The Debian images include the `gh-actions-lock` extension for `gh`.
- `--desktop` (config key `desktop`) forwards the host desktop session into the box. The
  agent can see and control the session. `--desktop` forwards the Wayland socket, the D-Bus
  session bus, and the PipeWire sockets together, and screen capture and input travel over
  the ScreenCast and RemoteDesktop portals. The image ships a `host-desktop` helper driving
  those portals (`check`, `shot`, `click`, `move`, `key`, `type`, `scroll`, and a `serve`
  mode retaining one approved session behind a loopback HTTP API). Each fresh session shows
  one approval dialog on the host. On KDE Plasma the approval can persist.
- `--agent opencode` (config key `agent`) runs opencode in the box instead of Claude Code. The host
  `opencode` on `PATH` is mounted, or the latest release is downloaded into the sbclaude cache when
  `PATH` has none. Every tool is allowed through `OPENCODE_PERMISSION`. opencode's XDG directories
  are mounted read-write, and credentials and sessions made in the box persist on the host. An
  opencode box runs `sbclaude:opencode`, built from the same Dockerfile without the Claude Code
  managed settings and cc-session-recover. `sbclaude build` and `sbclaude delete-image` handle both
  images.
- `--agent muse` (config key `agent`) runs Muse Code in the box instead of Claude Code. The host
  `muse` on `PATH` is mounted read-only. `muse` runs with `--yolo` (after `exec` and `resume`, and
  before the arguments of the interactive TUI). `~/.config/muse`, `~/.local/share/muse`, and
  `~/.muse` are mounted read-write. A Muse Code box runs `sbclaude:muse` (`sbclaude-gentoo:muse`
  under `--gentoo`).
- `--agent codex` (config key `agent`) runs Codex in the box instead of Claude Code. The host
  `codex` and, when present, `codex-code-mode-host` on `PATH` are mounted read-only. When `PATH`
  has no `codex`, or the host build links an OpenSSL major version absent from the Debian image (a
  Gentoo build against OpenSSL 4, for example), the official static musl `codex` and
  `codex-code-mode-host` from one release are downloaded to `~/.cache/sbclaude` and mounted
  together. When either file is missing from the cache, both are downloaded again. A Gentoo box
  uses the host
  `codex` whenever `PATH` has one. `codex` runs with `--dangerously-bypass-approvals-and-sandbox`
  and with its update check off. `~/.codex` (or the host `CODEX_HOME`) is mounted read-write. A
  Codex box runs `sbclaude:codex` (`sbclaude-gentoo:codex` under `--gentoo`).
- `sbclaude -m` and `sbclaude run --remote` open the interactive Codex prompt with a detached box
  as its executor. Pair the host once to access the same chats in the ChatGPT mobile app.
  The `sbclaude remote-service` command installs, enables, and starts the systemd user service.
- `--docker` (config key `docker`) forwards the host Docker daemon socket into the box, and the
  image now ships the Docker CLI with the buildx and compose plugins. The socket is taken from a
  `unix://` `DOCKER_HOST` or `/var/run/docker.sock`. Control of the daemon is root on the host
  unless the daemon is rootless, and sbclaude warns on every start.
- `--gentoo` (config key `gentoo`) runs a Gentoo image for editing ebuilds and testing their builds,
  with pkgcheck, pkgdev, gentoolkit, and portage-utils. On a Gentoo host, the box copies the host's
  `/etc/portage` once and mounts its repositories, its binary packages read-only, and its distfiles
  read-write. Dependencies install from the host's binary packages. A project with
  `profiles/repo_name` is registered as a repository. `--gentoo` implies `--sudo`.
- A Gentoo box is saved between sessions. Its filesystem is committed to a per-project image when
  the session ends, and the next box for the project starts from it. The environment of a saved box
  is passed in a mounted file rather than with `-e`, and no secret is committed with the image.
  `sbclaude reset` discards the saved state of the current project, of the project given with `-p`,
  or of every project with `--all`. `sbclaude stop` stops a Gentoo box rather than removing it.
- `sbclaude-host-quickpkg`, in the Gentoo box, packages a host-installed ebuild that has no binary
  package, using the host's installed files, and installs the result in the Gentoo box.
- `sbclaude build --gentoo` builds the Gentoo images, and `sbclaude delete-image` removes them.
  Saved state survives `delete-image`.
- `--profile` (config key `default_profile`) applies a profile from
  `$CONFIG_DIR/profiles/<name>.toml` under `[tool.sbclaude.profile]`, available on
  `sbclaude run` and `sbclaude build`. Profile values override the global config and the
  project `pyproject.toml` overrides both, with `[env]` tables merged key by key.

### Removed

- Support for Python 3.10. Python 3.11 or later is now required.

### Fixed

- `--gpg` mounts the directory holding the host agent socket rather than the socket file. A file
  mount pinned the socket's inode, so an agent restarted on the host after the box started left
  signing in the box talking to a socket nothing listened on.
- `--gpg` unlocks the host agent from the launching terminal before the box starts. The box has no
  terminal for pinentry, and under tmux `GPG_TTY` is usually stale or unset, so an agent whose
  cached passphrase had expired could not prompt and signing failed. Signing in the box lasts for
  the agent's cache lifetime, set by `default-cache-ttl` in `gpg-agent.conf`.

## [0.3.0] - 2026-09-21

### Added

- `--keyring-keys` (config key `keyring_keys`) copies only the specified host secrets into the box
  as environment variables. Each entry is written `NAME=SERVICE`. NAME becomes the variable, and
  SERVICE is the keyring `service` attribute the secret is stored under. `GH_TOKEN=gh:github.com`
  therefore presents the stored `gh` token as `GH_TOKEN`, and `GITLAB_TOKEN=glab:gitlab.com` does
  the same for `glab`. Reading uses `secret-tool`, from libsecret, on the host. The CLI form is
  comma-separated and merges with the configured list. The value is passed to Docker by variable
  name rather than by value. The value therefore does not appear in the argv of a process other
  users on the host can list, though `docker inspect` exposes it as it exposes every environment
  variable. An entry that does not parse, a missing `secret-tool`, and a lookup that finds nothing
  are each reported and skipped rather than failing the run. Prefer `--keyring-keys` over
  `--keyring` wherever an environment variable will do. `--keyring-keys` grants only the listed
  secrets rather than every secret on the bus.
- `--keyring` (config key `keyring`) forwards the D-Bus session bus into the box, re-homed under
  the container's `XDG_RUNTIME_DIR`, for queries to the host Secret Service. `--keyring` is
  intended for an application that cannot take its secret from an environment variable and insists
  on the Secret Service itself, such as recent `gh`. `gh` stores nothing in a file and reports no
  token without the bus. The session bus is a wider grant than the other forwarded sockets,
  exposing every entry in the login keyring rather than one secret, plus the other services on the
  same bus.

## [0.2.0] - 2026-09-10

### Added

- A Rust toolchain in the image: rustup stable with the `wasm32-unknown-unknown` target, plus
  `cargo-run-bin` for the `cargo bin` subcommand. Debian's own `rustc` is not used because a stable
  release only ever falls behind what crates require, and an edition newer than the one it knows
  makes it unable to parse the manifest at all. `cargo bin` is installed alongside it because
  projects pinning their build tools through `[package.metadata.bin]` (wasm-bindgen-cli, wasm-opt)
  invoke it from their build scripts, and a toolchain without it still fails at the first step.
  `RUSTUP_HOME` is baked into `/opt` and remains root-owned, and the shims only read it.
  `CARGO_HOME` is unset and therefore falls back to `$HOME/.cargo`, writable by the unprivileged
  runtime user and mountable with `rw = ["~/.cargo"]` to preserve the registry across boxes.
- `--claude-binary PATH` (config key `claude_binary`) mounts that `claude` build instead of the
  first one on `PATH`. The flag pins a session to a particular version rather than to whatever
  appears first on `PATH`. It must be an executable file, checked before the box starts, because
  `docker` would otherwise bind-mount a missing path as an empty directory and fail much later with
  nothing pointing back at the setting. Alone among the config keys it is read from the global file
  only, and a project's `pyproject.toml` cannot set it. The key specifies what the box executes as
  claude, with `~/.claude` mounted. A cloned repository choosing it would therefore be arbitrary
  code execution on behalf of whoever cloned it.
- `SBCLAUDE_ALLOW_UNSUPPORTED_PLATFORM=1` turns the non-Linux refusal into a warning, for a host
  you are willing to arrange by hand. Nothing in a plain `sbclaude run` is Linux-only except the
  binary. A macOS session may therefore work given an ELF `claude` for the container's
  architecture, every mounted path on a filesystem Docker Desktop shares into its VM, and a shared
  `TMPDIR`. The device flags still cannot work anywhere but Linux, and the packaging metadata still
  declares Linux only. The variable is an escape hatch, not support. Only `1`, `on`, `true`, or
  `yes` lift the guard. A stray `=0` therefore does not silently disable the guard.

### Changed

- The image is built on Debian 13 (trixie) rather than Debian 12 (bookworm). PyGObject 3.52 and
  newer build against `girepository-2.0`, present only in GLib 2.80 and above, and bookworm is on
  GLib 2.74 with no such package available at all. Any project whose lock file includes PyGObject
  therefore could not have its environment created inside a box. In practice every project
  depending on `pygobject-stubs` or `pydbus-stubs` was affected; the stubs pull in the compiled
  library, and PyPI publishes PyGObject as a source distribution only. `libgirepository1.0-dev` is
  replaced by `libgirepository-2.0-dev` accordingly, and `gir1.2-glib-2.0` is added alongside it.
  The headers are what PyGObject compiles against, while `gi.repository` resolves a namespace at
  run time through the typelib describing it. Without both, `import gi` succeeds and
  `from gi.repository import GLib` still does not.

  Debian's 64-bit `time_t` transition renames the runtime libraries that came with it.
  `libasound2`, `libatk1.0-0`, `libatk-bridge2.0-0`, `libatspi2.0-0`, and `libmpg123-0` are
  therefore installed under their `t64` names, and the Adoptium suite moves to `trixie` along with
  the base. The system interpreter moves from 3.11 to 3.13; the wheels the image installs into
  `/opt/venv` are stable-ABI or pure Python. The pins are therefore unaffected.

- A missing Ghidra installation is reported instead of passed through. `--ghidra` or `--re` on a
  host with no `/usr/share/ghidra` logs a warning identifying the absent path rather than quietly
  dropping the mount, and the in-container `analyzeHeadless` and `ghidraRun` launchers check that
  their target is readable first, explaining that Ghidra is bind-mounted from the host rather than
  installed in the image and exiting 127, instead of handing `bash` a path that is not there.
  Both launchers also honour `GHIDRA_INSTALL_DIR` rather than assuming `/usr/share/ghidra`.

### Fixed

- `apktool`, `analyzeHeadless`, and `ghidraRun` could fail to run at all with a bare
  `Permission denied`. `COPY` preserves the build context's file mode, and the image then ran
  `chmod +x`, a command that only adds execute bits. A launcher checked out `750` therefore landed
  as `751`, executable by the container user but not readable by it, and a shell script has to be
  read by its interpreter rather than exec'd by the kernel. The three launchers are now set to
  `755` outright. The host umask and checkout mode therefore no longer decide whether they work.

## [0.1.0] - 2026-08-26

### Added

- `--wayland` (config key `wayland`) forwards the host compositor socket into the box, re-homed
  under the container's own `XDG_RUNTIME_DIR`. Preferred over `--x11`, which hands the box a
  cookie granting access to the whole session.
- `--gpu` now also passes through the DRM render nodes (`/dev/dri/renderD*`), so Mesa on
  AMD/Intel and Vulkan/VA-API work, not only CUDA.
- `webshot`, a GPU-accelerated screenshot and visual-diff tool, is installed in the image with
  Chromium baked in, so no project needs a per-repo browser download.
- `scaffold-noclip` writes a project-side visual-regression harness driven by `webshot`
  (`viewer-tests/`, baselines, and a getting-started guide). Existing files are never overwritten
  without `--force`.
- `--sudo` (config key `sudo`) gives the mapped user passwordless `sudo` in the box, so `sudo su`
  and `sudo apt-get install` work. It drops `--security-opt no-new-privileges` for that box, which
  is unavoidable: `no_new_privs` makes the kernel ignore the setuid bit `sudo` depends on. The
  image now ships `sudo`, still with every setuid bit stripped at build time; the entrypoint
  restores it on `sudo` alone and only for a `--sudo` box.
- `sbclaude shell --root` opens the shell as root, which is what `shell` used to do
  unconditionally.
- A box that fails to start is launched again, three attempts in all, after which sbclaude exits
  with the last code and says why. A Docker exit code meaning the container never ran (125–127),
  and a session that dies within seconds, each count as a failure to start; a session that ran and
  then ended never does. The command is rebuilt for each attempt, so a GPU woken by the previous
  attempt's probe is picked up by the next. Docker's own message plus the `docker run` command
  behind it goes to syslog
  (`journalctl -t sbclaude`), which survives a terminal that does not. `-d/--debug` logs the same
  command before launching.
- `--no-fullscreen` (config key `fullscreen`) stops forcing claude's fullscreen TUI. The TUI draws
  on the terminal's alternate screen, which is discarded on exit, so a session that failed on start
  took its own error message with it.
- `--venv-dir DIR` (config key `venv_dir`) holds the box's virtualenv in `DIR` rather than beside
  the project, so pairing it with a volume in `docker_args` keeps the environment across boxes
  without writing into the project. One subdirectory per project, suffixed with a digest of its
  absolute path so a shared volume cannot mix up two projects of the same name; the entrypoint
  creates it and hands it to the mapped user, which is what makes a fresh named volume usable.
- `--no-modify` (config key `modify`) stops sbclaude writing into the project directory: no
  `/.sbclaude-venv/` line appended to `.gitignore`, the box's virtualenv redirected to
  `/tmp/sbclaude-venv-<project>-<digest>` inside the container, no start-up `uv sync` (it refreshes
  `uv.lock`), and no `cc-session-recover` install. It constrains sbclaude only — the project is
  still mounted read-write for Claude itself.

### Changed

- sbclaude now requires a Linux host, which it has needed in practice all along. The host copy of
  `claude` is bind-mounted into a Linux container and executed there, so an ELF build of it has to
  exist on the host; the identity mirroring reads `os.getuid()`; and every device and socket the
  run flags pass through is a Linux one. It now refuses to start on any other host rather than
  failing later with a Docker error, and the packaging carries an
  `Operating System :: POSIX :: Linux` classifier.
- `sbclaude shell` now opens a login shell as the user the box mirrors, rather than as root. The
  working directory is unchanged (the project).
- The box's virtualenv is only set up for a project that actually contains Python (a
  `pyproject.toml`, `setup.py`, `setup.cfg`, `requirements.txt`, or `Pipfile` at the top, or a
  `.py` file anywhere below it). Other projects no longer get a `.sbclaude-venv` directory, a
  `.gitignore` line, or any of the virtualenv environment variables.

### Fixed

- A failed image build no longer passes for a successful one. The daemon reports a failing step
  in-band as one more log chunk, which was echoed and otherwise ignored, so `sbclaude build` exited
  0 and `sbclaude run` went on to start a box on whatever stale image still carried the tag.
  `build` now exits non-zero, and `run` aborts when there is no image at all and warns loudly when
  it falls back to the previous one (a failed rebuild should not be able to stop every box over a
  transient upstream outage).
- The image build no longer fails when upstream publishes a release with no assets attached to it.
  The baksmali and smali jars were fetched from a URL built out of the latest tag, and
  `baksmali/smali` 3.0.10 carries no files, so the download 404'd and took the whole build with it.
  The asset URL is now read from the releases feed, which skips an empty or half-published release.
- `--gpg` could no longer sign once `/run/user/<uid>` existed in the box, which `--wayland` and
  `--ssh` both arrange. The agent socket was overlaid only at `~/.gnupg/S.gpg-agent`, the path
  `gpg` falls back to when it has no usable runtime directory; with one, it looked in
  `/run/user/<uid>/gnupg` instead, found nothing, and silently started its own agent inside the
  box, which can only reach `pinentry-curses` and so failed with `Inappropriate ioctl for device`
  on a TTY-less box. The socket is now overlaid at both paths.
- `--gpu` no longer starts a box that cannot run. `--gpus all` is passed only once `nvidia-smi -L`
  lists a device, retried a few times since that call is also what resumes a card parked at
  D3cold; otherwise the box starts on the DRM render nodes alone with a warning. An unresolvable
  `nvidia.com/gpu=all` is only a warning in the daemon's log, but it kills the container half a
  second later.
- `--gpu` left the GPU unusable: the supplementary device groups Docker granted were dropped when
  the entrypoint switched to the mapped user, and the driver capability set omitted `graphics`, so
  anything that rendered fell back to software silently.
- The glvnd, Vulkan, and GBM manifests the NVIDIA container toolkit does not install are now
  synthesised at start-up, so GL, EGL, and Vulkan clients find the real driver.
- `~/.config` is no longer left root-owned when something is mounted beneath it, which made Chrome
  abort at start-up.

### Removed

- The PyInstaller workflow, and with it the Windows and macOS release binaries. Its matrix held
  nothing else, and neither platform can run a box: Windows has no `os.getuid` and no `syslog`
  (which is what broke the build), and a macOS host's `claude` is a Mach-O binary that cannot
  execute inside the Linux container it would be mounted into. Linux binaries are unaffected —
  they come from the AppImage workflow.

## [0.0.1] - 2026-08-07

First release.

`sbclaude` runs Claude Code inside a throwaway Docker container with the bash sandbox and
permission prompts disabled, against a configurable set of host bind mounts.

See the README for the full feature set: RE toolchain, session recovery, MCP support, SSH and GPG
passthrough, and per-project configuration.

[unreleased]: https://github.com/Tatsh/sbclaude/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/Tatsh/sbclaude/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Tatsh/sbclaude/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Tatsh/sbclaude/compare/v0.0.1...v0.1.0
[0.0.1]: https://github.com/Tatsh/sbclaude/releases/tag/v0.0.1
