Configuration
=============

Put global options under ``[tool.sbclaude]`` in ``~/.config/sbclaude/config.toml`` (the path comes
from ``platformdirs``). A selected profile in ``~/.config/sbclaude/profiles/`` overrides the global
settings. For ``run``, the project's ``[tool.sbclaude]`` table in ``pyproject.toml`` takes
precedence. All keys are optional.

.. code:: toml

   [tool.sbclaude]
   desktop = true  # forward the host desktop session for portal capture and input
   gpg = true  # mount the GnuPG home + agent for signing
   keyring = true  # forward the D-Bus session bus for access to the host keyring
   network = 'host'  # default; "bridge" to isolate the box's network
   re = true  # enable the Ghidra + Android mounts together
   ssh = true  # mount ~/.ssh read-only + forward the ssh-agent for SSH git remotes
   sudo = true  # passwordless sudo in the box (disables no-new-privileges)
   wayland = true  # forward the Wayland socket for GUI apps
   x11 = true  # forward X11 for GUI apps
   # image = "custom:latest"         # force a different image
   # debian_mirror = "http://ftp.us.debian.org/debian" # apt mirror for image builds
   # memory = "8g"                   # override the auto host-RAM cap ("0" disables)
   # cpus = "4"                      # cap CPUs (uncapped by default)
   # recover = true                  # install cc-session-recover in every project (off by default)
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
   rw = []  # the project directory is writable by default

   [tool.sbclaude.env]  # inject fixed vars (e.g. Amazon Bedrock)
   CLAUDE_CODE_USE_BEDROCK = '1'

The keys ``re``, ``ghidra``, ``android``, ``docker``, ``gentoo``, ``gpu``, ``usb``, ``ios``,
``keyring``, ``wayland``, ``desktop``, ``x11``, ``ssh``, ``gpg``, and ``sudo`` default to ``false``.
Set a key to ``true`` to apply the corresponding ``run`` flag by default.

Profiles
--------

Store each profile in ``~/.config/sbclaude/profiles/<name>.toml``. Its ``[tool.sbclaude.profile]``
table accepts the same keys as ``[tool.sbclaude]``.

.. code:: toml

   [tool.sbclaude.profile]
   network = 'bridge'
   ssh = true

   [tool.sbclaude.profile.env]
   ENV_VAR = 'some value'

Select a profile with ``--profile <name>`` on ``run`` or ``build``. To select a default when the
flag is absent, set ``default_profile = "<name>"`` in the global config. At each level of
precedence, sbclaude merges the ``[env]`` tables one variable at a time.

Secrets
-------

Use ``keyring_keys`` when an application reads secrets from environment variables. Each entry has
the form ``NAME=SERVICE``. For example, ``GH_TOKEN=gh:github.com`` exports the GitHub CLI token as
``GH_TOKEN``, and ``GITLAB_TOKEN=glab:gitlab.com`` exports the GitLab CLI token as ``GITLAB_TOKEN``.
For a self-managed instance, use its hostname in the keyring service attribute, for example
``glab:gitlab.example.com``.

sbclaude reads only the selected secrets with libsecret's ``secret-tool`` on the host. Docker
receives the variable names as command-line arguments and the values through the environment.
The values are visible in ``docker inspect`` but do not appear in the process argument list.

Use ``keyring = true`` when an application requires Secret Service. The box receives the whole
D-Bus session bus, including access to all entries in the login keyring and other bus services.

Debian mirror
-------------

When ``deb.debian.org`` is slow, point image builds at a faster archive mirror with
``debian_mirror`` (or ``--debian-mirror`` on ``build``/``run``). Only the image's main archive
URI changes. ``debian-security`` still uses ``deb.debian.org``.

Mounts and environment variables
--------------------------------

``ro`` and ``rw`` accept globs such as ``~/dev*`` and expand ``~``. sbclaude skips missing paths and
unmatched patterns. Each mount uses its absolute host path inside the box. The project (the
current directory or ``-p``) is writable even when its parent is mounted read-only. For example,
mounting ``~/dev`` read-only still permits writes in the project ``~/dev/proj``.

