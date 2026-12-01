Codex
=====

Use the native Linux Codex executable on the host. sbclaude mounts it read-only from
``PATH``, together with ``codex-code-mode-host`` when available. The npm launcher needs its
package directory and cannot run from the executable mount alone.

One chat in the terminal and on your phone
------------------------------------------

From a project directory on an already paired host, run:

.. code-block:: sh

   sbclaude -m

Codex opens at its normal interactive prompt. Type your first message there. In the ChatGPT
mobile app, select the paired host and open the chat with the box name. Both clients can send
messages to the same conversation while the terminal is open. Run the command again for another
box using the same host pairing.

For a new host, sign in to Codex, then run these commands once:

.. code-block:: sh

   sbclaude remote-service
   codex remote-control pair

The first command installs, enables, and starts a systemd user service. The second prints a
short-lived pairing code. Enter the code in the ChatGPT mobile app. If your host already has a
paired remote-control service, launch a box directly with ``sbclaude -m``.

``-m`` is short for ``--remote``. Use the ``run`` subcommand to pass other box options.
For example, mount a directory read-only or supply a first message in a non-interactive shell:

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

This starts the Codex CLI inside the box. To make Codex the default agent, set ``agent = "codex"``
under ``[tool.sbclaude]``. The image is ``sbclaude:codex``, or ``sbclaude-gentoo:codex`` with
``--gentoo``.

Local sessions mount the host's ``CODEX_HOME`` (default ``~/.codex``) read-write at ``~/.codex``
in the box. Codex stores its configuration, credentials, and sessions there. Remote executors
use a separate home directory.

The local CLI runs with ``--dangerously-bypass-approvals-and-sandbox`` by default. The flag
applies to ``exec``, ``review``, ``resume``, and ``fork``. Pass ``-e SBCLAUDE_SKIP_PERMISSIONS=0``
to use Codex's normal permissions. The read-only binary starts with
``-c check_for_update_on_startup=false``. Codex may report that this override selects embedded
mode. Use ``sbclaude -m`` to start a chat on the shared host server.

Codex boxes omit the Claude Code settings mount and recovery hooks. The ``--no-fullscreen``
option applies only to Claude Code, and ``--session-recover`` is ignored for Codex.
