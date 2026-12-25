"""Tests for docker orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
import hashlib
import io
import json
import logging
import os
import socket
import subprocess as sp
import tarfile
import tempfile
import time

import docker.errors
import pytest

from sbclaude import container

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from unittest.mock import MagicMock

    from pytest_mock import MockerFixture

    from sbclaude.typing import Distro


def _box_launches(popen: MagicMock) -> int:
    # The patched Popen also sees the git calls build_run_argv makes, which are passed through.
    return sum(list(call[0][0][:2]) == ['docker', 'run'] for call in popen.call_args_list)


def test_default_name() -> None:
    assert container.default_name(Path('/a/b/My Proj')) == 'sbclaude-My-Proj'


def test_unique_name() -> None:
    name = container.unique_name(Path('/a/b/My Proj'))
    assert name.startswith('sbclaude-My-Proj-')
    assert name != container.unique_name(Path('/a/b/My Proj'))


def test_uv_project_environment() -> None:
    assert container.uv_project_environment(Path('/a/b/My Proj')) == '/a/b/My Proj/.sbclaude-venv'


def test_uv_project_environment_is_never_the_host_venv() -> None:
    project = Path('/a/b/proj')
    assert container.uv_project_environment(project) != str(project / '.venv')


def test_transient_uv_project_environment_is_outside_the_project() -> None:
    project = Path('/a/b/My Proj')
    value = container.transient_uv_project_environment(project)
    assert Path(value).is_absolute()
    assert not value.startswith(str(project))
    assert value.startswith('/tmp/sbclaude-venv-My-Proj-')  # ruff: ignore[hardcoded-temp-file]


def test_uv_project_environment_in_is_under_the_given_directory() -> None:
    value = container.uv_project_environment_in('/venv-cache/', Path('/a/b/My Proj'))
    assert value.startswith('/venv-cache/sbclaude-venv-My-Proj-')
    assert Path(value).parent == Path('/venv-cache')


def test_uv_project_environment_in_separates_same_named_projects() -> None:
    directory = '/venv-cache'
    assert (container.uv_project_environment_in(directory, Path('/a/foo'))
            != container.uv_project_environment_in(directory, Path('/b/foo')))


@pytest.mark.parametrize('marker', ['pyproject.toml', 'setup.py', 'requirements.txt'])
def test_is_python_project_by_marker(marker: str, tmp_path: Path) -> None:
    (tmp_path / marker).write_text('')
    assert container.is_python_project(tmp_path) is True


def test_is_python_project_by_nested_source_file(tmp_path: Path) -> None:
    (tmp_path / 'src' / 'pkg').mkdir(parents=True)
    (tmp_path / 'src' / 'pkg' / 'thing.py').write_text('')
    assert container.is_python_project(tmp_path) is True


def test_is_python_project_without_python(tmp_path: Path) -> None:
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'index.ts').write_text('')
    assert container.is_python_project(tmp_path) is False


def test_is_python_project_ignores_dependency_trees(tmp_path: Path) -> None:
    for directory in ('node_modules', '.git'):
        (tmp_path / directory / 'dep').mkdir(parents=True)
        (tmp_path / directory / 'dep' / 'thing.py').write_text('')
    assert container.is_python_project(tmp_path) is False


def test_host_venv_mounted_read_only(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.claude_binary', return_value=Path('/usr/bin/claude'))
    (tmp_path / '.venv' / 'bin').mkdir(parents=True)
    argv, _ = container.build_run_argv(container.RunSpec(name='n', project=tmp_path))
    assert f'{tmp_path}/.venv:{tmp_path}/.venv:ro' in argv


def test_host_venv_not_mounted_when_absent(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.claude_binary', return_value=Path('/usr/bin/claude'))
    argv, _ = container.build_run_argv(container.RunSpec(name='n', project=tmp_path))
    assert not any('.venv' in arg for arg in argv)


def test_exclude_venv_from_git_adds_entry(tmp_path: Path) -> None:
    (tmp_path / '.git').mkdir()
    assert container.exclude_venv_from_git(tmp_path) is True
    assert '/.sbclaude-venv/' in (tmp_path / '.gitignore').read_text().splitlines()


def test_exclude_venv_from_git_is_idempotent(tmp_path: Path) -> None:
    (tmp_path / '.git').mkdir()
    assert container.exclude_venv_from_git(tmp_path) is True
    assert container.exclude_venv_from_git(tmp_path) is False
    text = (tmp_path / '.gitignore').read_text()
    assert text.count('/.sbclaude-venv/') == 1


def test_exclude_venv_from_git_keeps_existing_entries(tmp_path: Path) -> None:
    (tmp_path / '.git').mkdir()
    (tmp_path / '.gitignore').write_text('# a comment\n/scratch/\n')
    assert container.exclude_venv_from_git(tmp_path) is True
    lines = (tmp_path / '.gitignore').read_text().splitlines()
    assert lines[:2] == ['# a comment', '/scratch/']
    assert '/.sbclaude-venv/' in lines


def test_exclude_venv_from_git_without_a_repository(tmp_path: Path) -> None:
    assert container.exclude_venv_from_git(tmp_path) is False


def test_exclude_venv_from_git_unreadable(tmp_path: Path, mocker: MockerFixture) -> None:
    (tmp_path / '.git').mkdir()
    (tmp_path / '.gitignore').write_text('node_modules/\n')
    mocker.patch('sbclaude.container.Path.read_text', side_effect=OSError('denied'))
    assert container.exclude_venv_from_git(tmp_path) is False


def test_exclude_venv_from_git_unwritable(tmp_path: Path, mocker: MockerFixture) -> None:
    (tmp_path / '.git').mkdir()
    mocker.patch('sbclaude.container.Path.open', side_effect=OSError('read-only file system'))
    assert container.exclude_venv_from_git(tmp_path) is False


def test_claude_binary_missing(mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.which', return_value=None)
    with pytest.raises(FileNotFoundError):
        container.claude_binary()


def test_claude_binary_override_is_used(mocker: MockerFixture, tmp_path: Path) -> None:
    which = mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    override = tmp_path / 'claude'
    override.write_text('')
    override.chmod(0o755)
    assert container.claude_binary(str(override)) == override
    assert not which.called


def test_claude_binary_override_expands_home(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'HOME': str(tmp_path)})
    override = tmp_path / 'claude'
    override.write_text('')
    override.chmod(0o755)
    assert container.claude_binary('~/claude') == override


@pytest.mark.parametrize('directory', [True, False])
def test_claude_binary_override_must_be_an_executable_file(tmp_path: Path, *,
                                                           directory: bool) -> None:
    target = tmp_path / 'claude'
    if directory:
        target.mkdir()
        target.chmod(0o755)
    else:
        target.write_text('')
        target.chmod(0o644)
    with pytest.raises(FileNotFoundError):
        container.claude_binary(str(target))


def test_claude_binary_override_resolves_a_version_symlink(tmp_path: Path) -> None:
    target = tmp_path / 'claude-1.2.3'
    target.write_text('')
    target.chmod(0o755)
    link = tmp_path / 'claude'
    link.symlink_to(target)
    assert container.claude_binary(str(link)) == target.resolve()


def test_build_run_argv_mounts_a_relative_override_at_its_absolute_path(
        mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    override = tmp_path / 'elf-claude'
    override.write_text('')
    override.chmod(0o755)
    project = tmp_path / 'p'
    project.mkdir()
    monkeypatch.chdir(tmp_path)
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', claude_binary='elf-claude'))
    # Docker reads a source with no slash in it as a named volume, so a relative path would mount
    # an empty volume over the binary rather than the file.
    assert f'{override.resolve()}:/usr/local/bin/claude:ro' in argv
    assert 'elf-claude:/usr/local/bin/claude:ro' not in argv


def test_build_run_argv_mounts_the_overridden_binary(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    override = tmp_path / 'elf-claude'
    override.write_text('')
    override.chmod(0o755)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', claude_binary=str(override)))
    assert f'{override}:/usr/local/bin/claude:ro' in argv
    assert '/usr/bin/claude:/usr/local/bin/claude:ro' not in argv


def test_build_run_argv_basic(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'proj'
    project.mkdir()
    argv, cleanup = container.build_run_argv(
        container.RunSpec(project=project, name='sbclaude-proj'))
    assert argv[:3] == ['docker', 'run', '--rm']
    assert 'sbclaude-proj' in argv
    assert f'{project}:{project}' in argv
    assert argv[-1] == container.IMAGE_BASE
    assert cleanup is None


def test_build_run_argv_defaults_to_host_network(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert argv[argv.index('--network') + 1] == 'host'


def test_build_run_argv_re_uses_base_image(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'proj'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_re=True))
    assert argv[-1] == container.IMAGE_BASE


def test_build_run_argv_patches_settings(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    claude_dir = tmp_path / '.claude'
    claude_dir.mkdir()
    (claude_dir / 'settings.json').write_text('{"sandbox": {"enabled": true}, "keep": 1}')
    project = tmp_path / 'p'
    project.mkdir()
    _, cleanup = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert cleanup is not None
    data = json.loads(cleanup.read_text())
    assert data['sandbox'] == {'enabled': False}
    assert data['skipDangerousModePermissionPrompt']
    assert data['tui'] == 'fullscreen'
    assert data['keep'] == 1
    cleanup.unlink()


def test_build_run_argv_extra_mounts(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    ro = tmp_path / 'ro'
    ro.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', ro=[ro], rw=[project]))
    assert f'{ro}:{ro}:ro' in argv
    # The project is skipped from rw extras (already mounted rw).
    assert argv.count(f'{project}:{project}') == 1


def test_build_run_argv_gitconfig_includes(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    gitconfig = tmp_path / '.gitconfig'
    gitconfig.write_text('[include]\n')
    included = tmp_path / 'work.gitconfig'
    included.write_text('[user]\n')
    out = (f'file:{gitconfig}\tinclude.path={included}\n'
           f'file:{included}\tuser.email=work@example.com\n')
    mocker.patch('sbclaude.container.sp.run', return_value=mocker.MagicMock(stdout=out))
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert f'{gitconfig}:{gitconfig}:ro' in argv
    assert f'{included}:{included}:ro' in argv


@pytest.mark.parametrize('exc', [FileNotFoundError(), sp.CalledProcessError(128, 'git')])
def test_build_run_argv_gitconfig_fallback(exc: Exception, mocker: MockerFixture,
                                           tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    gitconfig = tmp_path / '.gitconfig'
    gitconfig.write_text('[user]\n')
    mocker.patch('sbclaude.container.sp.run', side_effect=exc)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert f'{gitconfig}:{gitconfig}:ro' in argv


def test_build_run_argv_no_fullscreen_leaves_the_tui_alone(mocker: MockerFixture,
                                                           tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    claude_dir = tmp_path / '.claude'
    claude_dir.mkdir()
    (claude_dir / 'settings.json').write_text('{"tui": "compact"}')
    project = tmp_path / 'p'
    project.mkdir()
    _, cleanup = container.build_run_argv(
        container.RunSpec(project=project, name='n', fullscreen=False))
    assert cleanup is not None
    data = json.loads(cleanup.read_text())
    assert data['tui'] == 'compact'
    assert data['sandbox'] == {'enabled': False}
    cleanup.unlink()


@pytest.mark.parametrize('code', [125, 126, 127])
def test_run_reports_a_container_that_never_started(code: int, capsys: pytest.CaptureFixture[str],
                                                    docker_run: Callable[..., MagicMock],
                                                    mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    mocker.patch('sbclaude.container.time', monotonic=time.monotonic)
    popen = docker_run(code, b'docker: Error response from daemon: unresolvable CDI devices\n')
    to_syslog = mocker.patch('sbclaude.container.syslog.syslog')
    project = tmp_path / 'p'
    project.mkdir()
    assert container.run(container.RunSpec(project=project, name='n')) == code
    err = capsys.readouterr().err
    assert 'unresolvable CDI devices' in err
    assert 'did not start' in err
    assert 'attempt 3 of 3' in err
    assert 'Giving up.' in err
    assert _box_launches(popen) == 3
    logged = '\n'.join(call[0][1] for call in to_syslog.call_args_list)
    assert 'unresolvable CDI devices' in logged
    assert 'docker run' in logged


def test_run_unlocks_the_gpg_agent_from_the_terminal(docker_run: Callable[..., MagicMock],
                                                     mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', side_effect=lambda name: f'/usr/bin/{name}')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    mocker.patch('sbclaude.container.syslog.syslog')
    mocker.patch('sbclaude.container.sys.stdin.isatty', return_value=True)
    mocker.patch('sbclaude.container.sys.stdin.fileno', return_value=0)
    mocker.patch('sbclaude.container.os.ttyname', return_value='/dev/pts/7')
    run = mocker.patch('sbclaude.container.sp.run')
    run.return_value.returncode = 0
    run.return_value.stdout = ''
    docker_run([0])
    project = tmp_path / 'p'
    project.mkdir()
    container.run(container.RunSpec(project=project, name='n', use_gpg=True))
    commands = [call[0][0] for call in run.call_args_list if call[0]]
    assert ('/usr/bin/gpg-connect-agent', 'updatestartuptty', '/bye') in commands
    assert any(command[:2] == ('/usr/bin/gpg', '--clearsign') for command in commands)
    assert all(call.kwargs['env']['GPG_TTY'] == '/dev/pts/7' for call in run.call_args_list
               if call[0] and call[0][0][0].startswith('/usr/bin/gpg'))


def test_run_reports_a_gpg_key_it_cannot_unlock(capsys: pytest.CaptureFixture[str],
                                                docker_run: Callable[..., MagicMock],
                                                mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which',
                 side_effect=lambda name: None
                 if name == 'gpg-connect-agent' else f'/usr/bin/{name}')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    mocker.patch('sbclaude.container.syslog.syslog')
    mocker.patch('sbclaude.container.sys.stdin.isatty', return_value=True)
    mocker.patch('sbclaude.container.sys.stdin.fileno', return_value=0)
    mocker.patch('sbclaude.container.os.ttyname', return_value='/dev/pts/7')
    run = mocker.patch('sbclaude.container.sp.run')
    run.return_value.returncode = 2
    run.return_value.stdout = ''
    docker_run([0])
    project = tmp_path / 'p'
    project.mkdir()
    container.run(container.RunSpec(project=project, name='n', use_gpg=True))
    commands = [call[0][0] for call in run.call_args_list if call[0]]
    assert not any('updatestartuptty' in command for command in commands)
    assert 'could not unlock the signing key' in capsys.readouterr().err


def test_run_skips_the_gpg_unlock_without_a_terminal(docker_run: Callable[..., MagicMock],
                                                     mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', side_effect=lambda name: f'/usr/bin/{name}')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    mocker.patch('sbclaude.container.syslog.syslog')
    mocker.patch('sbclaude.container.sys.stdin.isatty', return_value=False)
    run = mocker.patch('sbclaude.container.sp.run')
    run.return_value.stdout = ''
    docker_run([0])
    project = tmp_path / 'p'
    project.mkdir()
    container.run(container.RunSpec(project=project, name='n', use_gpg=True))
    assert not any(call[0] and '--clearsign' in call[0][0] for call in run.call_args_list)


def test_run_stops_retrying_once_a_box_starts(capsys: pytest.CaptureFixture[str],
                                              docker_run: Callable[..., MagicMock],
                                              mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    mocker.patch('sbclaude.container.time', monotonic=time.monotonic)
    mocker.patch('sbclaude.container.syslog.syslog')
    popen = docker_run([125, 0])
    project = tmp_path / 'p'
    project.mkdir()
    assert container.run(container.RunSpec(project=project, name='n')) == 0
    assert _box_launches(popen) == 2
    assert 'Giving up.' not in capsys.readouterr().err


def test_run_points_at_no_fullscreen_when_a_session_dies_at_once(capsys: pytest.CaptureFixture[str],
                                                                 docker_run: Callable[...,
                                                                                      MagicMock],
                                                                 mocker: MockerFixture,
                                                                 tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    mocker.patch('sbclaude.container.time', monotonic=time.monotonic)
    docker_run(1)
    to_syslog = mocker.patch('sbclaude.container.syslog.syslog')
    project = tmp_path / 'p'
    project.mkdir()
    container.run(container.RunSpec(project=project, name='n'))
    assert '--no-fullscreen' in capsys.readouterr().err
    assert any('docker run' in call[0][1] for call in to_syslog.call_args_list)


def test_run_does_not_blame_the_tui_without_it(capsys: pytest.CaptureFixture[str],
                                               docker_run: Callable[..., MagicMock],
                                               mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    mocker.patch('sbclaude.container.time', monotonic=time.monotonic)
    docker_run(1)
    mocker.patch('sbclaude.container.syslog.syslog')
    project = tmp_path / 'p'
    project.mkdir()
    container.run(container.RunSpec(project=project, name='n', fullscreen=False))
    err = capsys.readouterr().err
    assert 'exited with 1' in err
    assert '--no-fullscreen' not in err


def test_run_survives_a_syslog_that_cannot_be_written(capsys: pytest.CaptureFixture[str],
                                                      docker_run: Callable[..., MagicMock],
                                                      mocker: MockerFixture,
                                                      tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    mocker.patch('sbclaude.container.time', monotonic=time.monotonic)
    docker_run(125)
    mocker.patch('sbclaude.container.syslog.openlog', side_effect=OSError('no /dev/log'))
    project = tmp_path / 'p'
    project.mkdir()
    assert container.run(container.RunSpec(project=project, name='n')) == 125
    err = capsys.readouterr().err
    assert 'could not write to syslog' in err
    assert 'did not start' in err


@pytest.mark.parametrize(('code', 'seconds'), [(0, 0.0), (130, 0.0), (1, 30.0)])
def test_run_stays_quiet_when_there_is_nothing_to_explain(code: int, seconds: float,
                                                          capsys: pytest.CaptureFixture[str],
                                                          docker_run: Callable[..., MagicMock],
                                                          mocker: MockerFixture,
                                                          tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    docker_run(code)
    mocker.patch('sbclaude.container.time').monotonic.side_effect = [0.0, seconds]
    project = tmp_path / 'p'
    project.mkdir()
    container.run(container.RunSpec(project=project, name='n'))
    assert not capsys.readouterr().err


def test_run_invokes_subprocess(docker_run: Callable[..., MagicMock], mocker: MockerFixture,
                                tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    mocker.patch('sbclaude.container.syslog.syslog')
    popen = docker_run(7)
    project = tmp_path / 'p'
    project.mkdir()
    assert container.run(container.RunSpec(project=project, name='n')) == 7
    assert popen.call_args[0][0][:2] == ['docker', 'run']


def test_shell_invokes_docker_as_mapped_user(mocker: MockerFixture) -> None:
    ctr = mocker.MagicMock()
    ctr.attrs = {
        'Config': {
            'Env': ['HOST_UID=1234', 'HOST_USER=someone', 'HOST_HOME=/home/someone', 'NOT_A_PAIR']
        }
    }
    client = mocker.MagicMock()
    client.containers.get.return_value = ctr
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    completed = mocker.patch('sbclaude.container.sp.run')
    completed.return_value.returncode = 0
    assert container.shell('n') == 0
    # No -w: the shell starts in the container's own working directory, the project.
    assert completed.call_args[0][0] == [
        'docker', 'exec', '-it', '-u', '1234', '-e', 'HOME=/home/someone', '-e', 'USER=someone',
        '-e', 'LOGNAME=someone', 'n', 'bash', '-l'
    ]


def test_shell_falls_back_to_host_identity(mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.docker.from_env',
                 side_effect=docker.errors.DockerException('no daemon'))
    mocker.patch('sbclaude.container.os.getuid', return_value=4321)
    mocker.patch('sbclaude.container.getpass.getuser', return_value='hostuser')
    mocker.patch('sbclaude.container.Path.home', return_value=Path('/home/hostuser'))
    completed = mocker.patch('sbclaude.container.sp.run')
    completed.return_value.returncode = 0
    assert container.shell('n') == 0
    argv = completed.call_args[0][0]
    assert argv[argv.index('-u') + 1] == '4321'
    assert 'HOME=/home/hostuser' in argv
    assert 'USER=hostuser' in argv


def test_shell_root(mocker: MockerFixture) -> None:
    from_env = mocker.patch('sbclaude.container.docker.from_env')
    completed = mocker.patch('sbclaude.container.sp.run')
    completed.return_value.returncode = 0
    assert container.shell('n', root=True) == 0
    assert completed.call_args[0][0] == ['docker', 'exec', '-it', 'n', 'bash', '-l']
    assert not from_env.called


def test_list_managed(mocker: MockerFixture) -> None:
    ctr = mocker.MagicMock()
    ctr.name = 'sbclaude-x'
    ctr.status = 'running'
    ctr.labels = {'sbclaude.project': '/p'}
    ctr.image.tags = ['sbclaude:latest']
    client = mocker.MagicMock()
    client.containers.list.return_value = [ctr]
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    out = list(container.list_managed())
    assert out == [{
        'name': 'sbclaude-x',
        'image': 'sbclaude:latest',
        'status': 'running',
        'project': '/p'
    }]


def test_stop_named(mocker: MockerFixture) -> None:
    ctr = mocker.MagicMock()
    ctr.name = 'n'
    client = mocker.MagicMock()
    client.containers.list.return_value = [ctr]
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    assert list(container.stop('n')) == ['n']
    ctr.remove.assert_called_once_with(force=True)


def test_stop_by_project(mocker: MockerFixture) -> None:
    ctr = mocker.MagicMock()
    ctr.name = 'sbclaude-p-abc123'
    client = mocker.MagicMock()
    client.containers.list.return_value = [ctr]
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    assert list(container.stop(project=Path('/p'))) == ['sbclaude-p-abc123']
    ctr.remove.assert_called_once_with(force=True)
    assert client.containers.list.call_args.kwargs['filters'] == {
        'label': ['sbclaude.managed=1', 'sbclaude.project=/p']
    }


def test_project_containers(mocker: MockerFixture) -> None:
    ctr = mocker.MagicMock()
    ctr.name = 'sbclaude-p-abc123'
    client = mocker.MagicMock()
    client.containers.list.return_value = [ctr]
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    assert container.project_containers(Path('/p')) == ['sbclaude-p-abc123']


def test_build_images(mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    client.api.build.return_value = [{
        'stream': 'Step 1/2\n'
    }, {
        'stream': '  '
    }, {
        'stream': 'Successfully built\n'
    }]
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    lines = list(container.build_images())
    assert any('Building sbclaude:latest' in line for line in lines)
    assert 'Step 1/2' in lines


def test_build_images_raises_on_error(mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    client.api.build.return_value = [{'stream': 'Step 1/2\n'}, {'error': 'boom'}, {'stream': 'x\n'}]
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    lines: list[str] = []
    # extend appends as it iterates, so what was yielded before the raise is kept.
    with pytest.raises(docker.errors.BuildError):
        lines.extend(container.build_images())
    # The failing step is reported before the generator gives up, and nothing after it is run.
    assert 'boom' in lines
    assert 'x' not in lines


def test_build_images_debian_mirror(mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    client.api.build.return_value = [{'stream': 'ok\n'}]
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    list(container.build_images(debian_mirror='http://ftp.us.debian.org/debian/'))
    # Trailing slash stripped, and the single build receives the mirror argument.
    assert client.api.build.call_args.kwargs['dockerfile'] == 'Dockerfile'
    assert client.api.build.call_args.kwargs['buildargs'] == {
        'DEBIAN_MIRROR': 'http://ftp.us.debian.org/debian'
    }


def test_build_images_no_mirror_passes_none(mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    client.api.build.return_value = [{'stream': 'ok\n'}]
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    list(container.build_images())
    assert client.api.build.call_args.kwargs['buildargs'] is None


def test_ensure_image_passes_debian_mirror(mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.image_up_to_date', return_value=False)
    mocker.patch('sbclaude.container.image_exists', return_value=False)
    build = mocker.patch('sbclaude.container.build_images', return_value=iter(['built']))
    container.ensure_image(container.IMAGE_BASE, debian_mirror='http://m/debian')
    build.assert_called_once_with(debian_mirror='http://m/debian', distro='debian')


def test_build_run_argv_android(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    sdk = tmp_path / 'sdk'
    sdk.mkdir()
    (tmp_path / '.android').mkdir()
    mocker.patch.dict(os.environ, {'ANDROID_HOME': str(sdk)})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_android=True))
    assert f'{sdk}:{sdk}:ro' in argv
    assert f'{tmp_path / ".android"}:{tmp_path / ".android"}' in argv


def test_build_run_argv_android_sdk_absent(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ANDROID_SDK_UPDATE_MANAGER_DIR', tmp_path / 'absent-manager')
    mocker.patch('sbclaude.container.KVM_DEVICE', tmp_path / 'absent-kvm')
    mocker.patch.dict(os.environ, {'ANDROID_HOME': str(tmp_path / 'absent-sdk')})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_android=True))
    assert not any('absent' in arg for arg in argv)


def test_build_run_argv_android_update_manager_and_kvm(mocker: MockerFixture,
                                                       tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    manager = tmp_path / 'sdk-update-manager'
    manager.mkdir()
    kvm = tmp_path / 'kvm'
    kvm.write_text('')
    mocker.patch('sbclaude.container.ANDROID_SDK_UPDATE_MANAGER_DIR', manager)
    mocker.patch('sbclaude.container.KVM_DEVICE', kvm)
    mocker.patch.dict(os.environ, {'ANDROID_HOME': str(tmp_path / 'absent-sdk')})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_android=True))
    assert f'{manager}:{manager}:ro' in argv
    assert argv[argv.index('--device') + 1] == str(kvm)
    assert argv[argv.index('--group-add') + 1] == str(kvm.stat().st_gid)


def test_build_run_argv_pentoo_tools(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    jadx = tmp_path / 'jadx-bin'
    jadx.mkdir()
    mocker.patch('sbclaude.container.PENTOO_TOOL_DIRS', (jadx, tmp_path / 'absent-apktool'))
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_re=True))
    assert f'{jadx}:{jadx}:ro' in argv
    assert not any('absent' in arg for arg in argv)


def test_build_run_argv_ghidra(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    ghidra = tmp_path / 'ghidra'
    ghidra.mkdir()
    mocker.patch('sbclaude.container.GHIDRA_DIR', ghidra)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n',
                                                         use_ghidra=True))
    assert f'{ghidra}:{ghidra}:ro' in argv


def test_build_run_argv_ghidra_absent(mocker: MockerFixture, tmp_path: Path,
                                      caplog: pytest.LogCaptureFixture) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    ghidra = tmp_path / 'absent-ghidra'
    mocker.patch('sbclaude.container.GHIDRA_DIR', ghidra)
    project = tmp_path / 'p'
    project.mkdir()
    with caplog.at_level(logging.WARNING, logger='sbclaude.container'):
        argv, _ = container.build_run_argv(
            container.RunSpec(project=project, name='n', use_ghidra=True))
    assert not any('absent-ghidra' in arg for arg in argv)
    assert any(record.levelno == logging.WARNING and str(ghidra) in record.getMessage()
               for record in caplog.records)


def test_build_run_argv_usb(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    usb = tmp_path / 'usb'
    usb.mkdir()
    mocker.patch('sbclaude.container.USB_DEVICE_DIR', usb)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_usb=True))
    assert f'{usb}:{usb}' in argv


def test_build_run_argv_usb_absent(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.USB_DEVICE_DIR', tmp_path / 'absent-usb')
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_usb=True))
    assert not any('absent-usb' in arg for arg in argv)


def test_build_run_argv_gpu(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.gpu_ready', return_value=True)
    dev = tmp_path / 'nvidia0'
    dev.write_text('')
    mocker.patch('sbclaude.container.NVIDIA_DEVICES', (dev, tmp_path / 'absent-nvidiactl'))
    mocker.patch('sbclaude.container.DRI_DEVICE_DIR', tmp_path / 'absent-dri')
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_gpu=True))
    assert argv[argv.index('--gpus') + 1] == 'all'
    # `graphics` is required for the GL/EGL/Vulkan userspace, not just CUDA.
    assert 'NVIDIA_DRIVER_CAPABILITIES=compute,utility,graphics' in argv
    assert argv[argv.index('--device') + 1] == str(dev)
    assert str(tmp_path / 'absent-nvidiactl') not in argv
    assert argv[argv.index('--group-add') + 1] == str(dev.stat().st_gid)


def test_build_run_argv_gpu_x11_adds_display_cap(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.gpu_ready', return_value=True)
    mocker.patch('sbclaude.container.NVIDIA_DEVICES', ())
    mocker.patch('sbclaude.container.DRI_DEVICE_DIR', tmp_path / 'absent-dri')
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_gpu=True, use_x11=True))
    assert 'NVIDIA_DRIVER_CAPABILITIES=compute,utility,graphics,display' in argv


def test_build_run_argv_gpu_when_none_answers(capsys: pytest.CaptureFixture[str],
                                              mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.gpu_ready', return_value=False)
    mocker.patch('sbclaude.container.DRI_DEVICE_DIR', tmp_path / 'absent-dri')
    to_syslog = mocker.patch('sbclaude.container.syslog.syslog')
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_gpu=True))
    assert '--gpus' not in argv
    assert not any(arg.startswith('NVIDIA_DRIVER_CAPABILITIES') for arg in argv)
    assert 'no NVIDIA GPU answered' in capsys.readouterr().err
    assert to_syslog.called


def test_gpu_ready_when_a_device_is_listed(mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/nvidia-smi')
    run = mocker.patch('sbclaude.container.sp.run')
    run.return_value.stdout = 'GPU 0: NVIDIA GeForce RTX 4090 (UUID: GPU-abc)\n'
    assert container.gpu_ready() is True
    assert run.call_count == 1


def test_gpu_ready_retries_a_card_still_waking(mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/nvidia-smi')
    mocker.patch('sbclaude.container.time', monotonic=time.monotonic)
    run = mocker.patch('sbclaude.container.sp.run',
                       side_effect=[
                           sp.CalledProcessError(9, 'nvidia-smi'),
                           mocker.MagicMock(stdout='No devices were found\n'),
                           mocker.MagicMock(stdout='GPU 0: NVIDIA A2000 (UUID: GPU-abc)\n')
                       ])
    assert container.gpu_ready() is True
    assert run.call_count == 3


@pytest.mark.parametrize(
    'outcome',
    [sp.CalledProcessError(9, 'nvidia-smi'),
     sp.TimeoutExpired('nvidia-smi', 5.0),
     OSError('gone')])
def test_gpu_ready_gives_up(outcome: Exception, mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/nvidia-smi')
    sleep = mocker.patch('sbclaude.container.time', monotonic=time.monotonic).sleep
    run = mocker.patch('sbclaude.container.sp.run', side_effect=outcome)
    assert container.gpu_ready() is False
    assert run.call_count == 3
    assert sleep.call_count == 2


@pytest.mark.parametrize('present', [True, False])
def test_gpu_ready_without_the_probe_falls_back_to_device_nodes(mocker: MockerFixture,
                                                                tmp_path: Path, *,
                                                                present: bool) -> None:
    mocker.patch('sbclaude.container.which', return_value=None)
    dev = tmp_path / 'nvidia0'
    if present:
        dev.write_text('')
    mocker.patch('sbclaude.container.NVIDIA_DEVICES', (dev,))
    assert container.gpu_ready() is present


def test_build_run_argv_gpu_passes_dri_render_nodes(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.gpu_ready', return_value=True)
    mocker.patch('sbclaude.container.NVIDIA_DEVICES', ())
    dri = tmp_path / 'dri'
    dri.mkdir()
    (node := dri / 'renderD128').write_text('')
    (dri / 'card0').write_text('')  # Not a render node; must not be passed through.
    mocker.patch('sbclaude.container.DRI_DEVICE_DIR', dri)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_gpu=True))
    assert argv[argv.index('--device') + 1] == str(node)
    assert str(dri / 'card0') not in argv


def test_build_run_argv_ios(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    sock_path = tmp_path / 'usbmuxd'
    lockdown = tmp_path / 'lockdown'
    lockdown.mkdir()
    mocker.patch('sbclaude.container.USBMUXD_SOCKET', sock_path)
    mocker.patch('sbclaude.container.LOCKDOWN_DIR', lockdown)
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_ios=True))
    assert f'{sock_path}:{sock_path}' in argv
    assert f'{lockdown}:{lockdown}:ro' in argv


def test_build_run_argv_ios_no_socket(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.USBMUXD_SOCKET', tmp_path / 'absent')
    mocker.patch('sbclaude.container.LOCKDOWN_DIR', tmp_path / 'absent-lockdown')
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_ios=True))
    assert not any('usbmuxd' in arg or 'absent' in arg for arg in argv)


def test_build_run_argv_ssh(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    ssh = tmp_path / '.ssh'
    ssh.mkdir()
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_ssh=True))
    assert f'{ssh}:{ssh}:ro' in argv


def test_build_run_argv_ssh_symlink_target(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'SSH_AUTH_SOCK': ''})
    ssh = tmp_path / '.ssh'
    (ssh / 'nested').mkdir(parents=True)
    dotfiles = tmp_path / 'dotfiles'
    dotfiles.mkdir()
    (config := dotfiles / 'config').write_text('Host x\n')
    (key := dotfiles / 'id_ed25519').write_text('key\n')
    (ssh / 'config').symlink_to(config)
    (ssh / 'nested' / 'id_ed25519').symlink_to(key)
    (ssh / 'known_hosts').write_text('host\n')
    (ssh / 'dangling').symlink_to(tmp_path / 'absent')
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_ssh=True))
    assert f'{config}:{config}:ro' in argv
    assert f'{key}:{key}:ro' in argv
    # A link with no target on the host cannot be mounted.
    assert not any('absent' in arg for arg in argv)


def test_build_run_argv_ssh_internal_symlink(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'SSH_AUTH_SOCK': ''})
    ssh = tmp_path / '.ssh'
    ssh.mkdir()
    (real := ssh / 'id_rsa').write_text('key\n')
    (ssh / 'id_default').symlink_to(real)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_ssh=True))
    # The target is already inside the mounted ~/.ssh, so no separate mount is added.
    assert argv.count(f'{real}:{real}:ro') == 0


def test_build_run_argv_ssh_symlink_dir(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'SSH_AUTH_SOCK': ''})
    ssh = tmp_path / '.ssh'
    ssh.mkdir()
    keys = tmp_path / 'dotfiles' / 'keys'
    keys.mkdir(parents=True)
    vault = tmp_path / 'vault'
    vault.mkdir()
    (nested := vault / 'id_ed25519').write_text('key\n')
    (keys / 'id_ed25519').symlink_to(nested)
    (ssh / 'keys').symlink_to(keys)
    # A link back to the directory being walked resolves inside ~/.ssh, so it needs no mount.
    (ssh / 'loop').symlink_to(ssh)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_ssh=True))
    # A symlinked directory is mounted whole and not descended into, so a link inside it
    # gets no mount of its own.
    assert f'{keys}:{keys}:ro' in argv
    assert not any(str(nested) in arg for arg in argv)
    assert not any('loop' in arg for arg in argv)
    assert argv.count(f'{ssh}:{ssh}:ro') == 1


def test_build_run_argv_ssh_symlinks_share_target(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'SSH_AUTH_SOCK': ''})
    ssh = tmp_path / '.ssh'
    (ssh / 'nested').mkdir(parents=True)
    (dotfiles := tmp_path / 'dotfiles').mkdir()
    (config := dotfiles / 'config').write_text('Host x\n')
    (ssh / 'config').symlink_to(config)
    (ssh / 'nested' / 'config').symlink_to(config)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_ssh=True))
    # Docker rejects a repeated destination, so a shared target is mounted only once.
    assert argv.count(f'{config}:{config}:ro') == 1


def test_build_run_argv_ssh_agent(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    sock = tmp_path / 'run' / 'agent.sock'
    mocker.patch.dict(os.environ, {'SSH_AUTH_SOCK': str(sock)})
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    ssh = tmp_path / '.ssh'
    ssh.mkdir()
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_ssh=True))
    # Mounted read-write: connecting to a socket needs write permission on it.
    assert f'{sock}:{sock}' in argv
    assert f'SSH_AUTH_SOCK={sock}' in argv


def test_build_run_argv_ssh_agent_no_ssh_dir(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    sock = tmp_path / 'run' / 'agent.sock'
    mocker.patch.dict(os.environ, {'SSH_AUTH_SOCK': str(sock)})
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_ssh=True))
    assert f'SSH_AUTH_SOCK={sock}' in argv


@pytest.mark.parametrize('value', ['', 'absent'])
def test_build_run_argv_ssh_agent_unusable(mocker: MockerFixture, tmp_path: Path,
                                           value: str) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'SSH_AUTH_SOCK': str(tmp_path / value) if value else ''})
    ssh = tmp_path / '.ssh'
    ssh.mkdir()
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_ssh=True))
    assert not any('SSH_AUTH_SOCK' in arg for arg in argv)


def test_build_run_argv_gpg(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'GNUPGHOME': ''})
    gnupg = tmp_path / '.gnupg'
    gnupg.mkdir()
    sock = tmp_path / 'run' / 'S.gpg-agent'
    mocker.patch('sbclaude.container.sp.run', return_value=mocker.MagicMock(stdout=f'{sock}\n'))
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_gpg=True))
    assert f'{gnupg}:{gnupg}' in argv
    assert f'{sock}:{gnupg / "S.gpg-agent"}' in argv


def test_build_run_argv_gpg_bridges_the_runtime_socket_too(mocker: MockerFixture,
                                                           tmp_path: Path) -> None:
    # Where the box's gpg looks depends on whether /run/user/<uid> is usable there, which
    # --wayland and --ssh both arrange, so the socket has to be bridged at both paths.
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'GNUPGHOME': ''})
    (tmp_path / '.gnupg').mkdir()
    sock = tmp_path / 'run' / 'S.gpg-agent'
    mocker.patch('sbclaude.container.sp.run', return_value=mocker.MagicMock(stdout=f'{sock}\n'))
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_gpg=True))
    # The directory, not the socket file, so an agent restarted on the host stays reachable.
    assert f'{sock.parent}:/run/user/{os.getuid()}/gnupg' in argv


def test_build_run_argv_gpg_nonstandard_socket_name(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'GNUPGHOME': ''})
    (tmp_path / '.gnupg').mkdir()
    sock = tmp_path / 'run' / 'agent.sock'
    mocker.patch('sbclaude.container.sp.run', return_value=mocker.MagicMock(stdout=f'{sock}\n'))
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_gpg=True))
    # gpg in the box looks only for S.gpg-agent, so a socket of another name is mounted as that.
    assert f'{sock}:/run/user/{os.getuid()}/gnupg/S.gpg-agent' in argv


def test_build_run_argv_gpg_socket_already_at_the_runtime_path(mocker: MockerFixture,
                                                               tmp_path: Path) -> None:
    # The usual host layout: the socket already sits where the box will look. That still has
    # to be mounted, because the matching paths name different files -- /run/user/<uid> in the
    # box is its own tmpfs -- and leaving it out is what makes the box start its own agent.
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'GNUPGHOME': ''})
    gnupg = tmp_path / '.gnupg'
    gnupg.mkdir()
    sock = Path(f'/run/user/{os.getuid()}/gnupg/S.gpg-agent')
    mocker.patch('sbclaude.container.sp.run', return_value=mocker.MagicMock(stdout=f'{sock}\n'))
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_gpg=True))
    assert f'{sock}:{gnupg / "S.gpg-agent"}' in argv
    assert f'{sock.parent}:{sock.parent}' in argv


def test_build_run_argv_gpg_socket_in_home(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'GNUPGHOME': ''})
    gnupg = tmp_path / '.gnupg'
    gnupg.mkdir()
    sock = gnupg / 'S.gpg-agent'
    mocker.patch('sbclaude.container.sp.run', return_value=mocker.MagicMock(stdout=f'{sock}\n'))
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_gpg=True))
    # The socket already lives in the mounted home, so no separate overlay is added.
    assert argv.count(f'{sock}:{sock}') == 0


def test_build_run_argv_gpg_custom_home(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    custom = tmp_path / 'gnupg-home'
    custom.mkdir()
    mocker.patch.dict(os.environ, {'GNUPGHOME': str(custom)})
    mocker.patch('sbclaude.container.sp.run', side_effect=FileNotFoundError)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_gpg=True))
    assert f'{custom}:{custom}' in argv
    assert f'GNUPGHOME={custom}' in argv
    # gpgconf is absent, so no agent socket overlay is mounted.
    assert not any('S.gpg-agent' in arg for arg in argv)


def test_build_run_argv_gpg_no_home(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'GNUPGHOME': ''})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_gpg=True))
    assert not any('.gnupg' in arg or 'S.gpg-agent' in arg for arg in argv)


def test_build_run_argv_x11_with_cookie(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    cookie = tmp_path / 'xauth'
    cookie.write_text('x')
    mocker.patch.dict(os.environ, {'XAUTHORITY': str(cookie), 'DISPLAY': ':9'})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_x11=True))
    assert 'DISPLAY=:9' in argv
    assert f'XAUTHORITY={cookie}' in argv


def test_build_run_argv_x11_without_cookie(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    # A uid whose /run/user dir has no cookie forces the warning branch.
    mocker.patch('sbclaude.container.os.getuid', return_value=4242424)
    mocker.patch.dict(os.environ, {'XAUTHORITY': '', 'DISPLAY': ':0'})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_x11=True))
    assert 'DISPLAY=:0' in argv
    assert not any(a.startswith('XAUTHORITY=') for a in argv)


def test_build_run_argv_wayland(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    runtime = tmp_path / 'run'
    runtime.mkdir()
    (runtime / 'wayland-1').write_text('')
    mocker.patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(runtime), 'WAYLAND_DISPLAY': 'wayland-1'})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_wayland=True))
    assert 'WAYLAND_DISPLAY=wayland-1' in argv
    assert 'XDG_RUNTIME_DIR=/run/user/1234' in argv
    # Read-write: a Wayland client must be able to write to the socket.
    assert f'{runtime / "wayland-1"}:/run/user/1234/wayland-1' in argv


def test_build_run_argv_keyring(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    runtime = tmp_path / 'run'
    runtime.mkdir()
    # Empty rather than absent, so the runtime directory is used whatever the host exports.
    mocker.patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(runtime), 'DBUS_SESSION_BUS_ADDRESS': ''})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_keyring=True))
    assert 'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1234/bus' in argv
    assert 'XDG_RUNTIME_DIR=/run/user/1234' in argv
    # Read-write: a bus client writes to the socket.
    assert f'{runtime / "bus"}:/run/user/1234/bus' in argv


def _secret_tool_calls(run: MagicMock) -> list[tuple[str, ...]]:
    # sp.run serves several things in build_run_argv, so the lookups are picked out by their verb.
    # The executable is the path which() resolved rather than the bare name.
    return [call[0][0] for call in run.call_args_list if call[0] and 'lookup' in call[0][0]]


def test_build_run_argv_keyring_keys(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/x')
    run = mocker.patch('sbclaude.container.sp.run')
    run.return_value.returncode = 0
    run.return_value.stdout = 'tok'
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', keyring_keys=['GH_TOKEN=gh:github.com']))
    assert _secret_tool_calls(run) == [('/usr/bin/x', 'lookup', 'service', 'gh:github.com')]
    # The name alone: a value here would put the secret in an argv any user can list.
    assert 'GH_TOKEN' in argv
    assert not any('GH_TOKEN=' in arg for arg in argv)
    assert os.environ['GH_TOKEN'] == 'tok'


def test_build_run_argv_keyring_keys_no_secret_tool(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    # which also locates claude, so only secret-tool is made absent.
    mocker.patch('sbclaude.container.which',
                 side_effect=lambda name: None if name == 'secret-tool' else '/usr/bin/x')
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', keyring_keys=['GH_TOKEN=gh:github.com']))
    assert 'GH_TOKEN' not in argv


def test_build_run_argv_keyring_keys_malformed(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/x')
    run = mocker.patch('sbclaude.container.sp.run')
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', keyring_keys=['no-equals-sign']))
    assert 'no-equals-sign' not in argv
    assert not _secret_tool_calls(run)


def test_build_run_argv_keyring_keys_lookup_fails(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/x')
    run = mocker.patch('sbclaude.container.sp.run')
    run.return_value.returncode = 1
    run.return_value.stdout = ''
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', keyring_keys=['ABSENT=nothing:here']))
    assert 'ABSENT' not in argv


def test_build_run_argv_keyring_address_path(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    sock = tmp_path / 'elsewhere' / 'session-bus'
    sock.parent.mkdir()
    mocker.patch.dict(os.environ, {'DBUS_SESSION_BUS_ADDRESS': f'unix:path={sock},guid=abc'})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_keyring=True))
    # The address wins over the runtime directory, and the guid after the comma is not part of it.
    assert f'{sock}:/run/user/1234/bus' in argv


def test_build_run_argv_keyring_no_socket(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch.dict(os.environ, {
        'XDG_RUNTIME_DIR': str(tmp_path / 'absent'),
        'DBUS_SESSION_BUS_ADDRESS': ''
    })
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_keyring=True))
    assert not any('DBUS_SESSION_BUS_ADDRESS' in arg for arg in argv)


def test_build_run_argv_wayland_absolute_display(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    sock = tmp_path / 'elsewhere' / 'wayland-9'
    sock.parent.mkdir()
    sock.write_text('')
    mocker.patch.dict(os.environ, {'WAYLAND_DISPLAY': str(sock)})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_wayland=True))
    assert 'WAYLAND_DISPLAY=wayland-9' in argv
    assert f'{sock}:/run/user/1234/wayland-9' in argv


def test_build_run_argv_wayland_missing_socket(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(tmp_path), 'WAYLAND_DISPLAY': 'absent-0'})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_wayland=True))
    assert not any(a.startswith('WAYLAND_DISPLAY=') for a in argv)


def test_build_run_argv_desktop(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    runtime = tmp_path / 'run'
    runtime.mkdir()
    (runtime / 'wayland-1').write_text('')
    (runtime / 'pipewire-0').write_text('')
    (runtime / 'pipewire-0-manager').write_text('')
    mocker.patch.dict(os.environ, {
        'XDG_RUNTIME_DIR': str(runtime),
        'WAYLAND_DISPLAY': 'wayland-1',
        'DBUS_SESSION_BUS_ADDRESS': ''
    })
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_desktop=True))
    assert 'WAYLAND_DISPLAY=wayland-1' in argv
    assert 'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1234/bus' in argv
    assert 'XDG_RUNTIME_DIR=/run/user/1234' in argv
    assert f'{runtime / "pipewire-0"}:/run/user/1234/pipewire-0' in argv
    assert f'{runtime / "pipewire-0-manager"}:/run/user/1234/pipewire-0-manager' in argv


def test_build_run_argv_desktop_pipewire_missing(mocker: MockerFixture, tmp_path: Path,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    runtime = tmp_path / 'run'
    runtime.mkdir()
    (runtime / 'wayland-1').write_text('')
    mocker.patch.dict(os.environ, {
        'XDG_RUNTIME_DIR': str(runtime),
        'WAYLAND_DISPLAY': 'wayland-1',
        'DBUS_SESSION_BUS_ADDRESS': ''
    })
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_desktop=True))
    assert 'WAYLAND_DISPLAY=wayland-1' in argv
    assert 'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1234/bus' in argv
    assert not any('pipewire-0' in arg for arg in argv)
    assert 'no PipeWire socket' in capsys.readouterr().err


def test_build_run_argv_desktop_covers_wayland(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    runtime = tmp_path / 'run'
    runtime.mkdir()
    (runtime / 'wayland-1').write_text('')
    (runtime / 'pipewire-0').write_text('')
    mocker.patch.dict(os.environ, {
        'XDG_RUNTIME_DIR': str(runtime),
        'WAYLAND_DISPLAY': 'wayland-1',
        'DBUS_SESSION_BUS_ADDRESS': ''
    })
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_desktop=True, use_wayland=True))
    # One mount plus one WAYLAND_DISPLAY variable: --desktop covers --wayland on its own.
    assert sum('wayland-1' in arg for arg in argv) == 2


def test_build_run_argv_desktop_warns_of_host_control(mocker: MockerFixture, tmp_path: Path,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    runtime = tmp_path / 'run'
    runtime.mkdir()
    (runtime / 'wayland-1').write_text('')
    (runtime / 'pipewire-0').write_text('')
    mocker.patch.dict(os.environ, {
        'XDG_RUNTIME_DIR': str(runtime),
        'WAYLAND_DISPLAY': 'wayland-1',
        'DBUS_SESSION_BUS_ADDRESS': ''
    })
    project = tmp_path / 'p'
    project.mkdir()
    container.build_run_argv(container.RunSpec(project=project, name='n', use_desktop=True))
    assert 'portal approval' in capsys.readouterr().err


def test_build_run_argv_desktop_without_session_bus(mocker: MockerFixture, tmp_path: Path,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch('sbclaude.container.Path.is_socket', return_value=False)
    runtime = tmp_path / 'run'
    runtime.mkdir()
    (runtime / 'wayland-1').write_text('')
    (runtime / 'pipewire-0').write_text('')
    mocker.patch.dict(os.environ, {
        'XDG_RUNTIME_DIR': str(runtime),
        'WAYLAND_DISPLAY': 'wayland-1',
        'DBUS_SESSION_BUS_ADDRESS': ''
    })
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_desktop=True))
    assert 'WAYLAND_DISPLAY=wayland-1' in argv
    assert f'{runtime / "pipewire-0"}:/run/user/1234/pipewire-0' in argv
    assert not any('DBUS_SESSION_BUS_ADDRESS' in arg for arg in argv)
    assert '--desktop: no session bus socket' in capsys.readouterr().err


def test_build_run_argv_desktop_without_wayland(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    runtime = tmp_path / 'run'
    runtime.mkdir()
    (runtime / 'pipewire-0').write_text('')
    mocker.patch.dict(os.environ, {
        'XDG_RUNTIME_DIR': str(runtime),
        'WAYLAND_DISPLAY': 'absent-0',
        'DBUS_SESSION_BUS_ADDRESS': ''
    })
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_desktop=True))
    assert not any(a.startswith('WAYLAND_DISPLAY=') for a in argv)
    assert 'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1234/bus' in argv
    assert f'{runtime / "pipewire-0"}:/run/user/1234/pipewire-0' in argv


def test_build_run_argv_desktop_pipewire_main_only(mocker: MockerFixture, tmp_path: Path,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=1234)
    mocker.patch('sbclaude.container.Path.is_socket', return_value=True)
    runtime = tmp_path / 'run'
    runtime.mkdir()
    (runtime / 'wayland-1').write_text('')
    (runtime / 'pipewire-0').write_text('')
    mocker.patch.dict(os.environ, {
        'XDG_RUNTIME_DIR': str(runtime),
        'WAYLAND_DISPLAY': 'wayland-1',
        'DBUS_SESSION_BUS_ADDRESS': ''
    })
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', use_desktop=True))
    assert f'{runtime / "pipewire-0"}:/run/user/1234/pipewire-0' in argv
    assert not any('pipewire-0-manager' in arg for arg in argv)
    assert 'no PipeWire socket' not in capsys.readouterr().err


def test_run_cleans_up_patched_settings(docker_run: Callable[..., MagicMock], mocker: MockerFixture,
                                        tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    claude_dir = tmp_path / '.claude'
    claude_dir.mkdir()
    (claude_dir / 'settings.json').write_text('{"sandbox": {"enabled": true}}')
    project = tmp_path / 'p'
    project.mkdir()
    docker_run()
    tmpdir = Path(tempfile.gettempdir())
    before = set(tmpdir.glob('sbclaude-settings.*'))
    assert container.run(container.RunSpec(project=project, name='n')) == 0
    assert set(tmpdir.glob('sbclaude-settings.*')) == before


def test_ensure_image_builds_when_missing(mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.image_up_to_date', return_value=False)
    mocker.patch('sbclaude.container.image_exists', return_value=False)
    build = mocker.patch('sbclaude.container.build_images', return_value=iter(['built']))
    logged: list[str] = []
    container.ensure_image(container.IMAGE_BASE, log=logged.append)
    build.assert_called_once_with(debian_mirror=None, distro='debian')
    assert 'built' in logged


def test_ensure_image_rebuilds_when_stale(mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.image_up_to_date', return_value=False)
    mocker.patch('sbclaude.container.image_exists', return_value=True)
    build = mocker.patch('sbclaude.container.build_images', return_value=iter(['built']))
    logged: list[str] = []
    container.ensure_image(container.IMAGE_BASE, log=logged.append)
    build.assert_called_once_with(debian_mirror=None, distro='debian')
    assert any('rebuilding' in line for line in logged)


def test_ensure_image_failed_first_build_is_fatal(mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.image_up_to_date', return_value=False)
    mocker.patch('sbclaude.container.image_exists', return_value=False)
    mocker.patch('sbclaude.container.build_images',
                 side_effect=docker.errors.BuildError('step 11 failed', iter(())))
    with pytest.raises(docker.errors.BuildError):
        container.ensure_image(container.IMAGE_BASE)


def test_ensure_image_failed_rebuild_warns_and_continues(mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.image_up_to_date', return_value=False)
    mocker.patch('sbclaude.container.image_exists', return_value=True)
    mocker.patch('sbclaude.container.build_images',
                 side_effect=docker.errors.BuildError('step 11 failed', iter(())))
    logged: list[str] = []
    container.ensure_image(container.IMAGE_BASE, log=logged.append)
    assert any('FAILED' in line for line in logged)
    assert any('stale' in line for line in logged)


def test_ensure_image_skips_when_current(mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.image_up_to_date', return_value=True)
    build = mocker.patch('sbclaude.container.build_images')
    container.ensure_image(container.IMAGE_BASE)
    build.assert_not_called()


def test_image_exists(mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    assert container.image_exists('sbclaude:latest') is True
    client.images.get.side_effect = docker.errors.ImageNotFound('nope')
    assert container.image_exists('sbclaude:latest') is False


def test_image_up_to_date_missing(mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    client.images.get.side_effect = docker.errors.ImageNotFound('x')
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    assert container.image_up_to_date('sbclaude:latest') is False


def test_image_up_to_date_stale(mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    # A bogus label can never equal the real context hash, so this is stale.
    client.images.get.return_value.labels = {'sbclaude.context_hash': 'not-the-real-hash'}
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    assert container.image_up_to_date('sbclaude:latest') is False


def test_delete_images(mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    client.images.remove.return_value = None
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    assert container.delete_images() == [
        *container.IMAGE_TAGS.values(), *container.GENTOO_IMAGE_TAGS.values()
    ]


def test_delete_images_absent(mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    client.images.remove.side_effect = docker.errors.ImageNotFound('x')
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    assert container.delete_images() == []


def test_config_dir_default(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch.dict(os.environ, clear=False)
    os.environ.pop('CLAUDE_CONFIG_DIR', None)
    assert container.config_dir(tmp_path) == tmp_path / '.claude'


def test_config_dir_override(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(tmp_path / 'cfg')})
    assert container.config_dir(tmp_path) == tmp_path / 'cfg'


def test_build_run_argv_env(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', env={'CLAUDE_CODE_USE_BEDROCK': '1'}))
    idx = argv.index('CLAUDE_CODE_USE_BEDROCK=1')
    assert argv[idx - 1] == '-e'


def test_build_run_argv_config_dir_override(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    cfg = tmp_path / 'alternate'
    cfg.mkdir()
    mocker.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(cfg)})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert f'{cfg}:{cfg}' in argv
    assert f'CLAUDE_CONFIG_DIR={cfg}' in argv


def test_build_run_argv_hardened_by_default(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert 'no-new-privileges' in argv
    assert '--cap-drop' in argv
    assert 'ALL' in argv
    assert '--pids-limit' in argv
    cap_adds = {argv[i + 1] for i, arg in enumerate(argv) if arg == '--cap-add'}
    assert 'KILL' in cap_adds


def test_build_run_argv_no_harden(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', harden=False))
    assert 'no-new-privileges' not in argv
    assert '--cap-drop' not in argv


def test_build_run_argv_sudo(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_sudo=True))
    # sudo's setuid bit is inert under no_new_privs, so the two are mutually exclusive.
    assert 'no-new-privileges' not in argv
    assert 'SBCLAUDE_SUDO=1' in argv
    # The rest of the hardening stays on.
    assert '--cap-drop' in argv
    assert '--pids-limit' in argv


def test_build_run_argv_no_sudo_by_default(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert 'SBCLAUDE_SUDO=1' not in argv


def test_build_run_argv_memory_explicit(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', memory='8g'))
    assert argv[argv.index('--memory') + 1] == '8g'
    assert argv[argv.index('--memory-swap') + 1] == '8g'


def test_build_run_argv_memory_disabled(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', memory='0'))
    assert '--memory' not in argv


def test_build_run_argv_memory_auto_from_host(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    # 8 GiB host: reserve max(2 GiB, 1 GiB) = 2 GiB, so the cap is 6 GiB.
    mocker.patch('sbclaude.container.os.sysconf',
                 side_effect=lambda name: {
                     'SC_PAGE_SIZE': 4096,
                     'SC_PHYS_PAGES': 2097152
                 }[name])
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert argv[argv.index('--memory') + 1] == f'{6 * 1024**3}b'


def test_build_run_argv_cpus(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', cpus='4'))
    assert argv[argv.index('--cpus') + 1] == '4'


def test_build_run_argv_resource_limits_need_harden(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', memory='8g', cpus='4', harden=False))
    assert '--memory' not in argv
    assert '--cpus' not in argv


def test_build_run_argv_recover(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', recover=True))
    assert 'SBCLAUDE_RECOVER=1' in argv


def test_build_run_argv_no_recover_by_default(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert 'SBCLAUDE_RECOVER=1' not in argv


def test_build_run_argv_extra_args(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project,
                          name='n',
                          extra_args=['--read-only', '--shm-size', '256m']))
    idx = argv.index('--shm-size')
    assert argv[idx + 1] == '256m'
    assert '--read-only' in argv
    assert argv.index(container.IMAGE_BASE) > idx


@pytest.mark.parametrize('exc', [AttributeError(), OSError(), ValueError()])
def test_build_run_argv_memory_auto_unavailable(exc: Exception, mocker: MockerFixture,
                                                tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.sysconf', side_effect=exc)
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert '--memory' not in argv


def test_build_run_argv_memory_auto_tiny_host(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    # A 2 GiB host: the whole reserve is taken, leaving nothing to cap with.
    mocker.patch('sbclaude.container.os.sysconf',
                 side_effect=lambda name: {
                     'SC_PAGE_SIZE': 4096,
                     'SC_PHYS_PAGES': 524288
                 }[name])
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert '--memory' not in argv


def test_build_run_argv_legacy_claude_json(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    legacy = tmp_path / '.claude.json'
    legacy.write_text('{}')
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert f'{legacy}:{legacy}' in argv


def test_build_run_argv_mount_extras_skip_project(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'p'
    project.mkdir()
    rw = tmp_path / 'rw'
    rw.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project, name='n', ro=[project], rw=[rw]))
    # The project stays read-write and is not re-mounted read-only.
    assert f'{project}:{project}:ro' not in argv
    assert argv.count(f'{project}:{project}') == 1
    assert f'{rw}:{rw}' in argv


def test_build_run_argv_gitconfig_dedupes(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    gitconfig = tmp_path / '.gitconfig'
    gitconfig.write_text('[user]\n')
    absent = tmp_path / 'gone.gitconfig'
    out = (f'file:{gitconfig}\tuser.name=A\n'
           f'file:{gitconfig}\tuser.email=a@example.com\n'
           f'file:{absent}\tuser.signingkey=DEADBEEF\n')
    mocker.patch('sbclaude.container.sp.run', return_value=mocker.MagicMock(stdout=out))
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n'))
    assert argv.count(f'{gitconfig}:{gitconfig}:ro') == 1
    assert not any('gone.gitconfig' in arg for arg in argv)


def test_build_run_argv_x11_home_cookie(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.os.getuid', return_value=4242424)
    cookie = tmp_path / '.Xauthority'
    cookie.write_text('x')
    mocker.patch.dict(os.environ, {'XAUTHORITY': '', 'DISPLAY': ':0'})
    project = tmp_path / 'p'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', use_x11=True))
    assert f'XAUTHORITY={cookie}' in argv


def test_run_custom_image_skips_ensure(docker_run: Callable[..., MagicMock], mocker: MockerFixture,
                                       tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    ensure = mocker.patch('sbclaude.container.ensure_image')
    popen = docker_run()
    project = tmp_path / 'p'
    project.mkdir()
    assert container.run(container.RunSpec(project=project, name='n', image='custom:latest')) == 0
    assert not ensure.called
    assert popen.call_args[0][0][-1] == 'custom:latest'


def test_stop_all(mocker: MockerFixture) -> None:
    ctr = mocker.MagicMock()
    ctr.name = 'sbclaude-other-abc123'
    client = mocker.MagicMock()
    client.containers.list.return_value = [ctr]
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    assert list(container.stop()) == ['sbclaude-other-abc123']
    ctr.remove.assert_called_once_with(force=True)
    assert client.containers.list.call_args.kwargs['filters'] == {'label': 'sbclaude.managed=1'}


def _opencode_archive(member: str = 'opencode') -> io.BytesIO:
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode='w:gz') as tar:
        info = tarfile.TarInfo(member)
        info.size = len(b'ELF')
        tar.addfile(info, io.BytesIO(b'ELF'))
    data.seek(0)
    return data


def test_opencode_binary_prefers_path(mocker: MockerFixture, tmp_path: Path) -> None:
    binary = tmp_path / 'opencode'
    binary.write_text('')
    mocker.patch('sbclaude.container.which', return_value=str(binary))
    urlopen = mocker.patch('sbclaude.container.urllib.request.urlopen')
    assert container.opencode_binary() == binary.resolve()
    assert not urlopen.called


def test_opencode_binary_downloads_when_missing(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value=None)
    mocker.patch('sbclaude.container.user_cache_path', return_value=tmp_path)
    mocker.patch('sbclaude.container.platform.machine', return_value='aarch64')
    urlopen = mocker.patch('sbclaude.container.urllib.request.urlopen')
    urlopen.return_value.__enter__.return_value = _opencode_archive('bin/opencode')
    binary = container.opencode_binary()
    assert binary == tmp_path / 'opencode'
    assert binary.read_bytes() == b'ELF'
    assert os.access(binary, os.X_OK)
    assert urlopen.call_args[0][0].endswith('/opencode-linux-arm64.tar.gz')
    assert list(tmp_path.iterdir()) == [binary]


def test_opencode_binary_reuses_the_download(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value=None)
    mocker.patch('sbclaude.container.user_cache_path', return_value=tmp_path)
    (tmp_path / 'opencode').write_text('')
    urlopen = mocker.patch('sbclaude.container.urllib.request.urlopen')
    assert container.opencode_binary() == tmp_path / 'opencode'
    assert not urlopen.called


def test_opencode_binary_download_failure(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value=None)
    mocker.patch('sbclaude.container.user_cache_path', return_value=tmp_path)
    mocker.patch('sbclaude.container.platform.machine', return_value='x86_64')
    mocker.patch('sbclaude.container.urllib.request.urlopen', side_effect=OSError('offline'))
    with pytest.raises(FileNotFoundError, match='offline'):
        container.opencode_binary()
    assert not list(tmp_path.iterdir())


def test_opencode_binary_archive_without_binary(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value=None)
    mocker.patch('sbclaude.container.user_cache_path', return_value=tmp_path)
    mocker.patch('sbclaude.container.platform.machine', return_value='x86_64')
    urlopen = mocker.patch('sbclaude.container.urllib.request.urlopen')
    urlopen.return_value.__enter__.return_value = _opencode_archive('README.md')
    with pytest.raises(FileNotFoundError, match='has no opencode binary'):
        container.opencode_binary()
    assert not list(tmp_path.iterdir())


def test_opencode_binary_unknown_architecture(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value=None)
    mocker.patch('sbclaude.container.user_cache_path', return_value=tmp_path)
    mocker.patch('sbclaude.container.platform.machine', return_value='riscv64')
    with pytest.raises(FileNotFoundError, match='riscv64'):
        container.opencode_binary()


def test_build_run_argv_opencode(mocker: MockerFixture, tmp_path: Path,
                                 monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ('XDG_CACHE_HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME'):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path / 'data'))
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/opencode')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude' / 'settings.json').write_text('{}')
    project = tmp_path / 'proj'
    project.mkdir()
    argv, cleanup = container.build_run_argv(
        container.RunSpec(project=project, name='n', agent='opencode', recover=True))
    assert cleanup is None
    assert '/usr/bin/opencode:/usr/local/bin/opencode:ro' in argv
    assert 'SBCLAUDE_AGENT=opencode' in argv
    assert 'OPENCODE_DISABLE_AUTOUPDATE=1' in argv
    assert f'OPENCODE_PERMISSION={container.OPENCODE_PERMISSION}' in argv
    assert f'{tmp_path}/data/opencode:{tmp_path}/.local/share/opencode' in argv
    assert f'{tmp_path}/.config/opencode:{tmp_path}/.config/opencode' in argv
    assert (tmp_path / 'data' / 'opencode').is_dir()
    assert (tmp_path / '.cache' / 'opencode').is_dir()
    assert not any('/.claude' in arg or '/usr/local/bin/claude' in arg for arg in argv)
    assert 'SBCLAUDE_RECOVER=1' not in argv
    assert f'{project}:{project}' in argv


def test_codex_binary_from_path(mocker: MockerFixture, tmp_path: Path) -> None:
    binary = tmp_path / 'codex'
    binary.write_text('')
    mocker.patch('sbclaude.container.which', return_value=str(binary))
    assert container.codex_binary() == binary.resolve()


def test_codex_binary_downloads_when_missing(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value=None)
    mocker.patch('sbclaude.container.user_cache_path', return_value=tmp_path)
    mocker.patch('sbclaude.container.platform.machine', return_value='x86_64')
    urlopen = mocker.patch('sbclaude.container.urllib.request.urlopen')
    urlopen.return_value.__enter__.side_effect = [
        _opencode_archive('codex-x86_64-unknown-linux-musl'),
        _opencode_archive('codex-code-mode-host-x86_64-unknown-linux-musl')
    ]
    binary = container.codex_binary()
    assert binary == tmp_path / 'codex'
    assert binary.read_bytes() == b'ELF'
    assert (tmp_path / 'codex-code-mode-host').read_bytes() == b'ELF'
    assert [call[0][0].rsplit('/', 1)[1] for call in urlopen.call_args_list] == [
        'codex-x86_64-unknown-linux-musl.tar.gz',
        'codex-code-mode-host-x86_64-unknown-linux-musl.tar.gz'
    ]


def test_codex_binary_downloads_again_without_code_mode_host(mocker: MockerFixture,
                                                             tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value=None)
    mocker.patch('sbclaude.container.user_cache_path', return_value=tmp_path)
    mocker.patch('sbclaude.container.platform.machine', return_value='x86_64')
    (tmp_path / 'codex').write_text('old')
    urlopen = mocker.patch('sbclaude.container.urllib.request.urlopen')
    urlopen.return_value.__enter__.side_effect = [
        _opencode_archive('codex-x86_64-unknown-linux-musl'),
        _opencode_archive('codex-code-mode-host-x86_64-unknown-linux-musl')
    ]
    container.codex_binary()
    assert (tmp_path / 'codex').read_bytes() == b'ELF'
    assert (tmp_path / 'codex-code-mode-host').read_bytes() == b'ELF'


def test_codex_binary_missing_unknown_architecture(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value=None)
    mocker.patch('sbclaude.container.user_cache_path', return_value=tmp_path)
    mocker.patch('sbclaude.container.platform.machine', return_value='riscv64')
    with pytest.raises(FileNotFoundError, match=r"'codex' not found on PATH.*riscv64"):
        container.codex_binary()


@pytest.mark.parametrize(
    ('soname', 'distro', 'expected'), [(b'libssl.so.4', 'debian', 'codex'),
                                       (b'libcrypto.so.4', 'debian', 'codex'),
                                       (b'libssl.so.3', 'debian', 'host-codex'),
                                       (b'', 'debian', 'host-codex'),
                                       (b'libssl.so.4', 'gentoo', 'host-codex')])
def test_codex_binary_openssl_mismatch(soname: bytes, distro: Distro, expected: str,
                                       mocker: MockerFixture, tmp_path: Path) -> None:
    host = tmp_path / 'host-codex'
    host.write_bytes(b'\x7fELF\0' + soname + b'\0')
    mocker.patch('sbclaude.container.which', return_value=str(host))
    mocker.patch('sbclaude.container.user_cache_path', return_value=tmp_path)
    (tmp_path / 'codex').write_text('')
    (tmp_path / 'codex-code-mode-host').write_text('')
    assert container.codex_binary(distro) == tmp_path / expected


def test_build_run_argv_codex_download_mounts_downloaded_code_mode_host(
        mocker: MockerFixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    (bin_dir / 'codex').write_bytes(b'libssl.so.4')
    (bin_dir / 'codex').chmod(0o755)
    (bin_dir / 'codex-code-mode-host').touch(mode=0o755)
    monkeypatch.setenv('PATH', str(bin_dir))
    monkeypatch.delenv('CODEX_HOME', raising=False)
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.user_cache_path', return_value=tmp_path / 'cache')
    (tmp_path / 'cache').mkdir()
    (tmp_path / 'cache' / 'codex').write_text('')
    (tmp_path / 'cache' / 'codex-code-mode-host').write_text('')
    project = tmp_path / 'proj'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', agent='codex'))
    assert f'{tmp_path}/cache/codex:/usr/local/bin/codex:ro' in argv
    assert (f'{tmp_path}/cache/codex-code-mode-host:/usr/local/bin/codex-code-mode-host:ro' in argv)
    assert not any(arg.startswith(f'{bin_dir}/codex-code-mode-host') for arg in argv)


@pytest.mark.parametrize('codex_home', [None, 'elsewhere'])
def test_build_run_argv_codex(codex_home: str | None, mocker: MockerFixture, tmp_path: Path,
                              monkeypatch: pytest.MonkeyPatch) -> None:
    host_home = tmp_path / (codex_home or '.codex')
    if codex_home:
        monkeypatch.setenv('CODEX_HOME', str(host_home))
    else:
        monkeypatch.delenv('CODEX_HOME', raising=False)
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    for name in ('codex', 'codex-code-mode-host'):
        binary = tmp_path / name
        binary.touch(mode=0o755)
        (bin_dir / name).symlink_to(binary)
    monkeypatch.setenv('PATH', str(bin_dir))
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude' / 'settings.json').write_text('{}')
    project = tmp_path / 'proj'
    project.mkdir()
    argv, cleanup = container.build_run_argv(
        container.RunSpec(project=project, name='n', agent='codex'))
    assert cleanup is None
    assert f'{tmp_path}/codex:/usr/local/bin/codex:ro' in argv
    assert f'{tmp_path}/codex-code-mode-host:/usr/local/bin/codex-code-mode-host:ro' in argv
    assert 'SBCLAUDE_AGENT=codex' in argv
    assert f'{host_home}:{tmp_path}/.codex' in argv
    assert host_home.is_dir()
    assert not any('/.claude' in arg or '/usr/local/bin/claude' in arg for arg in argv)
    assert argv[argv.index('n') + 1:].count('sbclaude:codex') == 1


def test_build_run_argv_codex_without_code_mode_host(mocker: MockerFixture, tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    binary = tmp_path / 'codex'
    binary.touch(mode=0o755)
    monkeypatch.setenv('PATH', str(tmp_path))
    monkeypatch.delenv('CODEX_HOME', raising=False)
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude' / 'settings.json').write_text('{}')
    project = tmp_path / 'proj'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n', agent='codex'))
    assert f'{binary}:/usr/local/bin/codex:ro' in argv
    assert not any('codex-code-mode-host' in arg for arg in argv)


def test_muse_binary_from_path(mocker: MockerFixture, tmp_path: Path) -> None:
    binary = tmp_path / 'muse'
    binary.write_text('')
    mocker.patch('sbclaude.container.which', return_value=str(binary))
    assert container.muse_binary() == binary.resolve()


def test_muse_binary_missing(mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.which', return_value=None)
    with pytest.raises(FileNotFoundError, match="'muse' not found on PATH"):
        container.muse_binary()


def test_build_run_argv_muse(mocker: MockerFixture, tmp_path: Path,
                             monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv('XDG_CONFIG_HOME', raising=False)
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path / 'data'))
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/muse')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude' / 'settings.json').write_text('{}')
    project = tmp_path / 'proj'
    project.mkdir()
    argv, cleanup = container.build_run_argv(
        container.RunSpec(project=project, name='n', agent='muse'))
    assert cleanup is None
    assert '/usr/bin/muse:/usr/local/bin/muse:ro' in argv
    assert 'SBCLAUDE_AGENT=muse' in argv
    assert f'{tmp_path}/data/muse:{tmp_path}/.local/share/muse' in argv
    assert f'{tmp_path}/.config/muse:{tmp_path}/.config/muse' in argv
    assert f'{tmp_path}/.muse:{tmp_path}/.muse' in argv
    assert (tmp_path / 'data' / 'muse').is_dir()
    assert (tmp_path / '.muse').is_dir()
    assert not any('/.claude' in arg or '/usr/local/bin/claude' in arg for arg in argv)
    assert argv[argv.index('n') + 1:].count('sbclaude:muse') == 1


def test_build_run_argv_env_overrides_opencode_permission(mocker: MockerFixture,
                                                          tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/opencode')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'proj'
    project.mkdir()
    argv, _ = container.build_run_argv(
        container.RunSpec(project=project,
                          name='n',
                          agent='opencode',
                          env={'OPENCODE_PERMISSION': '{"bash":"ask"}'}))
    assert (argv.index('OPENCODE_PERMISSION={"bash":"ask"}')
            > argv.index(f'OPENCODE_PERMISSION={container.OPENCODE_PERMISSION}'))


def _docker_argv(mocker: MockerFixture, tmp_path: Path) -> list[str]:
    mocker.patch('sbclaude.container.claude_binary', return_value=Path('/usr/bin/claude'))
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    project = tmp_path / 'proj'
    project.mkdir()
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n',
                                                         use_docker=True))
    return argv


@pytest.mark.parametrize('via_docker_host', [True, False])
def test_build_run_argv_docker_forwards_the_socket(mocker: MockerFixture, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch,
                                                   capsys: pytest.CaptureFixture[str], *,
                                                   via_docker_host: bool) -> None:
    with tempfile.TemporaryDirectory() as directory, socket.socket(socket.AF_UNIX) as sock:
        sock_path = Path(directory) / 'd.sock'
        sock.bind(str(sock_path))
        if via_docker_host:
            monkeypatch.setenv('DOCKER_HOST', f'unix://{sock_path}')
        else:
            monkeypatch.delenv('DOCKER_HOST', raising=False)
            monkeypatch.setattr(container, 'DOCKER_SOCKET', sock_path)
        argv = _docker_argv(mocker, tmp_path)
        gid = sock_path.stat().st_gid
    assert f'{sock_path}:{sock_path}' in argv
    assert f'DOCKER_HOST=unix://{sock_path}' in argv
    assert argv[argv.index('--group-add') + 1] == str(gid)
    assert 'grants root on the host' in capsys.readouterr().err


def test_build_run_argv_docker_without_a_socket(mocker: MockerFixture, tmp_path: Path,
                                                monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv('DOCKER_HOST', raising=False)
    monkeypatch.setattr(container, 'DOCKER_SOCKET', tmp_path / 'missing.sock')
    argv = _docker_argv(mocker, tmp_path)
    assert not any('DOCKER_HOST' in arg for arg in argv)
    assert 'no Docker daemon socket' in capsys.readouterr().err


def test_build_run_argv_docker_forwards_a_remote_host(mocker: MockerFixture, tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('DOCKER_HOST', 'tcp://10.0.0.1:2376')
    argv = _docker_argv(mocker, tmp_path)
    assert 'DOCKER_HOST=tcp://10.0.0.1:2376' in argv
    assert not any('.sock' in arg for arg in argv)


def test_build_run_argv_docker_warns_about_a_root_group_socket(
        mocker: MockerFixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    sock = mocker.MagicMock(spec=Path)
    sock.is_socket.return_value = True
    sock.stat.return_value.st_gid = 0
    sock.__str__.return_value = '/var/run/docker.sock'
    monkeypatch.delenv('DOCKER_HOST', raising=False)
    monkeypatch.setattr(container, 'DOCKER_SOCKET', sock)
    argv = _docker_argv(mocker, tmp_path)
    assert argv[argv.index('--group-add') + 1] == '0'
    assert 'belongs to the root group' in capsys.readouterr().err


def test_run_does_not_blame_the_tui_for_opencode(capsys: pytest.CaptureFixture[str],
                                                 docker_run: Callable[..., MagicMock],
                                                 mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/opencode')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    mocker.patch('sbclaude.container.time', monotonic=time.monotonic)
    mocker.patch('sbclaude.container.syslog.syslog')
    docker_run(1)
    project = tmp_path / 'p'
    project.mkdir()
    container.run(container.RunSpec(project=project, name='n', agent='opencode'))
    err = capsys.readouterr().err
    assert 'exited with 1' in err
    assert '--no-fullscreen' not in err


def test_build_images_builds_every_agent_target(mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    client.api.build.side_effect = lambda **_: iter([{'stream': 'ok\n'}])
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    lines = list(container.build_images())
    built = [(call.kwargs['target'], call.kwargs['tag'])
             for call in client.api.build.call_args_list]
    assert built == list(container.IMAGE_TAGS.items())
    assert '==> Building sbclaude:opencode (Dockerfile target opencode)' in lines


def test_run_opencode_uses_its_own_image(docker_run: Callable[..., MagicMock],
                                         mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/opencode')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    ensure = mocker.patch('sbclaude.container.ensure_image')
    popen = docker_run(0)
    project = tmp_path / 'p'
    project.mkdir()
    container.run(container.RunSpec(project=project, name='n', agent='opencode'))
    assert ensure.call_args[0][0] == 'sbclaude:opencode'
    launch = next(
        call[0][0] for call in popen.call_args_list if call[0][0][:2] == ['docker', 'run'])
    assert launch[-1] == 'sbclaude:opencode'


def test_ensure_image_ignores_an_unmanaged_image(mocker: MockerFixture) -> None:
    up_to_date = mocker.patch('sbclaude.container.image_up_to_date')
    build = mocker.patch('sbclaude.container.build_images')
    container.ensure_image('custom:latest')
    up_to_date.assert_not_called()
    build.assert_not_called()


def _fake_portageq(mocker: MockerFixture, stdout: str | None) -> None:
    # Only portageq gets a reply. git and the rest see a missing executable, and build_run_argv
    # already tolerates one.
    def run(args: list[str], *_: object, **__: object) -> sp.CompletedProcess[str]:
        if args[0] == 'portageq' and stdout is not None:
            return sp.CompletedProcess(args, 0, stdout, '')
        raise FileNotFoundError(args[0])

    mocker.patch('sbclaude.container.sp.run', side_effect=run)


def _gentoo_host(mocker: MockerFixture, tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    config, repos, vdb = tmp_path / 'etc-portage', tmp_path / 'repos', tmp_path / 'vdb'
    pkgdir, distdir = tmp_path / 'binpkgs', tmp_path / 'distfiles'
    for path in (config, repos, vdb, pkgdir, distdir):
        path.mkdir()
    mocker.patch('sbclaude.container.HOST_PORTAGE_CONFIG', config)
    mocker.patch('sbclaude.container.HOST_REPOSITORIES', repos)
    mocker.patch('sbclaude.container.HOST_PACKAGE_DB', vdb)
    _fake_portageq(mocker, f'{pkgdir}\n{distdir}\n')
    project = tmp_path / 'p'
    project.mkdir()
    return config, pkgdir, distdir, project


def test_build_run_argv_gentoo_mounts_the_host_portage(mocker: MockerFixture,
                                                       tmp_path: Path) -> None:
    config, pkgdir, distdir, project = _gentoo_host(mocker, tmp_path)
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n',
                                                         distro='gentoo'))
    assert f'{config}:/run/sbclaude/host-portage:ro' in argv
    assert f'{tmp_path / "repos"}:{tmp_path / "repos"}:ro' in argv
    assert f'{pkgdir}:{pkgdir}:ro' in argv
    # Read-write. A download made in the box is retained for the host.
    assert f'{distdir}:{distdir}' in argv
    assert f'{tmp_path / "vdb"}:/run/sbclaude/host-root{tmp_path / "vdb"}:ro' in argv
    assert '/usr:/run/sbclaude/host-root/usr:ro' in argv
    entrypoint = Path(container.__file__).parent / 'docker' / 'entrypoint.sh'
    assert f'{entrypoint}:/usr/local/bin/entrypoint.sh:ro' in argv
    assert argv[argv.index('--tmpfs') + 1] == '/tmp:exec'  # ruff: ignore[hardcoded-temp-file]
    assert '/var/tmp/portage' in argv  # ruff: ignore[hardcoded-temp-file]
    assert argv[-1] == 'sbclaude-gentoo:latest'
    # Without a state key the box is as disposable as any other.
    assert '--rm' in argv


def test_build_run_argv_gentoo_skips_what_the_host_lacks(caplog: pytest.LogCaptureFixture,
                                                         mocker: MockerFixture,
                                                         tmp_path: Path) -> None:
    mocker.patch('sbclaude.container.which', return_value='/usr/bin/claude')
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    for constant in ('HOST_PORTAGE_CONFIG', 'HOST_REPOSITORIES', 'HOST_PACKAGE_DB'):
        mocker.patch(f'sbclaude.container.{constant}', tmp_path / 'absent' / constant)
    _fake_portageq(mocker, f'{tmp_path / "no-binpkgs"}\n{tmp_path / "no-distfiles"}\n')
    project = tmp_path / 'p'
    project.mkdir()
    with caplog.at_level(logging.WARNING):
        argv, _ = container.build_run_argv(
            container.RunSpec(project=project, name='n', distro='gentoo'))
    assert not any('absent' in item or 'no-binpkgs' in item or 'no-distfiles' in item
                   for item in argv)
    assert 'uses the image configuration' in caplog.text


@pytest.mark.parametrize('stdout', [None, 'only-one-line\n'])
def test_build_run_argv_gentoo_falls_back_to_the_default_portage_dirs(stdout: str | None,
                                                                      mocker: MockerFixture,
                                                                      tmp_path: Path) -> None:
    _gentoo_host(mocker, tmp_path)
    _fake_portageq(mocker, stdout)
    argv, _ = container.build_run_argv(
        container.RunSpec(project=tmp_path / 'p', name='n', distro='gentoo'))
    for default, suffix in (('/var/cache/binpkgs', ':ro'), ('/var/cache/distfiles', '')):
        assert (f'{default}:{default}{suffix}' in argv) == Path(default).is_dir()
    assert not any(str(tmp_path / 'binpkgs') in item for item in argv)


def test_build_run_argv_with_state_keeps_the_box(mocker: MockerFixture, tmp_path: Path) -> None:
    _, _, _, project = _gentoo_host(mocker, tmp_path)
    argv, _ = container.build_run_argv(container.RunSpec(project=project, name='n',
                                                         distro='gentoo'),
                                       state='claude-p-abc123')
    assert '--rm' not in argv
    assert f'{container.STATE_LABEL}=claude-p-abc123' in argv


def test_gentoo_state_key() -> None:
    key = container.gentoo_state_key(Path('/a/My Proj'), 'claude')
    assert key.startswith('claude-My-Proj-')
    assert key != container.gentoo_state_key(Path('/b/My Proj'), 'claude')
    assert container.gentoo_state_key(Path('/a/My Proj'), 'opencode').startswith('opencode-')
    assert len(container.gentoo_state_key(Path('/a') / ('x' * 300), 'claude')) <= 128


def _state_client(mocker: MockerFixture,
                  boxes: list[MagicMock] | None = None,
                  saved: MagicMock | None = None) -> MagicMock:
    client: MagicMock = mocker.MagicMock()
    client.containers.list.return_value = boxes or []
    if saved is None:
        client.images.get.side_effect = docker.errors.ImageNotFound('none')
    else:
        client.images.get.return_value = saved
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    return client


def _launch(popen: MagicMock) -> list[str]:
    return next(
        list(call[0][0]) for call in popen.call_args_list if call[0][0][:2] == ['docker', 'run'])


def _capture_env_files(popen: MagicMock) -> list[tuple[Path, bytes, int]]:
    # The file exists only while the box runs. Its path, contents, and mode are read at launch.
    seen: list[tuple[Path, bytes, int]] = []
    launch = popen.side_effect

    def read_then_launch(args: list[str], *rest: object, **kwargs: object) -> object:
        if mount := next((item for item in args if item.endswith(':/run/sbclaude/env:ro')), None):
            env_file = Path(mount.split(':')[0])
            seen.append((env_file, env_file.read_bytes(), env_file.stat().st_mode & 0o777))
        return launch(args, *rest, **kwargs)

    popen.side_effect = read_then_launch
    return seen


def test_run_gentoo_saves_the_box_and_keeps_the_environment_out_of_it(
        docker_run: Callable[..., MagicMock], mocker: MockerFixture, tmp_path: Path) -> None:
    _, _, _, project = _gentoo_host(mocker, tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    client = _state_client(mocker)
    runtime = tmp_path / 'runtime'
    runtime.mkdir()
    mocker.patch.dict(os.environ, {
        'GH_TOKEN': 'secret\nwith a newline',
        'XDG_RUNTIME_DIR': str(runtime)
    })
    popen = docker_run(0)
    seen = _capture_env_files(popen)
    spec = container.RunSpec(project=project,
                             name='n',
                             distro='gentoo',
                             env={'PLAIN': 'value'},
                             extra_args=['-e', 'GH_TOKEN', '--env=FROM_ARGS=1'],
                             claude_args=('-e', 'not-an-env-flag'))
    assert container.run(spec) == 0
    argv = _launch(popen)
    image = argv.index('sbclaude-gentoo:latest')
    # No environment arrives at docker run, where docker commit would copy it into the image. The
    # agent's arguments after the image are unchanged.
    assert '-e' not in argv[:image]
    assert '--env=FROM_ARGS=1' not in argv
    assert argv[image + 1:] == ['-e', 'not-an-env-flag']
    (env_file, contents, mode), = seen
    assert env_file.parent == runtime
    entries = contents.split(b'\0')
    assert b'PLAIN=value' in entries
    assert b'GH_TOKEN=secret\nwith a newline' in entries
    assert b'FROM_ARGS=1' in entries
    assert b'HOST_UID=' + str(os.getuid()).encode() in entries
    assert mode == 0o600
    ctr = client.containers.get.return_value
    ctr.commit.assert_called_once_with(repository=container.STATE_REPOSITORY,
                                       tag=container.gentoo_state_key(project, 'claude'),
                                       changes=['CMD []'])
    ctr.remove.assert_called_once_with(force=True, v=True)
    # The file is gone with the session.
    assert not env_file.exists()


def test_run_gentoo_removes_the_env_file_after_every_attempt(docker_run: Callable[..., MagicMock],
                                                             mocker: MockerFixture,
                                                             tmp_path: Path) -> None:
    _, _, _, project = _gentoo_host(mocker, tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    mocker.patch('sbclaude.container.time', monotonic=time.monotonic)
    mocker.patch('sbclaude.container.syslog.syslog')
    client = _state_client(mocker)
    client.containers.get.side_effect = docker.errors.NotFound('gone')
    runtime = tmp_path / 'runtime'
    runtime.mkdir()
    mocker.patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(runtime)})
    seen = _capture_env_files(docker_run(125))
    container.run(container.RunSpec(project=project, name='n', distro='gentoo'))
    assert len(seen) == 3
    assert all(env_file.parent == runtime for env_file, _, _ in seen)
    assert not any(runtime.iterdir())


def test_run_gentoo_passes_a_keyring_secret_through_the_env_file_alone(
        docker_run: Callable[..., MagicMock], mocker: MockerFixture, tmp_path: Path) -> None:
    _, pkgdir, distdir, project = _gentoo_host(mocker, tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    _state_client(mocker)
    mocker.patch.dict(os.environ, clear=False)

    def run(args: list[str], *_: object, **__: object) -> sp.CompletedProcess[str]:
        if args[0] == 'portageq':
            return sp.CompletedProcess(args, 0, f'{pkgdir}\n{distdir}\n', '')
        if list(args[1:3]) == ['lookup', 'service']:
            return sp.CompletedProcess(args, 0, 'tok', '')
        raise FileNotFoundError(args[0])

    mocker.patch('sbclaude.container.sp.run', side_effect=run)
    popen = docker_run(0)
    seen = _capture_env_files(popen)
    container.run(
        container.RunSpec(project=project,
                          name='n',
                          distro='gentoo',
                          keyring_keys=['GH_TOKEN=gh:github.com']))
    argv = _launch(popen)
    options = argv[:argv.index('sbclaude-gentoo:latest')]
    assert not any('GH_TOKEN' in item or item == 'tok' for item in options)
    assert '--env-file' not in options
    assert b'GH_TOKEN=tok' in seen[0][1].split(b'\0')


def test_run_gentoo_starts_from_the_state_it_just_rescued(docker_run: Callable[..., MagicMock],
                                                          mocker: MockerFixture,
                                                          tmp_path: Path) -> None:
    _, _, _, project = _gentoo_host(mocker, tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    leftover = mocker.MagicMock()
    leftover.status = 'exited'
    saved: MagicMock = mocker.MagicMock()
    saved.labels = {container.HASH_LABEL: _expected_hash({'Dockerfile'})}
    saved.attrs = {'RootFS': {'Layers': ['x']}}
    client = _state_client(mocker, boxes=[leftover])

    # The saved image exists only once the leftover box has been committed.
    def get(_tag: str) -> MagicMock:
        if not leftover.commit.called:
            msg = 'not yet'
            raise docker.errors.ImageNotFound(msg)
        return saved

    client.images.get.side_effect = get
    popen = docker_run(0)
    container.run(container.RunSpec(project=project, name='n', distro='gentoo'))
    key = container.gentoo_state_key(project, 'claude')
    assert f'{container.STATE_REPOSITORY}:{key}' in _launch(popen)


def test_run_gentoo_does_not_save_a_box_that_never_started(docker_run: Callable[..., MagicMock],
                                                           mocker: MockerFixture,
                                                           tmp_path: Path) -> None:
    _, _, _, project = _gentoo_host(mocker, tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    mocker.patch('sbclaude.container.time', monotonic=time.monotonic)
    mocker.patch('sbclaude.container.syslog.syslog')
    client = _state_client(mocker)
    # The first attempt created a container that died at once; the others never got that far.
    died = mocker.MagicMock()
    client.containers.get.side_effect = [
        died, docker.errors.NotFound('gone'),
        docker.errors.NotFound('gone')
    ]
    docker_run(125)
    assert container.run(container.RunSpec(project=project, name='n', distro='gentoo')) == 125
    assert not died.commit.called
    died.remove.assert_called_once_with(force=True, v=True)


def test_run_gentoo_starts_from_the_saved_state(docker_run: Callable[..., MagicMock],
                                                mocker: MockerFixture, tmp_path: Path,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    _, _, _, project = _gentoo_host(mocker, tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    saved = mocker.MagicMock()
    saved.labels = {container.HASH_LABEL: 'an-older-image'}
    saved.attrs = {'RootFS': {'Layers': ['x'] * 101}}
    _state_client(mocker, saved=saved)
    popen = docker_run(0)
    container.run(container.RunSpec(project=project, name='n', distro='gentoo'))
    key = container.gentoo_state_key(project, 'claude')
    assert f'{container.STATE_REPOSITORY}:{key}' in _launch(popen)
    err = capsys.readouterr().err
    assert 'sbclaude reset' in err
    assert 'layer limit' in err


def test_run_gentoo_starts_quietly_from_a_current_state(docker_run: Callable[..., MagicMock],
                                                        mocker: MockerFixture, tmp_path: Path,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    _, _, _, project = _gentoo_host(mocker, tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    saved = mocker.MagicMock()
    saved.labels = {container.HASH_LABEL: _expected_hash({'Dockerfile'})}
    saved.attrs = {'RootFS': {'Layers': ['x'] * 3}}
    _state_client(mocker, saved=saved)
    docker_run(0)
    container.run(container.RunSpec(project=project, name='n', distro='gentoo'))
    assert 'sbclaude reset' not in capsys.readouterr().err


def test_run_gentoo_saves_a_box_left_by_a_dead_session(docker_run: Callable[..., MagicMock],
                                                       mocker: MockerFixture,
                                                       tmp_path: Path) -> None:
    _, _, _, project = _gentoo_host(mocker, tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    leftover = mocker.MagicMock()
    leftover.status = 'exited'
    _state_client(mocker, boxes=[leftover])
    docker_run(0)
    container.run(container.RunSpec(project=project, name='n', distro='gentoo'))
    leftover.commit.assert_called_once_with(repository=container.STATE_REPOSITORY,
                                            tag=container.gentoo_state_key(project, 'claude'),
                                            changes=['CMD []'])
    leftover.remove.assert_called_once_with(force=True, v=True)


def test_run_gentoo_beside_a_running_box_is_not_saved(docker_run: Callable[..., MagicMock],
                                                      mocker: MockerFixture, tmp_path: Path,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    _, _, _, project = _gentoo_host(mocker, tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    running = mocker.MagicMock()
    running.status = 'running'
    client = _state_client(mocker, boxes=[running])
    popen = docker_run(0)
    container.run(container.RunSpec(project=project, name='n', distro='gentoo'))
    argv = _launch(popen)
    assert '--rm' in argv
    assert not running.commit.called
    assert not client.containers.get.called
    assert 'will not be saved' in capsys.readouterr().err


def test_run_gentoo_with_an_image_override_is_not_saved(docker_run: Callable[..., MagicMock],
                                                        mocker: MockerFixture,
                                                        tmp_path: Path) -> None:
    _, _, _, project = _gentoo_host(mocker, tmp_path)
    from_env = mocker.patch('sbclaude.container.docker.from_env')
    popen = docker_run(0)
    container.run(
        container.RunSpec(project=project, name='n', distro='gentoo', image='custom:latest'))
    assert '--rm' in _launch(popen)
    assert not from_env.called


def test_env_file_skips_an_unset_bare_name(docker_run: Callable[..., MagicMock],
                                           mocker: MockerFixture, tmp_path: Path) -> None:
    _, _, _, project = _gentoo_host(mocker, tmp_path)
    mocker.patch('sbclaude.container.ensure_image')
    _state_client(mocker)
    mocker.patch.dict(os.environ, clear=False)
    os.environ.pop('SBCLAUDE_TEST_UNSET', None)
    env_file = tmp_path / 'docker.env'
    env_file.write_text('# a comment\n\nFROM_FILE=1\n')
    seen = _capture_env_files(docker_run(0))
    container.run(
        container.RunSpec(project=project,
                          name='n',
                          distro='gentoo',
                          extra_args=['-eSBCLAUDE_TEST_UNSET', '--env-file',
                                      str(env_file)]))
    entries = seen[0][1].split(b'\0')
    assert b'FROM_FILE=1' in entries
    assert not any(entry.startswith(b'SBCLAUDE_TEST_UNSET') for entry in entries)


def test_stop_leaves_a_gentoo_box_to_be_saved(mocker: MockerFixture) -> None:
    ctr = mocker.MagicMock()
    ctr.name = 'n'
    ctr.labels = {container.STATE_LABEL: 'claude-p-abc123'}
    client = mocker.MagicMock()
    client.containers.list.return_value = [ctr]
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    assert list(container.stop(project=Path('/p'))) == ['n']
    ctr.stop.assert_called_once_with()
    assert not ctr.remove.called


def test_delete_state_for_a_project(mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    client.images.remove.side_effect = [
        None,
        docker.errors.ImageNotFound('x'),
        docker.errors.ImageNotFound('x'),
        docker.errors.ImageNotFound('x')
    ]
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    project = Path('/p')
    assert container.delete_state(project) == [
        f'{container.STATE_REPOSITORY}:{container.gentoo_state_key(project, "claude")}'
    ]


def test_delete_state_everywhere(mocker: MockerFixture) -> None:
    image = mocker.MagicMock()
    image.tags = [f'{container.STATE_REPOSITORY}:claude-a-1', 'unrelated:latest']
    client = mocker.MagicMock()
    client.images.list.return_value = [image]
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    assert container.delete_state() == [f'{container.STATE_REPOSITORY}:claude-a-1']
    client.images.list.assert_called_once_with(name=container.STATE_REPOSITORY)


def _expected_hash(skip: Collection[str]) -> str:
    # The expected value is the hash computed before a second Dockerfile existed, with the listed
    # files excluded.
    ctx = Path(container.__file__).parent / 'docker'
    digest = hashlib.sha256()
    for path in sorted(p for p in ctx.rglob('*') if p.is_file()):
        relative = path.relative_to(ctx)
        if relative.parts[0] in skip:
            continue
        digest.update(relative.as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


@pytest.mark.parametrize(('tag', 'skip'), [('sbclaude:latest', {'Dockerfile.gentoo', 'gentoo'}),
                                           ('sbclaude-gentoo:opencode', {'Dockerfile'})])
def test_image_up_to_date_hashes_only_its_own_dockerfile(tag: str, skip: Collection[str],
                                                         mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    client.images.get.return_value.labels = {container.HASH_LABEL: _expected_hash(skip)}
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    assert container.image_up_to_date(tag) is True


def test_build_images_gentoo(mocker: MockerFixture) -> None:
    client = mocker.MagicMock()
    client.api.build.side_effect = lambda **_: iter([{'stream': 'ok\n'}])
    mocker.patch('sbclaude.container.docker.from_env', return_value=client)
    lines = list(container.build_images(distro='gentoo', debian_mirror='http://m/debian'))
    calls = client.api.build.call_args_list
    assert [(call.kwargs['target'], call.kwargs['tag']) for call in calls] == list(
        container.GENTOO_IMAGE_TAGS.items())
    assert {call.kwargs['dockerfile'] for call in calls} == {'Dockerfile.gentoo'}
    # The mirror is a Debian archive; the Gentoo build has no use for it.
    assert {call.kwargs['buildargs'] for call in calls} == {None}
    assert '==> Building sbclaude-gentoo:latest (Dockerfile.gentoo target claude)' in lines


def test_ensure_image_builds_the_gentoo_images(mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.container.image_up_to_date', return_value=False)
    mocker.patch('sbclaude.container.image_exists', return_value=False)
    build = mocker.patch('sbclaude.container.build_images', return_value=iter([]))
    container.ensure_image('sbclaude-gentoo:latest')
    build.assert_called_once_with(debian_mirror=None, distro='gentoo')
