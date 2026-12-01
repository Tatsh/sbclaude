Running boxes
=============

sbclaude requires a Linux host by default. The container runs the host's Linux ELF executable.
A macOS Mach-O executable cannot run in the box. sbclaude also reads the host user ID with
``os.getuid()``, unavailable on Windows, and forwards Linux devices and sockets such as
``/dev/nvidia*``, ``/dev/dri``, ``/dev/kvm``, ``/dev/bus/usb``, ``/tmp/.X11-unix``,
``/run/user/<uid>``, and ``/var/run/usbmuxd``. See the Windows and macOS instructions below for
alternatives.

Four images are built on demand from one Dockerfile. ``sbclaude:latest`` runs Claude Code,
``sbclaude:opencode`` runs opencode, ``sbclaude:muse`` runs Muse Code, and ``sbclaude:codex``
runs Codex. They share every layer except the last, where the Claude Code image adds its managed
settings and cc-session-recover. The Debian slim base includes Git, ripgrep, Node 24, Yarn, a C
toolchain, gh with gh-actions-lock, glab, uv, and jq. Image builds fetch the latest releases of
clang-format, jsonnet, jsonnetfmt, and shellcheck. The images also include Qt 6
development (``qt6-base-dev`` plus ninja), a Rust toolchain (rustup stable with the
``wasm32-unknown-unknown`` target and ``cargo bin``, for repositories that build WebAssembly),
``webshot`` (a GPU Chrome driver for screenshots and visual diffs, with Chromium built in), and
a mobile reverse-engineering toolchain (a JDK, frida, mitmproxy, dex2jar, baksmali/smali, and
launchers for the host-mounted Ghidra, Android SDK, jadx, and apktool).

Cargo stores its registry in ``$HOME/.cargo`` inside the box. Each fresh box starts with an empty
cache. Add ``rw = ["~/.cargo"]`` to reuse downloaded crates and Git checkouts across boxes.

How it works
------------

- sbclaude mounts the host's ``claude`` executable read-only. The native binary bundles Node and
  requires glibc 2.17 or newer. The image uses Debian to provide glibc.
- The entrypoint recreates your host account using ``UID``, ``GID``, ``USER``, and ``HOME``. Your
  user can read mounted ``~/.claude`` files, including ``.credentials.json`` with mode ``0600``.
  Mounted paths such as ``/home/you/dev/foo`` have the same absolute path in the box and on the
  host.
- Claude Code runs as a non-root user with ``--dangerously-skip-permissions``. The flag rejects
  root. sbclaude mounts a patched copy of ``settings.json`` with ``sandbox.enabled=false``,
  ``skipDangerousModePermissionPrompt=true``, and ``tui="fullscreen"``. Only the copy changes.
- sbclaude builds the image on first use. A content hash on the image triggers a rebuild when
  the packaged Dockerfile or entrypoint changes.

Running from a non-Linux host
-----------------------------

Other host platforms are unsupported. Device and display options such as ``--gpu``, ``--x11``, and
``--wayland`` generally require Linux. Check each bind-mount path on the Docker daemon's host.
Docker can create an empty directory when the source path is missing.

Windows
~~~~~~~

Install sbclaude and Claude Code inside a WSL2 distribution. Enable Docker Desktop's WSL
integration or run ``dockerd`` in the distribution. Store projects on the WSL2 filesystem,
outside ``/mnt/c``.

macOS
~~~~~

1. Set environment variable ``SBCLAUDE_ALLOW_UNSUPPORTED_PLATFORM=1``.

2. Pass ``--claude-binary`` with the path to a Linux build of ``claude`` for the container
   architecture.

3. Place ``~/.claude``, the project, and the ``claude`` binary under a path Docker Desktop shares
   with its VM. Docker Desktop shares ``/Users`` by default.

4. Set ``TMPDIR`` to a shared directory such as ``~/Library/Caches/sbclaude``.

Use ``--net bridge`` for bridge networking on macOS.

Install
-------

.. code:: sh

   uv tool install .         # Alternatively, use pipx install .
   # Build now or let the first sbclaude run build the image.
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

You can run several boxes against one project directory. Each container name combines the project
name with a short random suffix unless you specify ``-n``. Use ``sbclaude ls`` to list boxes and
``sbclaude stop`` to stop every box for the current project. ``sbclaude shell`` opens a shell in
the project box. If several boxes are running for the project, select one with ``-n NAME``.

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
     - mount the host ``usbmuxd`` socket for Frida access to an iOS device over USB
   * - ``--docker``
     - forward the host Docker daemon socket (root on the host unless rootless)
   * - ``--gpu``
     - expose the host GPUs (NVIDIA runtime plus the DRM render nodes)
   * - ``--keyring``
     - forward the D-Bus session bus, granting access to every secret in the host keyring
   * - ``--keyring-keys``
     - export selected host secrets as environment variables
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
     - display startup errors on the normal terminal screen
   * - ``--session-recover``
     - install ``cc-session-recover`` (auto-resume) into the project on start
   * - ``--net bridge``
     - isolate the box's network (the default host network shares the host's ``localhost``)
   * - ``-r/-w/-p/-n/-i``
     - extra ro/rw mount, project, container name, image override

When a box does not start
-------------------------

If Docker exits with code 125, 126, or 127, or a container exits within seconds of launch,
sbclaude makes up to three attempts in total and returns the last exit code. It does not retry a
session that ran past the startup period. Read ``journalctl -t sbclaude`` for Docker's message and
the ``docker run`` command for each attempt. Use ``--no-fullscreen`` to retain error output in the
terminal after Claude Code exits.

With ``--gpu``, sbclaude probes for an NVIDIA GPU with ``nvidia-smi -L``. It retries to allow a
suspended card to become available. If the probe still fails, sbclaude omits ``--gpus all`` to
avoid a container startup failure when Docker cannot resolve ``nvidia.com/gpu=all``. The box
still receives the DRM render nodes.
