Host access and hardening
=========================

Git over SSH and commit signing
-------------------------------

Enable ``--ssh`` for Git over SSH and ``--gpg`` for signed commits. Both options are off by default.
To enable them for every run, set ``ssh = true`` and ``gpg = true`` under ``[tool.sbclaude]``.

- ``--ssh`` mounts ``~/.ssh`` read-only. SSH uses the host's keys and ``known_hosts`` but cannot
  save new host keys there. For symlinks in ``~/.ssh``, sbclaude also mounts the targets read-only
  at their host paths. A config file linked from a dotfiles repository retains its ``Host`` aliases.
  The box forwards the host's SSH agent socket at ``$SSH_AUTH_SOCK``. The host agent signs with
  unlocked keys or hardware tokens without sending the private key through the socket. Without the
  agent, an encrypted key file can prompt for a passphrase inside the box.
- ``--gpg`` mounts the GnuPG home read-write for lock files and the trust database. It mounts the
  host agent socket at both ``~/.gnupg/S.gpg-agent`` and ``/run/user/<uid>/gnupg/S.gpg-agent``.
  GnuPG selects a path according to whether ``/run/user/<uid>`` exists in the box. Both
  ``--wayland`` and ``--ssh`` create that directory. The host agent signs with its cached passphrase
  or opens pinentry on the host. The image includes ``gnupg`` and ``openssh-client``. Git reads
  ``user.signingkey`` and ``commit.gpgsign`` from the mounted ``~/.gitconfig``.

.. code:: sh

   sbclaude run --ssh --gpg -p ~/dev/foo   # Use git push and git commit -S in the box.

sbclaude mounts ``~/.gitconfig`` read-only. It uses ``git config --includes`` to resolve each
``[include] path = ...`` directive and mounts the included files read-only too.

.. _box-root:

Root inside the box (``--sudo``)
--------------------------------

The box runs with your host user ID. ``sbclaude shell`` opens a login shell as your user in the
project directory. With ``sbclaude shell --root``, Docker starts a root shell in any running box.

To let the agent install a library with ``apt-get install`` or run other commands as root, enable
``--sudo`` or set ``sudo = true``. The option installs a ``NOPASSWD: ALL`` sudoers entry for your
user.

.. code:: sh

   sbclaude run --sudo -p ~/dev/foo   # Run sudo su or sudo apt-get install in the box.

By default, ``--security-opt no-new-privileges`` sets the kernel's ``no_new_privs`` flag. The kernel
then ignores setuid bits on ``execve``. The image build strips all setuid bits. When you pass
``--sudo``, sbclaude omits ``no-new-privileges`` and the entrypoint restores the setuid bit on
``sudo`` alone.

Container root still has only the six capabilities listed under :ref:`box-hardening`.
They exclude ``CAP_SYS_ADMIN``, ``CAP_MKNOD``, and ``CAP_NET_ADMIN``. One capability,
``CAP_DAC_OVERRIDE``, lets container root bypass file permissions on writable mounts. The kernel
still enforces read-only mounts.

.. _host-docker:

Host Docker (``--docker``)
--------------------------

``--docker`` (config key ``docker``) mounts the host Docker daemon socket at its host path and
sets ``DOCKER_HOST`` to match. The image ships the Docker CLI with the buildx and compose
plugins. The socket comes from ``DOCKER_HOST`` when ``DOCKER_HOST`` is a ``unix://`` address,
and ``/var/run/docker.sock`` otherwise. A ``tcp://`` or ``ssh://`` ``DOCKER_HOST`` is forwarded
unchanged. Forward its TLS certificates or SSH keys separately (``pass_env``, ``ro``, or
``--ssh``).

Containers started from the box run on the host daemon, beside the box rather than inside it. A
bind mount such as ``docker run -v "$PWD:/src"`` is resolved on the host. Project paths work
because the box mounts them at their host paths. A path that exists only inside the box does
not. With the default host networking, a port a container publishes is on the box's
``localhost`` too.

``--docker`` **grants root access on the host** when the daemon runs as root. Access to the
daemon bypasses the restrictions under :ref:`box-hardening`. An agent with access to
the daemon can also stop or enter every other container, including
other boxes. Containers the agent starts are not removed by ``sbclaude stop``. To limit the
damage, run a `rootless Docker daemon <https://docs.docker.com/engine/security/rootless/>`__
under a separate user for sbclaude and point ``DOCKER_HOST`` at its socket. A breakout then gets
the separate user's rights, not root.

The box joins the socket's group unless the group is root. In that case, sbclaude warns that the
box cannot open the socket.

.. _box-hardening:

Hardening
---------

Claude Code runs without its built-in sandbox or permission prompts. sbclaude applies the
following Docker restrictions by default:

- The image uses Debian slim, installs packages with ``--no-install-recommends``, removes apt
  package lists, and strips all setuid and setgid bits. It includes OCI provenance labels.
  sbclaude mounts the ``claude`` executable and credentials at run time.
- Docker applies its default seccomp and AppArmor profiles and sets
  ``--security-opt no-new-privileges`` unless you enable :ref:`box-root`. It drops all capabilities
  with ``--cap-drop ALL``, then adds ``CHOWN``, ``DAC_OVERRIDE``, ``FOWNER``, ``KILL``, ``SETUID``,
  and ``SETGID``. The entrypoint uses them to create the mapped user and switch to it with gosu.
  They also let ``tini`` (PID 1) forward signals such as ``SIGWINCH`` to the child. Claude Code runs
  as the mapped user with an empty effective capability set.
- ``--pids-limit`` limits process creation. Equal ``--memory`` and ``--memory-swap`` limits prevent
  extra swap use. The default memory limit reserves the larger of 2 GiB or one eighth of host
  RAM for the host. Set ``memory`` to override the limit or use ``"0"`` to disable it. CPU use is
  uncapped by default. Set ``cpus`` to limit it. Docker enforces the limits through cgroups
  (the systemd cgroup driver on a systemd host). Wrapping the CLI in ``systemd-run`` would limit
  the CLI rather than the container running under the Docker daemon.

Use ``--no-harden`` per run or ``harden = false`` globally to disable hardening and the resource
limits. Add Docker flags such as ``--read-only`` with ``docker_args = [...]``.

The agent can use the network and access mounted files without prompting. Limit writable mounts
and mount only the credentials the agent needs. By default, the project is writable and extra
mounts are read-only. ``--ssh`` exposes SSH key files, ``--gpg`` grants write access to the GnuPG
home, and ``--sudo`` grants container root. Access to a rootful Docker daemon grants host root
(see :ref:`host-docker`). While an agent socket is forwarded, the box can request signatures
with the host agent's loaded keys.
