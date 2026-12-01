Coding agents
=============

For Codex sessions, see :doc:`codex`.

Claude Code session recovery
----------------------------

`cc-session-recover <https://github.com/softcane/cc-session-recover>`__ lets Claude Code pick a
long-running task back up after a quota or rate-limit pause. It is **off by default** — enable
it per run with ``--session-recover``, or for every run with ``recover = true`` in the config.
When enabled, the container entrypoint runs the tool's ``install-into-project.sh`` against the
project before launching claude, which sets up its ``SessionStart`` and ``Stop`` hooks and a
``HANDOFF.md``.

The tool is **vendored into the image as a git clone** (not the npm package) at
``/opt/cc-session-recover``, with `PR
#2 <https://github.com/softcane/cc-session-recover/pull/2>`__ (safer watcher argument handling
and the opt-in ``CC_REMIND_MODE`` prompt-injection limit) applied on top. Two further patches
keep the installer tidy: it no longer copies ``settings.example.json`` into the project, and its
own ``.gitignore`` handling is disabled. The installer writes into the project's ``.claude/``
(hooks and ``settings.local.json``, merged with ``jq``) and a ``HANDOFF.md``; because the
project is bind-mounted read-write, **those files land in your real repository and persist**,
which is why this is opt-in. Afterwards the entrypoint appends the recovery artifacts
(``HANDOFF.md``, ``auto-continue.md``, ``session-recover.js``, ``session-recover.yaml``,
``standing-instructions.md``, ``statusline-quota-cache.sh``, and the three hook scripts) to the
project's ``.gitignore``, each only when absent. If the install fails, the box aborts rather
than starting a session that silently lacks recovery.

opencode
--------

``--agent opencode`` (config key ``agent``) runs `opencode <https://opencode.ai>`__ in the box
instead of Claude Code. The host ``opencode`` on ``PATH`` is mounted read-only, as ``claude``
is. When no ``opencode`` is on ``PATH``, sbclaude downloads the latest Linux release for the
host architecture from GitHub into ``~/.cache/sbclaude/opencode`` and mounts that copy. Later
boxes reuse the download. Delete ``~/.cache/sbclaude/opencode`` to fetch a newer release.

opencode has no equivalent of ``--dangerously-skip-permissions``. The box instead sets
``OPENCODE_PERMISSION`` to ``{"*":"allow"}``, a rule that allows every tool without a prompt.
Override the rule with ``-e OPENCODE_PERMISSION=...``. The mounted binary is read-only, and
self-update is disabled with ``OPENCODE_DISABLE_AUTOUPDATE=1``.

opencode stores its configuration, provider credentials, sessions, and caches in four XDG
directories (``~/.config/opencode``, ``~/.local/share/opencode``, ``~/.local/state/opencode``,
and ``~/.cache/opencode``). Each is created on the host when missing and mounted read-write, and
a sign-in made in the box with ``opencode auth login`` persists on the host. A directory the
host relocates with ``XDG_CONFIG_HOME`` or its siblings is mounted at the default path inside
the box.

For opencode, ``~/.claude`` is not mounted, ``settings.json`` is not patched,
``--no-fullscreen`` has no effect, and ``--session-recover`` is ignored with a note. The box
runs ``sbclaude:opencode``, an image without Claude Code's managed settings or
cc-session-recover.

Muse Code
---------

``--agent muse`` (config key ``agent``) runs Muse Code in the box instead of Claude Code. The
host ``muse`` on ``PATH`` is mounted read-only, as ``claude`` is. sbclaude does not download
Muse Code, and a host without ``muse`` on ``PATH`` cannot start a Muse Code box.

The box passes ``--yolo``. The flag disables approval prompts and the Muse Code sandbox, and
trusts the workspace. ``muse`` rejects a root option before a subcommand. The flag goes before
the arguments of the interactive TUI and after ``exec`` and ``resume``. Utility subcommands
(``login``, ``auth``, ``skills``, and the rest) run without it.
``-e SBCLAUDE_SKIP_PERMISSIONS=0`` omits the flag.

Muse Code stores its settings in ``~/.config/muse``, its session logs in
``~/.local/share/muse``, and its projects home and session worktrees in ``~/.muse``. Each is
created on the host when missing and mounted read-write. A directory the host relocates with
``XDG_CONFIG_HOME`` or ``XDG_DATA_HOME`` is mounted at the default path inside the box.

For Muse Code, ``~/.claude`` is not mounted, ``settings.json`` is not patched,
``--no-fullscreen`` has no effect, and ``--session-recover`` is ignored with a note. The box
runs ``sbclaude:muse``, an image without Claude Code's managed settings or cc-session-recover.

MCP servers
-----------

MCP server configs live in your mounted ``~/.claude.json``, so they carry into the box — but the
server **command must be runnable inside the container**. A host Python *venv* won't work: its
``bin/python`` symlinks to a host-only interpreter (e.g. ``/usr/bin/python3.13``), which doesn't
exist in the box. The image includes Python 3 at ``/opt/venv``, the ``mcp`` SDK, ``pre-commit``,
and ``uv``. Run the server with one of the following commands:

- ``uv run /abs/path/to/server.py`` — best: reads the script's PEP 723 deps, works on the host
  too. Example: ``claude mcp add ghidra -- uv run ~/dev/ghidra-mcp/bridge_mcp_ghidra.py``.
- ``/opt/venv/bin/python3 /abs/path/to/server.py`` — the container's venv Python (has ``mcp``
  pre-installed); container-only. ``/opt/venv/bin`` is first on ``PATH``, so a bare ``python3``
  resolves here too.

A server that talks to a process on the host (e.g. a Ghidra GUI on ``localhost``) works out of
the box because the box defaults to host networking; pass ``--net bridge`` only if you want to
isolate it.
