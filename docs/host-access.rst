Host access and hardening
=========================

Git over SSH and commit signing
-------------------------------

Pushing over SSH and signing commits need the host's private keys, which are **not** mounted by
default (the box is a fully-autonomous, no-prompt agent — see :ref:`box-hardening`). Opt
in per run, or globally with ``ssh = true`` and ``gpg = true`` under ``[tool.sbclaude]``:

- ``--ssh`` bind-mounts ``~/.ssh`` **read-only**, so SSH remotes authenticate with the host's
  keys and ``known_hosts``. Read-only means newly-learnt host keys are not written back. It also
  forwards the host's **ssh-agent**: ``$SSH_AUTH_SOCK`` is bind-mounted at its own path and set
  in the box, so keys that are passphrase-protected or held in a hardware token still work — the
  host agent does the signing and the secret never enters the container. Without this a box
  holding only encrypted key files would stall on a passphrase prompt nothing can answer.
  Symlinks inside ``~/.ssh`` are followed too: a ``config`` (or key) linked into a dotfiles
  repository has its target mounted read-only at the same path, so the link does not dangle and
  every ``Host`` alias keeps working.
- ``--gpg`` bind-mounts the host **GnuPG home** (read-write — ``gpg`` needs to write lock files
  and the trustdb) and overlays the host's live **gpg-agent socket** at both of the places the
  box's ``gpg`` may look for it: ``~/.gnupg/S.gpg-agent`` and
  ``/run/user/<uid>/gnupg/S.gpg-agent``. Which one applies depends on whether
  ``/run/user/<uid>`` exists in the box, and ``--wayland`` and ``--ssh`` both make it exist, so
  both are mounted rather than guessed. The host agent performs the signing and owns the secret
  keys, so a cached passphrase carries over and any pinentry prompt appears on the host. The
  image ships ``gnupg`` and ``openssh-client``; your mounted ``~/.gitconfig`` (with
  ``user.signingkey``/``commit.gpgsign``) does the rest.

.. code:: sh

   sbclaude run --ssh --gpg -p ~/dev/foo   # inside: git push, git commit -S both work

Your ``~/.gitconfig`` is always mounted read-only, along with every file it pulls in via an
``[include] path = ...`` directive (resolved with ``git config --includes``), so a split config
carries into the box intact.

.. _box-root:

Root inside the box (``--sudo``)
--------------------------------

The box runs as **your** mirrored user, and so does ``sbclaude shell`` — it opens a login shell
as that user, in the project directory. ``sbclaude shell --root`` gives a root shell instead;
that one asks the Docker daemon to start the process as root, so it works on any box, escalating
nothing inside it.

``sudo`` is a different matter, because it is what lets the **agent** become root — to
``apt-get install`` a missing library, say. It is off by default and enabled with ``--sudo`` (or
``sudo = true``). The box then gets a ``NOPASSWD: ALL`` sudoers drop-in for your user, so
``sudo su`` and ``sudo <anything>`` work without a password:

.. code:: sh

   sbclaude run --sudo -p ~/dev/foo   # inside: sudo su, sudo apt-get install ... both work

The catch, and why this is a flag rather than the default: ``sudo`` is setuid-root, and the
``no_new_privs`` kernel flag that ``--security-opt no-new-privileges`` sets makes the kernel
**ignore** the setuid bit on every ``execve`` — ``sudo`` detects this and refuses to run. The
two cannot coexist, so ``--sudo`` drops ``no-new-privileges`` from the hardening set.
Everything else stays: the capability set is still ``ALL`` dropped plus the same six, so
container root here has no ``CAP_SYS_ADMIN``, no ``CAP_MKNOD``, and no ``CAP_NET_ADMIN``. What
it does gain is ``CAP_DAC_OVERRIDE`` over every mounted path, i.e. the file permissions on your
read-write mounts stop being a boundary. Read-only mounts stay read-only — that is enforced by
the kernel, not by permissions.

The image ships ``sudo`` but still strips **every** setuid bit at build time; the entrypoint
restores it on ``sudo`` alone, and only for a box started with ``--sudo``. A box started without
it therefore contains no setuid binary at all.

.. _host-docker:

Host Docker (``--docker``)
--------------------------

``--docker`` (config key ``docker``) mounts the host Docker daemon socket at its own path and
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

The box joins the group that owns the socket. A socket owned by the root group cannot be opened,
and sbclaude warns about it.

.. _box-hardening:

Hardening
---------

This deliberately removes Claude's *own* sandbox and permission prompts, so the box leans on
Docker for confinement instead. Every run is hardened by default (defense-in-depth — it limits
blast radius, it is not a guarantee):

- **Build time:** minimal Debian slim, ``--no-install-recommends`` + cleaned apt lists, no
  secrets baked in (the ``claude`` binary and all auth are bind-mounted), OCI provenance labels,
  and **all setuid/setgid bits stripped** from the image.
- **Run time:** ``--security-opt no-new-privileges`` (unless ``--sudo`` asked for the opposite —
  see :ref:`box-root`), ``--cap-drop ALL`` plus only the
  six caps the root entrypoint needs to create the mapped user, drop to it via gosu, and let
  ``tini`` (PID 1) forward signals such as ``SIGWINCH`` to the non-root child (``CHOWN``,
  ``DAC_OVERRIDE``, ``FOWNER``, ``KILL``, ``SETUID``, ``SETGID``), a ``--pids-limit``, a
  non-root mapped user, and the default seccomp/AppArmor profiles (never disabled). The claude
  process itself ends up with an **empty effective capability set**.
- **Can't lock the host:** ``--pids-limit`` stops fork bombs, and ``--memory`` with an equal
  ``--memory-swap`` bounds RAM with no extra swap, so a runaway box is OOM-killed instead of
  thrashing the host into a freeze. The default cap is derived from host RAM (reserving the
  larger of 2 GiB or an eighth for the host); set ``memory`` to override or ``"0"`` to disable,
  and ``cpus`` to cap CPU (uncapped by default — saturation slows but does not lock). These are
  enforced by **cgroups**, i.e. the systemd cgroup driver on a systemd host — a separate
  ``systemd-run`` wrapper is unnecessary (and would not bound the container, which runs under
  the Docker daemon's cgroup, not the CLI's).

Disable per run with ``--no-harden``, globally with ``harden = false`` in config (this also
drops the resource caps), and add your own Docker flags (e.g. ``--read-only``) via
``docker_args = [...]``.

Still: the containerized Claude can run any command and read/write every mounted path without
asking, with unrestricted network. Keep writable mounts minimal (the config defaults to
read-only for everything but the project) and don't mount secrets you don't want a
fully-autonomous agent to touch. This is why ``--ssh``, ``--gpg``, and ``--sudo`` are opt-in:
the first two expose your private SSH and GPG key material (the GnuPG home read-write) to that
agent, and the third hands it container root. ``--docker`` is opt-in for the same reason and is
the widest grant of all, because it hands over host root (see :ref:`host-docker`). Forwarding an
agent socket gives the box access to the host agent for as long as the box runs. The agent can
sign with its loaded keys without exposing the keys themselves.
