Gentoo boxes
============

Use ``--gentoo`` (config key ``gentoo``) to edit and test ebuilds in a Gentoo stage3 image. The
image includes pkgcheck, pkgdev, gentoolkit, portage-utils, Git, and sudo. The Debian image's
reverse-engineering tools, ``webshot``, Qt, and Rust are absent. Options for mounting host tools
still apply.

The first ``run --gentoo`` builds the image. Use ``sbclaude build --gentoo`` to build it in advance.
The agent selects one of four images: ``sbclaude-gentoo:latest``, ``sbclaude-gentoo:opencode``,
``sbclaude-gentoo:muse``, or ``sbclaude-gentoo:codex``. The ``emerge`` and ``ebuild`` commands run
as root. For that reason, ``--gentoo`` implies ``--sudo``.

.. code:: sh

   sbclaude run --gentoo -p ~/dev/my-overlay
   # In the box, run the following commands.
   #           pkgcheck scan
   #           pkgdev manifest
   #           sudo ebuild dev-libs/foo/foo-1.0.ebuild clean test
   #           sudo emerge --oneshot =dev-libs/foo-1.0

Host Portage
------------

On a Gentoo host, sbclaude uses these Portage paths:

- ``/etc/portage`` is copied into the box on first start. Portage accepts binary packages with
  matching USE flags, CFLAGS, and profile settings. Edits to the copy, including ``package.use``
  and ``package.accept_keywords``, persist in the saved box without changing the host config.
- ``/var/db/repos``, read-only.
- ``PKGDIR``, read-only, with ``--usepkg`` added to ``EMERGE_DEFAULT_OPTS``. Dependencies
  install from the host's binary packages instead of compiling.
- ``DISTDIR``, read-write. A download made in the box is available to the host afterwards.

``PKGDIR`` and ``DISTDIR`` are the paths ``portageq`` reports on the host. On a host without
Portage, the box uses the image's configuration and a repository snapshot taken when the image
was built.

The box registers the project as a repository when the project has ``profiles/repo_name``.
``emerge`` and ``ebuild`` then build from the working tree, and a checkout of ``gentoo.git``
replaces the host's copy of the tree.

The box lacks ``CAP_SYS_ADMIN`` and disables the four Portage features that require it:
``ipc-sandbox``, ``mount-sandbox``, ``network-sandbox``, and ``pid-sandbox``. The ``sandbox``,
``usersandbox``, and ``userpriv`` features remain available. Portage also disables ``buildpkg``
because ``PKGDIR`` is read-only.

Host packages with no binary package
------------------------------------

If ``PKGDIR`` lacks a binary package for an ebuild installed on the host, run
``sudo sbclaude-host-quickpkg ATOM...`` inside the box. The helper reads package manifests
(``CONTENTS``) from the host's read-only ``/var/db/pkg`` mount and packages installed files from
the read-only ``/usr`` mount. It installs only the requested packages. Install dependencies
beforehand or include them in the command. Files installed outside ``/usr``, such as files under
``/etc``, are excluded.

Saved state
-----------

A Gentoo box is not removed when its session ends. sbclaude commits its filesystem to
``sbclaude-gentoo-state:<agent>-<project>-<digest>``, and the next Gentoo box for the same
project and agent starts from that image. Packages emerged in one session are present in the
next.

The container's filesystem is saved, including ``/usr``, ``/var/db/pkg``, ``/etc/portage``, and
the parts of the box's home directory that are not mounted. Bind mounts (the project,
``~/.claude``, and the host Portage directories) are not saved, and neither are ``/tmp`` (a
tmpfs) and ``/var/tmp/portage`` (a volume removed with the box).

``docker commit`` copies the container environment into the saved image. For a saved box, sbclaude
writes environment variables, including ``--keyring-keys`` secrets and ``docker_args`` entries, to a
file readable only by your user. It mounts the file at ``/run/sbclaude/env`` instead of passing
``-e`` to Docker. The entrypoint and login shells export the variables. sbclaude deletes the file
when the session ends.

- If closing the terminal or killing sbclaude interrupted a save, sbclaude saves the previous
  box before starting the project's next Gentoo box.
- ``sbclaude stop`` stops a Gentoo box and preserves it for saving.
- If a Gentoo box is already running for the project, a second box starts from the same saved
  image. sbclaude reports that the second box's changes will be discarded on exit.
- ``-i``/``image`` turns saving off.
- Each session adds one image layer. sbclaude warns past 100 layers, and when the Gentoo image
  was rebuilt after the state was saved.

``sbclaude reset`` discards the project's saved state, and ``sbclaude reset --all`` discards
every project's. The next box starts from the image again and copies the host's ``/etc/portage``
afresh. ``sbclaude delete-image`` does not remove saved state.
