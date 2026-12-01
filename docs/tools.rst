Development tools
=================

``webshot``
-----------

Inside the box, ``webshot`` drives a real GPU-accelerated Chromium (baked into the image, so no
project needs its own browser download), screenshots it, and compares the result against a
baseline. It is deliberately generic: it knows about browsers, waiting, settling, screenshots,
and image comparison, and nothing about any particular application — per-project knowledge is
supplied with ``--wait-fn``/``--eval``.

.. code:: sh

   webshot doctor                                          # report the renderer actually in use
   webshot shot http://localhost:3000 --out out.png --wait '#app'
   webshot check http://localhost:3000 --baseline base.png
   webshot compare a.png b.png --diff d.png

Exit codes: ``0`` ok, ``1`` regression, ``2`` software renderer (i.e. the GPU is not really
being used), ``3`` missing baseline, ``64`` usage. Pair it with ``--gpu``, and with
``--wayland`` when a headed window is wanted.

``scaffold-noclip``
-------------------

Writes the project-side glue for a visual-regression workflow built on the ``webshot`` tool that
ships in the image, into ``DIR`` (default: the current directory):

.. code:: text

   viewer-tests/nc.mjs        runner -- talks only to the app's own API, copied verbatim per project
   viewer-tests/views.json    the only file you edit: which scene, and where the camera goes
   viewer-tests/baselines/    approved output; effectively source, nothing can regenerate it
   viewer-tests/out/          captures and diffs, rewritten every run
   NEW_GAME.md                getting-started guide, including the non-obvious failure modes

.. code:: sh

   sbclaude scaffold-noclip --scene MyGame/Level1   # substitute the scene id while writing
   sbclaude scaffold-noclip ~/dev/foo --force       # overwrite existing files

Existing files are never overwritten without ``--force``: an edited ``views.json`` or a blessed
baseline is judgement that cannot be regenerated.

RE toolchain (``--re``)
-----------------------

Mounted from the host (your exact versions): **Ghidra** (``analyzeHeadless``, ``ghidraRun``),
**Android SDK** (``adb``, ``emulator``, ``sdkmanager``, ``avdmanager``), **jadx**, **apktool**,
plus ``~/.android`` (adb keys + AVDs) and ``/dev/kvm`` for emulator acceleration.

Installed in the image: **Temurin JDK 21** (Ghidra 12 needs it), **build-essential** + binutils,
**frida** + frida-tools (pinned to the host version), **mitmproxy**, **dex2jar**,
**baksmali/smali**, CLI **audio tools** (ffmpeg, sox, flac, vorbis-tools, opus-tools, lame,
mpg123, wavpack, shntool, plus **vgmstream-cli** for game audio), CLI **image tools**
(ImageMagick, zbar, **deark**, **pngdefry** for ``-iphone`` PNGs), **czkawka-cli**
(duplicate/similar finder), and the X11/GL/audio libs the mounted GUI binaries need.

.. code:: sh

   sbclaude run --re --x11 -p ~/dev/some-apk-re
   #   inside: jadx -d work/jadx-out base/classes*.dex
   #           apktool d base -o work/axml-decoded
   #           analyzeHeadless ~/dev/x-re proj -import lib/arm64-v8a/foo.so
   #           adb devices ; emulator -avd ford-x86_64-api35 -writable-system &
   #           frida -U -f com.x.y -l hook.js

``--x11`` mounts ``/tmp/.X11-unix`` + your session xauth cookie and sets ``DISPLAY``/
``XAUTHORITY``. Java/Swing (Ghidra) renders through XWayland (``:0``). If a GUI fails with a
cookie error, run on the host: ``xhost +SI:localuser:$USER``.

``--wayland`` is the better option when the app speaks Wayland: it forwards the compositor
socket alone, and a Wayland client cannot read other windows or inject input into them, whereas
an X11 cookie grants exactly that over the whole session. The socket is re-homed under the box's
own ``/run/user/<uid>`` and ``WAYLAND_DISPLAY``/``XDG_RUNTIME_DIR`` are set to match.

``--desktop`` exposes the host desktop session itself to the agent. The agent can then see and
control the session. It forwards the Wayland socket, the D-Bus session bus, and the PipeWire
sockets together, and the ScreenCast and RemoteDesktop portals provide capture and input over
those sockets. The image ships a ``host-desktop`` helper driving those portals:
``host-desktop check`` verifies the forwarding, ``host-desktop shot screen.png`` captures the
desktop, ``host-desktop click X Y`` presses a pointer button, and ``host-desktop serve`` retains
one approved session open behind a loopback HTTP API for repeated work. Each fresh session shows
one approval dialog on the host. Approve the dialog there and the command proceeds. On KDE
Plasma the approval can persist. ``--desktop`` is the widest desktop grant sbclaude offers,
since an approved session injects input across the whole host session. Prefer a dedicated host
user for unattended sessions. Without ``--desktop``, ``--wayland`` only shows the box's own
windows on the host. It never exposes host windows to the box.

``--gpu`` uses the NVIDIA container runtime when it is present and also passes through the DRM
render nodes (``/dev/dri/renderD*``), so Mesa on AMD/Intel and Vulkan/VA-API work too. The
entrypoint re-adds the device groups Docker granted, and synthesises the glvnd/Vulkan/GBM
manifests the NVIDIA toolkit does not install, so GL, EGL, and Vulkan clients get the real
driver instead of a software fallback.

``--ios`` targets an **iOS** device attached to the host. The host runs ``usbmuxd`` (it owns the
USB device), and frida's usbmux backend reaches the device through that daemon's socket — so
instead of claiming raw USB (which would clash with the host ``usbmuxd``), ``--ios`` bind-mounts
``/var/run/usbmuxd`` plus the host's ``/var/lib/lockdown`` pairing records. Combine with
``--re`` so frida is present:

.. code:: sh

   sbclaude run --re --ios -p ~/dev/some-ios-re
   #   inside: frida-ls-devices            # the host's device shows up over usbmux
   #           frida -U -f com.x.y -l hook.js

The host needs ``usbmuxd`` running and the device already paired (trusted). If frida sees no
device, confirm ``idevice_id -l`` works on the host first.
