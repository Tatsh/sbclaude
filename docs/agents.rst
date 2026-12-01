Coding agents
=============

For Codex sessions, see :doc:`codex`.

Claude Code session recovery
----------------------------

`cc-session-recover <https://github.com/softcane/cc-session-recover>`__ resumes a Claude Code
task after a quota or rate-limit pause. Recovery is off by default. Enable it per run with
``--session-recover`` or for every run with ``recover = true``.

The image includes a Git checkout at ``/opt/cc-session-recover`` with
`PR #2 <https://github.com/softcane/cc-session-recover/pull/2>`__ applied. The patch changes
watcher argument handling and adds the opt-in ``CC_REMIND_MODE`` prompt-injection limit. Two
local patches disable the installer's ``.gitignore`` edits and the copy of
``settings.example.json``.

Before starting Claude Code, the entrypoint runs ``install-into-project.sh`` in the writable
project directory. The installer adds ``SessionStart`` and ``Stop`` hooks under ``.claude/``, merges
``settings.local.json`` with ``jq``, and writes ``HANDOFF.md``. The files persist in your host
checkout. The entrypoint adds missing entries to the project's ``.gitignore`` for ``HANDOFF.md``,
``auto-continue.md``, ``session-recover.js``, ``session-recover.yaml``,
``standing-instructions.md``, ``statusline-quota-cache.sh``, and the three hook scripts. If
installation fails, the box stops before launching Claude Code.

opencode
--------

``--agent opencode`` (config key ``agent``) runs `opencode <https://opencode.ai>`__ in the box
instead of Claude Code. The host ``opencode`` on ``PATH`` is mounted read-only, as ``claude``
is. When no ``opencode`` is on ``PATH``, sbclaude downloads the latest Linux release for the
host architecture from GitHub into ``~/.cache/sbclaude/opencode`` and mounts that copy. Later
boxes reuse the download. Delete ``~/.cache/sbclaude/opencode`` to fetch a newer release.

To allow all tools without a prompt, the box sets ``OPENCODE_PERMISSION`` to ``{"*":"allow"}``.
opencode does not support Claude Code's ``--dangerously-skip-permissions`` flag.
Override the rule with ``-e OPENCODE_PERMISSION=...``. The mounted binary is read-only, and
self-update is disabled with ``OPENCODE_DISABLE_AUTOUPDATE=1``.

opencode stores its configuration, provider credentials, sessions, and caches in four XDG
directories (``~/.config/opencode``, ``~/.local/share/opencode``, ``~/.local/state/opencode``,
and ``~/.cache/opencode``). Each is created on the host when missing and mounted read-write, and
a sign-in made in the box with ``opencode auth login`` persists on the host. A directory the
host relocates with ``XDG_CONFIG_HOME`` or its siblings is mounted at the default path inside
the box.

The ``sbclaude:opencode`` image omits Claude Code's managed settings and cc-session-recover.
sbclaude does not mount ``~/.claude`` or patch ``settings.json`` for opencode. It ignores
``--no-fullscreen`` and prints a note if you request ``--session-recover``.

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

The ``sbclaude:muse`` image omits Claude Code's managed settings and cc-session-recover.
sbclaude does not mount ``~/.claude`` or patch ``settings.json`` for Muse Code. It ignores
``--no-fullscreen`` and prints a note if you request ``--session-recover``.

MCP servers
-----------

Claude Code reads MCP server settings from the mounted ``~/.claude.json``. The server command must
run inside the box. A host virtual environment can link ``bin/python`` to an interpreter path
that exists only on the host, such as ``/usr/bin/python3.13``. The image includes Python 3 at
``/opt/venv``, the ``mcp`` SDK, ``pre-commit``, and ``uv``.

- ``uv run /abs/path/to/server.py`` reads the script's PEP 723 dependencies on the host or in the
  box. For example, register a server with
  ``claude mcp add ghidra -- uv run ~/dev/ghidra-mcp/bridge_mcp_ghidra.py``.
- ``/opt/venv/bin/python3 /abs/path/to/server.py`` runs the server with the box's installed ``mcp``
  SDK. The command ``python3`` uses the same interpreter because ``/opt/venv/bin`` is first on
  ``PATH``.

With the default host network, a server in the box can connect to a host process such as the
Ghidra GUI on ``localhost``. Pass ``--net bridge`` for network isolation.
