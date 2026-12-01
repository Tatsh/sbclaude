# sbclaude

<!-- WISWA-GENERATED-README:START -->

[![Python versions](https://img.shields.io/pypi/pyversions/sbclaude.svg?color=blue&logo=python&logoColor=white)](https://www.python.org/)
[![PyPI - Version](https://img.shields.io/pypi/v/sbclaude)](https://pypi.org/project/sbclaude/)
[![GitHub tag (with filter)](https://img.shields.io/github/v/tag/Tatsh/sbclaude)](https://github.com/Tatsh/sbclaude/tags)
[![License](https://img.shields.io/github/license/Tatsh/sbclaude)](https://github.com/Tatsh/sbclaude/blob/master/LICENSE.txt)
[![GitHub commits since latest release (by SemVer including pre-releases)](https://img.shields.io/github/commits-since/Tatsh/sbclaude/v0.3.0/master)](https://github.com/Tatsh/sbclaude/compare/v0.3.0...master)
[![CodeQL](https://github.com/Tatsh/sbclaude/actions/workflows/codeql.yml/badge.svg)](https://github.com/Tatsh/sbclaude/actions/workflows/codeql.yml)
[![QA](https://github.com/Tatsh/sbclaude/actions/workflows/qa.yml/badge.svg)](https://github.com/Tatsh/sbclaude/actions/workflows/qa.yml)
[![Tests](https://github.com/Tatsh/sbclaude/actions/workflows/tests.yml/badge.svg)](https://github.com/Tatsh/sbclaude/actions/workflows/tests.yml)
[![Coverage Status](https://coveralls.io/repos/github/Tatsh/sbclaude/badge.svg?branch=master)](https://coveralls.io/github/Tatsh/sbclaude?branch=master)
[![Dependabot](https://img.shields.io/badge/Dependabot-enabled-blue?logo=dependabot)](https://github.com/dependabot)
[![Documentation Status](https://readthedocs.org/projects/sbclaude/badge/?version=latest)](https://sbclaude.readthedocs.org/?badge=latest)
[![mypy](https://www.mypy-lang.org/static/mypy_badge.svg)](https://mypy-lang.org/)
[![uv](https://img.shields.io/badge/uv-261230?logo=astral)](https://docs.astral.sh/uv/)
[![pytest](https://img.shields.io/badge/pytest-zz?logo=Pytest&labelColor=black&color=black)](https://docs.pytest.org/en/stable/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Downloads](https://static.pepy.tech/badge/sbclaude/month)](https://pepy.tech/project/sbclaude)
[![Stargazers](https://img.shields.io/github/stars/Tatsh/sbclaude?logo=github&style=flat)](https://github.com/Tatsh/sbclaude/stargazers)
[![pre-commit.ci status](https://results.pre-commit.ci/badge/github/Tatsh/sbclaude/master.svg)](https://results.pre-commit.ci/latest/github/Tatsh/sbclaude/master)
[![Prettier](https://img.shields.io/badge/Prettier-black?logo=prettier)](https://prettier.io/)

[![@Tatsh](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fpublic.api.bsky.app%2Fxrpc%2Fapp.bsky.actor.getProfile%2F%3Factor=did%3Aplc%3Auq42idtvuccnmtl57nsucz72&query=%24.followersCount&label=Follow+%40Tatsh&logo=bluesky&style=social)](https://bsky.app/profile/Tatsh.bsky.social)
[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-Tatsh-black?logo=buymeacoffee)](https://buymeacoffee.com/Tatsh)
[![Libera.Chat](https://img.shields.io/badge/Libera.Chat-Tatsh-black?logo=liberadotchat)](irc://irc.libera.chat/Tatsh)
[![Mastodon Follow](https://img.shields.io/mastodon/follow/109370961877277568?domain=hostux.social&style=social)](https://hostux.social/@Tatsh)
[![Patreon](https://img.shields.io/badge/Patreon-Tatsh2-F96854?logo=patreon)](https://www.patreon.com/Tatsh2)

<!-- WISWA-GENERATED-README:STOP -->

sbclaude runs Claude Code, Codex, Muse Code, or opencode in a Docker container on Linux. It mounts
the project at its host path and runs commands as your user. Claude Code starts with its permission
prompts and built-in sandbox disabled. Code in the box can change files on writable mounts.

## Quick start

Install Docker and the agent you want to run. Then install sbclaude and start it from your project
directory.

```sh
uv tool install sbclaude
sbclaude                     # Start Claude Code in the current project
sbclaude run -r /data        # Mount /data read-only
sbclaude ls                  # List running boxes
sbclaude stop                # Stop this project's boxes
```

The first run builds the image. To build it ahead of time, run `sbclaude build`.
For unreleased features, install from a source checkout with `uv tool install .` or `pipx install .`.

## Documentation

- [Running boxes, command examples, and troubleshooting][getting-started]
- [Codex in the terminal and on your phone][codex]
- [Claude Code, opencode, Muse Code, and MCP servers][agents]
- [Configuration, profiles, and secrets][configuration]
- [Host access and hardening][host-access]
- [Gentoo boxes and saved state][gentoo]
- [Development and reverse-engineering tools][tools]

The [documentation site][documentation] includes the full command reference.

[getting-started]: https://sbclaude.readthedocs.io/en/latest/getting-started.html
[codex]: https://sbclaude.readthedocs.io/en/latest/codex.html
[agents]: https://sbclaude.readthedocs.io/en/latest/agents.html
[configuration]: https://sbclaude.readthedocs.io/en/latest/configuration.html
[host-access]: https://sbclaude.readthedocs.io/en/latest/host-access.html
[gentoo]: https://sbclaude.readthedocs.io/en/latest/gentoo.html
[tools]: https://sbclaude.readthedocs.io/en/latest/tools.html
[documentation]: https://sbclaude.readthedocs.io/en/latest/