Environment values take precedence in this order, from lowest to highest: managed defaults,
the ``[tool.sbclaude.env]`` table, host variables specified in ``pass_env``, and ``-e KEY=VALUE``.
sbclaude forwards ``AWS_PROFILE`` by default. For Amazon Bedrock, set ``CLAUDE_CODE_USE_BEDROCK=1``,
forward your ``AWS_*`` variables, and mount ``~/.aws`` with ``ro`` if you use profiles.

Python virtual environments
---------------------------

For Python projects, sbclaude sets ``UV_PROJECT_ENVIRONMENT`` to ``.sbclaude-venv`` by default.
``uv sync`` and ``uv run`` use that directory on the project mount across runs. A host-built
``.venv`` can reference an interpreter path that does not exist inside the box. sbclaude mounts the
host ``.venv`` read-only and adds ``/.sbclaude-venv/`` to the project's ``.gitignore`` if absent.

sbclaude recognises a Python project by a top-level ``pyproject.toml``, ``setup.py``, ``setup.cfg``,
``requirements.txt``, or ``Pipfile``, or by a ``.py`` file in the project tree. The search skips dot
directories, ``node_modules``, ``vendor``, and ``target``. Other projects omit the virtual
environment, its environment variables, and its ignore entry.

Override the environment path with ``venv_dir`` or set ``UV_PROJECT_ENVIRONMENT`` via ``[env]`` or
``-e``. To disable automatic environment management, set ``manage_uv_env = false``.

Node normally resolves dependencies in ``node_modules`` at the package root. Yarn Berry's
``YARN_NODE_LINKER=pnp`` changes how modules resolve. sbclaude does not relocate ``node_modules``.
A Linux host can usually reuse dependencies installed in the box.

To store the environment outside the checkout, pass ``--venv-dir DIR`` or set ``venv_dir``. Mount
a Docker volume at that path to reuse it after the container is removed.

.. code:: toml

   [tool.sbclaude]
   docker_args = ['-v', 'sbclaude-venv-cache:/venv-cache']
   venv_dir = '/venv-cache'

Each project gets a separate subdirectory under ``DIR``. Its name combines the project name with
a digest of its absolute path, for example ``/venv-cache/sbclaude-venv-foo-1a2b3c``. Projects at
``~/dev/foo`` and ``~/work/foo`` can share the volume while using separate environments. The
entrypoint creates the directory and grants your user access on a new volume. Setting ``venv_dir``
enables environment management even with ``manage_uv_env = false``. It applies only to Python
projects.

Use ``--no-modify`` or ``modify = false`` to prevent sbclaude from writing to the checkout at
startup:

- sbclaude skips the ``.gitignore`` edit.
- ``UV_PROJECT_ENVIRONMENT`` points under ``/tmp`` in the container unless ``venv_dir`` specifies a
  persistent location. A later ``uv sync`` uses that path. Docker removes the temporary environment
  with the container.
- sbclaude skips the startup ``uv sync`` that can refresh ``uv.lock``. It also skips installation of
  ``cc-session-recover``, including writes to ``.claude/`` and ``HANDOFF.md``. With both
  ``--session-recover`` and ``--no-modify``, sbclaude prints a note and disables recovery.

The project mount remains writable by the agent.

Claude executable and settings
------------------------------

By default, sbclaude mounts the first ``claude`` executable on ``PATH``. Use
``--claude-binary PATH`` or set ``claude_binary`` to select a specific build. The file must exist on
the Docker daemon's host. sbclaude checks that the path points to an executable before Docker can
mount a missing path as an empty directory.

Set ``claude_binary`` in the global config. sbclaude ignores the key in a project's
``pyproject.toml`` to prevent a cloned repository from choosing the program that runs with your
``~/.claude`` credentials.

If the host sets ``CLAUDE_CONFIG_DIR``, sbclaude mounts the specified directory, including
``.claude.json``, ``settings.json``, and history. Claude Code uses it in place of ``~/.claude``.
