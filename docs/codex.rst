Codex
=====

Use the native Linux Codex executable on the host. sbclaude mounts it read-only from
``PATH``, together with ``codex-code-mode-host`` when available. The npm launcher needs its
package directory and cannot run from the executable mount alone.

When ``codex`` is not on ``PATH``, or the host build links an OpenSSL major version the Debian image
lacks (a Gentoo build against OpenSSL 4, for example), sbclaude downloads ``codex`` and
``codex-code-mode-host`` from the latest static Linux release on GitHub to ``~/.cache/sbclaude`` and
mounts both instead of the host build. Later boxes reuse the download. Delete
``~/.cache/sbclaude/codex`` to fetch a newer release. A Gentoo box uses any host build found on
``PATH``.

One chat in the terminal and on your phone
------------------------------------------

On a paired host, start Codex from the project directory.

.. code-block:: sh

   sbclaude -m

Codex opens at its interactive prompt. Type your first message there. In the ChatGPT mobile
app, select the paired host and open the chat with the box name. You can send messages from
either client while the terminal is open. Additional boxes use the same host pairing.

For a new host, sign in to Codex, then run these commands once:

.. code-block:: sh

   sbclaude remote-service
   codex remote-control pair

``sbclaude remote-service`` installs, enables, and starts a systemd user service.
``codex remote-control pair`` prints a short-lived pairing code. Enter the code in the ChatGPT
mobile app. On a host with a paired remote-control service, run ``sbclaude -m`` directly.

``-m`` is short for ``--remote``. Use the ``run`` subcommand to pass other box options.
For example, mount a directory read-only or supply a first message in a non-interactive shell:

To run the Codex CLI inside the box, select it with ``--agent``.

.. code-block:: sh

   sbclaude run -m -r /data
   sbclaude run --remote -- "Show me the git status"

The host manages authentication and chat history. The box handles the chat's executor tools.
Host-side integrations and manually entered ``!`` shell commands can run on the host. Remote
mode uses the experimental environment API in Codex CLI 0.170.0.

The box continues running after the terminal closes. Use the ``sbclaude stop -n NAME`` command
printed at launch to stop that box. The host app server stores executor registrations in memory.
After a server restart, launch a new remote box.

Local sessions
--------------

.. code-block:: sh

   sbclaude run --agent codex

To make Codex the default agent, set ``agent = "codex"`` under ``[tool.sbclaude]``. The default
image is ``sbclaude:codex``. With ``--gentoo``, the box uses ``sbclaude-gentoo:codex``.

Local sessions mount the host's ``CODEX_HOME`` (default ``~/.codex``) read-write at ``~/.codex``
in the box. Codex stores its configuration, credentials, and sessions there. Remote executors
use a separate home directory.

The local CLI runs with ``--dangerously-bypass-approvals-and-sandbox`` by default. The flag
applies to ``exec``, ``review``, ``resume``, and ``fork``. Pass ``-e SBCLAUDE_SKIP_PERMISSIONS=0``
to use Codex's normal permissions. The read-only binary starts with
``-c check_for_update_on_startup=false``. Codex may report that the update-check setting selects
embedded mode. Use ``sbclaude -m`` to start a chat on the shared host server.

Codex boxes omit the Claude Code settings mount and recovery hooks. The ``--no-fullscreen``
option applies only to Claude Code, and ``--session-recover`` is ignored for Codex.
