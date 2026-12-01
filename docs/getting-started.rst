Running boxes
=============

**The host must be Linux.** The host copy of ``claude`` is bind-mounted into a Linux container
and executed there, so the host must supply an ELF build of it (a Mac's own ``claude`` is Mach-O
and cannot run in the container); the identity mirroring reads ``os.getuid()``, for which
Windows has no equivalent; and every device and socket the run flags pass through
(``/dev/nvidia*``, ``/dev/dri``, ``/dev/kvm``, ``/dev/bus/usb``, ``/tmp/.X11-unix``,
``/run/user/<uid>``, ``/var/run/usbmuxd``) is a Linux one. ``sbclaude`` refuses to start
anywhere else rather than failing later with a Docker error. See the non-Linux host instructions
below for the experimental override.

Four images are built on demand from one Dockerfile. ``sbclaude:latest`` runs Claude Code,
``sbclaude:opencode`` runs opencode, ``sbclaude:muse`` runs Muse Code, and ``sbclaude:codex``
runs Codex. They share every layer except the last, where the Claude Code image adds its managed
settings and cc-session-recover. All bundle everyday coding tools (Debian slim + git, ripgrep,
Node 24/Yarn, a C toolchain, gh with gh-actions-lock, glab, uv, jq), formatters and linters kept
at their latest upstream release (clang-format, jsonnet, jsonnetfmt, shellcheck), Qt 6
development (``qt6-base-dev`` plus ninja), a Rust toolchain (rustup stable with the
``wasm32-unknown-unknown`` target and ``cargo bin``, for repositories that build WebAssembly),
``webshot`` (a GPU Chrome driver for screenshots and visual diffs, with Chromium built in), and
a mobile reverse-engineering toolchain (a JDK, frida, mitmproxy, dex2jar, baksmali/smali, and
launchers for the host-mounted Ghidra, Android SDK, jadx, and apktool).

Cargo keeps its registry in ``$HOME/.cargo``, which is part of the box and goes away with it, so
a Rust build starts from an empty cache each time. Add ``rw = ["~/.cargo"]`` to keep the
downloaded crates and git checkouts on the host between boxes.

How it works
------------

- The ``claude`` executable is **not installed** in the image. It is a self-contained native
  binary (Node is bundled in), so the host copy is bind-mounted read-only at run time — the
  image always tracks whatever version the host has. (Only glibc ≥ 2.17 is needed, which is why
  the base is Debian, not Alpine/musl.)
- Your identity is **mirrored**: ``UID/GID/USER/HOME`` are passed in and an entrypoint recreates
  that user inside the container. This means:

  - mounted ``~/.claude`` files (incl. the ``0600`` ``.credentials.json``) are owned correctly;
  - **paths resolve identically** — a host path you paste into a prompt (``/home/you/dev/foo``)
    is bind-mounted at that *same* absolute path inside the box.

- ``--dangerously-skip-permissions`` is passed (hence the non-root user — that flag refuses
  root), and a **patched copy** of your ``settings.json`` is mounted over the in-container one
  with ``sandbox.enabled=false``, ``skipDangerousModePermissionPrompt=true`` (no bypass dialog)
  and ``tui="fullscreen"``. **Your real settings file is never modified.**
- The image **auto-builds on first use** and **rebuilds automatically** when the packaged
  Dockerfile/entrypoint change (tracked via a content-hash label).

Running from a non-Linux host
-----------------------------

This is unsupported, but it can be done with caveats. Most flags such as ``--gpu``, ``--x11``,
``--wayland``, etc will not work.

Note that ``docker`` will not show an error if bind mount is missing to the daemon. You will
need to make sure all paths are correct.

Windows
~~~~~~~

Use WSL2. Install ``sbclaude`` and ``claude`` inside the distribution, turn on Docker Desktop's
WSL integration (or run ``dockerd`` in the distribution itself), and keep projects on the WSL2
filesystem rather than under ``/mnt/c``.

macOS
~~~~~

1. Set environment variable ``SBCLAUDE_ALLOW_UNSUPPORTED_PLATFORM=1``.

2. Pass ``--claude-binary`` with the path to a Linux build of ``claude``. This must match the
   container architecture.

3. Keep ``~/.claude``, the project, and the ``claude`` binary under a path Docker Desktop shares
   into its VM (``/Users`` is shared by default).

4. Set ``TMPDIR`` to a shared directory such as ``~/Library/Caches/sbclaude``.

You will probably want to use ``--net bridge`` instead of ``--net host``.

Install
-------

.. code:: sh

   uv tool install .         # or: pipx install .
   # the image builds itself on first `sbclaude run`; or pre-build:
   sbclaude build

Usage
-----

