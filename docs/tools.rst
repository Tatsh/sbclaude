Development tools
=================

``webshot``
-----------

``webshot`` uses the image's GPU-accelerated Chromium to capture screenshots and compare them
with a baseline. Supply application-specific wait conditions and JavaScript with ``--wait-fn``
and ``--eval``.

.. code:: sh

   webshot doctor                                          # Report the active renderer.
   webshot shot http://localhost:3000 --out out.png --wait '#app'
   webshot check http://localhost:3000 --baseline base.png
   webshot compare a.png b.png --diff d.png

``webshot`` returns ``0`` for success, ``1`` for a regression, ``2`` for a software renderer, ``3``
for a missing baseline, and ``64`` for a usage error. Pass ``--gpu`` for hardware rendering. Add
``--wayland`` to display a browser window.

``scaffold-noclip``
-------------------

The command creates a ``webshot`` visual regression suite in ``DIR`` (the current directory by
default).

.. code:: text

   viewer-tests/nc.mjs        Test runner copied into each project. It uses the app's API.
   viewer-tests/views.json    Edit this file to select scenes and camera positions.
   viewer-tests/baselines/    Reference images you have reviewed and approved.
   viewer-tests/out/          Captures and visual diffs from the latest run.
   NEW_GAME.md                Setup and troubleshooting guide.

.. code:: sh

   sbclaude scaffold-noclip --scene MyGame/Level1   # substitute the scene id while writing
   sbclaude scaffold-noclip ~/dev/foo --force       # overwrite existing files

Use ``--force`` to overwrite existing scaffold files. Preserve any customised ``views.json`` and
approved baselines you intend to reuse.

RE toolchain (``--re``)
-----------------------

The box mounts your host versions of **Ghidra** (``analyzeHeadless``, ``ghidraRun``), the
**Android SDK** (``adb``, ``emulator``, ``sdkmanager``, ``avdmanager``), **jadx**, and **apktool**,
plus ``~/.android`` (adb keys + AVDs) and ``/dev/kvm`` for emulator acceleration.

The image includes **Temurin JDK 21** (required by Ghidra 12), **build-essential**, binutils,
**frida** + frida-tools (pinned to the host version), **mitmproxy**, **dex2jar**,
**baksmali/smali**, CLI **audio tools** (ffmpeg, sox, flac, vorbis-tools, opus-tools, lame,
mpg123, wavpack, shntool, plus **vgmstream-cli** for game audio), CLI **image tools**
(ImageMagick, zbar, **deark**, **pngdefry** for ``-iphone`` PNGs), **czkawka-cli**
(duplicate/similar finder), and the X11/GL/audio libs the mounted GUI binaries need.

.. code:: sh

   sbclaude run --re --x11 -p ~/dev/some-apk-re
   # Run the following commands in the box.
   #           jadx -d work/jadx-out base/classes*.dex
   #           apktool d base -o work/axml-decoded
   #           analyzeHeadless ~/dev/x-re proj -import lib/arm64-v8a/foo.so
   #           adb devices ; emulator -avd ford-x86_64-api35 -writable-system &
   #           frida -U -f com.x.y -l hook.js

``--x11`` mounts ``/tmp/.X11-unix`` and your session's xauth cookie, then sets ``DISPLAY`` and
``XAUTHORITY``. Ghidra's Java Swing interface renders through XWayland (``:0``). For a cookie
error, run ``xhost +SI:localuser:$USER`` on the host.

For Wayland applications, ``--wayland`` forwards only the compositor socket. The box can display
its windows on the host but cannot read other windows or inject input into them. An X11 cookie
permits both across the session. sbclaude mounts the Wayland socket under ``/run/user/<uid>`` in
the box and sets ``WAYLAND_DISPLAY`` and ``XDG_RUNTIME_DIR`` to match.

Use ``--desktop`` when the agent needs to capture the host desktop or send input to it. The box
receives the Wayland socket, the D-Bus session bus, and PipeWire sockets. The ``host-desktop``
helper uses the ScreenCast and RemoteDesktop portals:

- ``host-desktop check`` verifies the forwarding.
- ``host-desktop shot screen.png`` captures the desktop.
- ``host-desktop click X Y`` presses a pointer button.
- ``host-desktop serve`` reuses one approved session through a loopback HTTP API.

Approve each new session in the host dialog. KDE Plasma can remember the approval. An approved
session can send input across the entire host desktop. Use a dedicated host account for
unattended sessions.

``--gpu`` uses the NVIDIA container runtime when available. It also forwards DRM render nodes
(``/dev/dri/renderD*``) for Mesa on AMD and Intel hardware, Vulkan, and VA-API. The entrypoint
restores the device group memberships granted by Docker and creates the glvnd, Vulkan, and
GBM manifests omitted by the NVIDIA toolkit. GL, EGL, and Vulkan clients can then use the
hardware driver.

For an iOS device connected by USB, ``--ios`` mounts the host's ``/var/run/usbmuxd`` socket and
``/var/lib/lockdown`` pairing records. Frida connects through the host daemon without taking
exclusive access to the USB device. Combine ``--ios`` with ``--re`` to use Frida.

.. code:: sh

   sbclaude run --re --ios -p ~/dev/some-ios-re
   # Run the following commands in the box.
   #           frida-ls-devices            # List the host's paired devices.
   #           frida -U -f com.x.y -l hook.js

Start ``usbmuxd`` and pair the device on the host first. If Frida cannot find the device, check
whether ``idevice_id -l`` lists it on the host.
