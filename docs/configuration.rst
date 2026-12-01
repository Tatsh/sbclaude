Configuration
=============

All options live under a ``[tool.sbclaude]`` table. They are read from the global file at
``~/.config/sbclaude/config.toml`` (path from ``platformdirs``), overlaid with the selected
profile from ``~/.config/sbclaude/profiles/``, and, for ``run``, overlaid with the target
project's ``pyproject.toml`` ``[tool.sbclaude]`` table — project values win, so a repo can pin
its own defaults. All keys optional:

.. code:: toml

   [tool.sbclaude]
   desktop = true  # forward the host desktop session for portal capture and input
   gpg = true  # mount the GnuPG home + agent for signing
   keyring = true  # forward the D-Bus session bus to reach the host keyring
   network = 'host'  # default; "bridge" to isolate the box's network
   re = true  # enable the Ghidra + Android mounts together
   ssh = true  # mount ~/.ssh read-only + forward the ssh-agent for SSH git remotes
   sudo = true  # passwordless sudo in the box (drops no-new-privileges)
   wayland = true  # forward the Wayland socket for GUI apps
   x11 = true  # forward X11 for GUI apps
   # image = "custom:latest"         # force a different image
   # debian_mirror = "http://ftp.us.debian.org/debian" # apt mirror for image builds
   # memory = "8g"                   # override the auto host-RAM cap ("0" disables)
   # cpus = "4"                      # cap CPUs (uncapped by default)
   # recover = true                  # install cc-session-recover in every project (default: off)
   # modify = false                  # never write into the project directory (same as --no-modify)
   # venv_dir = "/venv-cache"        # store the virtualenv on a volume mounted with docker_args
   # claude_binary = "~/bin/claude"  # mount this claude build rather than the first one on PATH
   # agent = "opencode"              # run opencode instead of claude (same as --agent opencode)
   # agent = "muse"                  # run Muse Code instead of claude (same as --agent muse)
   # agent = "codex"                 # run Codex instead of claude (same as --agent codex)
   # default_profile = "work"        # apply this profile when --profile is absent
   # gentoo = true                   # run the Gentoo image for ebuild work (same as --gentoo)
   # fullscreen = false              # show start-up errors outside the fullscreen terminal
   keyring_keys = ['GH_TOKEN=gh:github.com']  # copy only these host secrets in, as env vars
   pass_env = ['AWS_REGION']  # forward host vars (AWS_PROFILE is default)
   ro = ['~/dev*', '~/ghidra_scripts', '~/Downloads']  # read-only mounts (globs + ~ ok)
   rw = []  # the project dir is always rw automatically

   [tool.sbclaude.env]  # inject fixed vars (e.g. Amazon Bedrock)
   CLAUDE_CODE_USE_BEDROCK = '1'

The toggle keys ``re``, ``ghidra``, ``android``, ``docker``, ``gentoo``, ``gpu``, ``usb``,
``ios``, ``keyring``, ``wayland``, ``desktop``, ``x11``, ``ssh``, ``gpg``, and ``sudo`` mirror
the matching ``run`` flags and default to ``false``; setting a key is the same as always passing
the matching flag.

Profiles
--------

Named profiles live beside the global config in ``~/.config/sbclaude/profiles/<name>.toml`` and
store any key from ``[tool.sbclaude]``, under a ``[tool.sbclaude.profile]`` table:

.. code:: toml

   [tool.sbclaude.profile]
   network = 'bridge'
   ssh = true

   [tool.sbclaude.profile.env]
   ENV_VAR = 'some value'

Select one with ``sbclaude run --profile <name>`` (``build`` accepts the flag as well), or set
``default_profile = "<name>"`` in the global config to apply a profile when ``--profile`` is
absent. An explicit ``--profile`` wins over ``default_profile``. Profile values override the
global config, and the project ``pyproject.toml`` overrides both; the ``[env]`` tables merge key
by key at each step.

Secrets
-------

Prefer ``keyring_keys`` when the applications in the box take their secrets from environment
variables. Each entry is ``NAME=SERVICE``, where NAME is the variable and SERVICE is the keyring
``service`` attribute, so ``GH_TOKEN=gh:github.com`` presents the stored ``gh`` token as
``GH_TOKEN`` and ``GITLAB_TOKEN=glab:gitlab.com`` does the same for ``glab``. Both CLIs store
under their own name and a host, so a self-managed instance takes that host instead, as in
``glab:gitlab.example.com``. Only the named secrets are read, and no bus is forwarded. Reading
uses ``secret-tool``, from libsecret, on the host. The value is passed by name rather than by
value, so it does not appear in the argv of a process other users can list, though
``docker inspect`` shows it as it does every environment variable.

Use ``keyring = true`` when an application cannot take its secret from the environment and
insists on the Secret Service. That forwards the whole D-Bus session bus, which grants every
entry in the login keyring rather than the ones you named, along with the other services on that
bus.

Debian mirror
-------------

When ``deb.debian.org`` is slow, point image builds at a faster archive mirror with
``debian_mirror`` (or ``--debian-mirror`` on ``build``/``run``). Only the image's main archive
URI is rewritten; ``debian-security`` keeps pointing at ``deb.debian.org``.

Mounts and environment variables
--------------------------------