.. code:: sh

   sbclaude                          # run claude; cwd is the project (writable)
   sbclaude run -p ~/dev/foo         # explicit project dir (writable, becomes workdir)
   sbclaude run -r /data -w ~/scratch   # extra read-only / read-write mounts
   sbclaude run --re --x11           # Ghidra/Android mounts + GUI passthrough
   sbclaude run -- --version         # everything after -- goes to claude
   sbclaude run --agent opencode     # run opencode instead of claude
   sbclaude run --agent muse         # run Muse Code instead of claude
   sbclaude run --agent codex        # run Codex instead of claude
   sbclaude ls                       # list running sbclaude containers
   sbclaude stop [--all]             # stop this project's boxes (or all with --all)
   sbclaude shell                    # debug shell in this project's box, as your user
   sbclaude shell --root             # ... as root instead
   sbclaude run --gentoo             # Gentoo box for ebuild work, saved between sessions
   sbclaude build [--no-cache]       # (re)build the image
   sbclaude build --gentoo           # (re)build the Gentoo images
   sbclaude reset [--all]            # discard this project's saved Gentoo box (or every one)
   sbclaude delete-image             # remove the sbclaude image
   sbclaude config                   # show the config file path
   sbclaude scaffold-noclip [DIR]    # write a noclip visual-regression harness into a project

You can run **several boxes against the same project directory at once**. Each ``run`` gets a
unique container name — the project name plus a short random suffix — so there is no name
collision; override it with ``-n``. ``sbclaude ls`` lists them all, ``sbclaude stop`` stops
every box for the current project, and ``sbclaude shell`` attaches to it (or asks you to pass
``-n NAME`` when more than one is running).

``run`` flags
-------------

.. list-table:: Run options
   :header-rows: 1

   * - Flag
     - Effect
   * - ``--re``
     - enable ``--ghidra`` + ``--android`` together
   * - ``--ghidra``
     - mount host Ghidra (``/usr/share/ghidra``) read-only
   * - ``--android``
     - mount Android SDK + ``~/.android`` + ``/dev/kvm`` (adb/emulator)
   * - ``--usb``
     - expose ``/dev/bus/usb`` for adb over USB
   * - ``--ios``
     - mount the host ``usbmuxd`` socket so frida reaches an iOS device over USB
   * - ``--docker``
     - forward the host Docker daemon socket (root on the host unless rootless)
   * - ``--gpu``
     - expose the host GPUs (NVIDIA runtime plus the DRM render nodes)
   * - ``--keyring``
     - forward the D-Bus session bus to reach the host keyring (grants every secret)
   * - ``--keyring-keys``
     - copy only the named host secrets in as environment variables
   * - ``--wayland``
     - forward the Wayland socket for GUI apps (preferred over ``--x11``)
   * - ``--desktop``
     - forward the host desktop session for agent capture and input
   * - ``--x11``
     - forward ``DISPLAY`` + ``XAUTHORITY`` for GUI apps (Ghidra GUI, jadx-gui, emulator)
   * - ``--ssh``
     - mount the host ``~/.ssh`` read-only and forward the ssh-agent, for SSH git remotes
   * - ``--gpg``
     - mount the host GnuPG home + agent socket for signing commits
   * - ``--sudo``
     - passwordless ``sudo`` in the box (drops ``no-new-privileges``)
   * - ``--gentoo``
     - Gentoo image for ebuild work, saved between sessions (implies ``--sudo``)
   * - ``--venv-dir DIR``
     - put the box's virtualenv in ``DIR`` (e.g. a volume) instead of beside the project
   * - ``--agent opencode``
     - run opencode instead of claude (host ``PATH``, or the latest release downloaded)
   * - ``--agent muse``
     - run Muse Code instead of claude (host ``PATH``)
   * - ``--agent codex``
     - run Codex instead of claude (host ``PATH``)
   * - ``-m/--remote``
     - open interactive Codex on the paired host with the box as its executor
   * - ``--claude-binary``
     - mount this ``claude`` build instead of the first one on ``PATH``
   * - ``--no-modify``
     - stop sbclaude writing anything into the project directory
   * - ``--no-fullscreen``
     - do not force the fullscreen TUI, so a failing session's output survives
   * - ``--session-recover``
     - install ``cc-session-recover`` (auto-resume) into the project on start
   * - ``--net bridge``
     - isolate the box's network (default is ``host`` — ``localhost`` = your host)
   * - ``-r/-w/-p/-n/-i``
     - extra ro/rw mount, project, container name, image override

When a box does not start
-------------------------

A box that never gets going — docker exits 125–127, or the container dies within seconds — is
launched again, up to three attempts, then sbclaude exits with the last code. A session that ran
and then ended is never retried, whatever its exit code. Every attempt is logged to syslog with
docker's own message and the ``docker run`` command behind it; read them with
``journalctl -t sbclaude``. The terminal cannot be trusted here, because the fullscreen TUI
erases its own screen on exit; ``--no-fullscreen`` keeps a failing session's output on the
normal screen.

``--gpu`` probes for a GPU with ``nvidia-smi -L`` before asking Docker for one, retrying a few
times because that probe is also what wakes a card the kernel has parked. If none answers, the
box starts without ``--gpus all`` (the DRM render nodes are still passed): an unresolvable
``nvidia.com/gpu=all`` is a warning to the daemon but death to the container.