``ro``/``rw`` accept **globs** (``~/dev*`` → every matching dir) and ``~``; non-matching or
missing paths are dropped. Every path is mounted at its real absolute path, so a host path you
paste into a prompt resolves inside the box. The project (cwd or ``-p``) is always read-write
and overlays any read-only parent (e.g. ``~/dev`` ro + ``~/dev/proj`` rw → ``proj`` is
writable).

**Environment variables** — inject with the ``[tool.sbclaude.env]`` table, forward host values
by name with ``pass_env``, or per-run with ``-e KEY=VALUE`` (precedence: managed defaults <
``[tool.sbclaude.env]`` < ``pass_env`` < ``-e``). ``AWS_PROFILE`` is forwarded by default. This
is how you point the box at a different backend such as **Amazon Bedrock**
(``CLAUDE_CODE_USE_BEDROCK=1`` + your ``AWS_*`` vars; mount ``~/.aws`` via ``ro`` if you use
profiles).

Python virtual environments
---------------------------

By default the box sets ``UV_PROJECT_ENVIRONMENT`` to ``.sbclaude-venv``, so
``uv sync``/``uv run`` build the virtualenv there instead of writing ``.venv`` into your
bind-mounted project. A host-built ``.venv`` hard-codes the host interpreter path and would not
resolve in the box anyway, so the two are kept apart; the host's ``.venv`` is additionally
re-mounted read-only so nothing in the box can corrupt it. Beside the project rather than inside
the container because the container is ``--rm``, so a virtualenv in it would be rebuilt from
nothing every run. ``/.sbclaude-venv/`` is appended to the project's ``.gitignore`` (once, and
only when it is not already there) so it stays out of ``git status``. Override the path with
``venv_dir`` (below) or by setting your own ``UV_PROJECT_ENVIRONMENT`` (via ``[env]`` or
``-e``), or disable the behaviour entirely with ``manage_uv_env = false``.

None of it happens unless the project **is** a Python one: a ``pyproject.toml``, ``setup.py``,
``setup.cfg``, ``requirements.txt``, or ``Pipfile`` at the top, or a ``.py`` file anywhere below
it (ignoring dotted directories, ``node_modules``, ``vendor``, and ``target``). A project with
no Python in it gets no ``.sbclaude-venv``, no ``.gitignore`` line, and no virtualenv variables
at all.

There is no clean equivalent for Node — ``node_modules`` is fixed to the package root by Node's
resolver (only Yarn Berry's ``YARN_NODE_LINKER=pnp`` removes it, at the cost of changing module
resolution), and ``node_modules`` built on the box's Linux is usually reusable on a Linux host
anyway, so it is left untouched.

**A virtualenv that outlives the box** — ``--venv-dir DIR`` (config key ``venv_dir``) puts the
box's virtualenv in ``DIR`` instead of beside the project. Combined with a volume in
``docker_args``, the environment survives the box without anything being written into the
project:

.. code:: toml

   [tool.sbclaude]
   docker_args = ['-v', 'sbclaude-venv-cache:/venv-cache']
   venv_dir = '/venv-cache'

``DIR`` gets one subdirectory per project, named after it with a digest of its absolute path
appended (``/venv-cache/sbclaude-venv-foo-1a2b3c``), so a single volume serves every project and
``~/dev/foo`` and ``~/work/foo`` do not end up sharing an environment. The directory is created
and handed to your user by the entrypoint, which is what makes a fresh (root-owned) named volume
usable. ``venv_dir`` applies even with ``manage_uv_env = false`` — naming a directory is asking
for the environment to be managed — but not to a project with no Python in it.

**Leaving the project untouched** — ``--no-modify`` (or ``modify = false``) stops sbclaude
itself writing anything into the directory it was launched from. Three things are suppressed:

- the ``/.sbclaude-venv/`` line is not appended to ``.gitignore``;
- ``UV_PROJECT_ENVIRONMENT`` points inside the container instead of beside the project, so
  neither sbclaude nor a later ``uv sync`` creates a virtualenv there. That path is under
  ``/tmp`` and dies with the box, unless ``venv_dir`` names somewhere that persists;
- the start-up ``uv sync`` is skipped (it refreshes ``uv.lock``), as is the
  ``cc-session-recover`` install, which writes into ``.claude/`` and ``HANDOFF.md``. Asking for
  both ``--session-recover`` and ``--no-modify`` prints a note and leaves recovery off.

This constrains **sbclaude**, not Claude: the project is still bind-mounted read-write and the
agent can edit it exactly as before.

Claude executable and settings
------------------------------

By default, sbclaude mounts the first ``claude`` on ``PATH``. ``--claude-binary PATH`` (config
key ``claude_binary``) names one instead, which is how you pin a session to a particular build
rather than to whatever ``PATH`` reaches first. It must be an executable file — that is checked
up front, because ``docker`` would otherwise bind-mount a missing path as an empty directory and
fail much later with nothing pointing back at the setting. Like every other mount, it has to
exist on the machine the daemon runs on.

Unlike every other key, ``claude_binary`` is read from the **global** config only: a project's
``pyproject.toml`` cannot set it. It names what the box executes as claude, with your
``~/.claude`` credentials mounted, so letting a cloned repository choose it would be arbitrary
code execution on behalf of whoever cloned it.

**Alternate config dir** — if ``CLAUDE_CONFIG_DIR`` is set on the host, sbclaude mounts that
directory (its ``.claude.json``, ``settings.json``, history) and points claude at it inside the
box instead of ``~/.claude``.
