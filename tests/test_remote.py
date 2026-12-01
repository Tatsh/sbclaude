"""Tests for remote Codex sessions and explicit service setup."""

from __future__ import annotations

from pathlib import Path
from queue import Queue
from typing import TYPE_CHECKING
import hashlib
import json
import subprocess as sp
import tempfile

from websockets.sync.client import unix_connect
import pytest

from sbclaude import container, remote
from sbclaude.config import Config
from sbclaude.main import main

if TYPE_CHECKING:
    from unittest.mock import MagicMock

    from click.testing import CliRunner
    from pytest_mock import MockerFixture


def _reply(result: object) -> str:
    return json.dumps({'id': 1, 'result': result})


def _error(message: str) -> str:
    return json.dumps({'id': 1, 'error': {'message': message}})


@pytest.mark.parametrize(
    'args', [['-m'], ['--remote'], ['--remote', 'run'], ['run', '-m'], ['run', '--remote']])
def test_remote_launch_shortcuts(args: list[str], runner: CliRunner, mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.main.load_config', return_value=Config(modify=False))
    run = mocker.patch('sbclaude.container.run', return_value=0)
    assert runner.invoke(main, args).exit_code == 0
    assert run.call_args.args[0].remote


def test_remote_implies_codex_and_preserves_read_only_mount(runner: CliRunner,
                                                            mocker: MockerFixture,
                                                            tmp_path: Path) -> None:
    mocker.patch('sbclaude.main.load_config', return_value=Config(modify=False))
    run = mocker.patch('sbclaude.container.run', return_value=0)
    install = mocker.patch('sbclaude.remote.install_service')
    result = runner.invoke(main, ['run', '-m', '-r', str(tmp_path), '--', 'first message'])
    assert result.exit_code == 0
    spec = run.call_args.args[0]
    assert spec.remote
    assert spec.agent == 'codex'
    assert spec.ro == [tmp_path]
    assert spec.claude_args == ('first message',)
    install.assert_not_called()


def test_missing_service_reports_setup_without_launching(runner: CliRunner, mocker: MockerFixture,
                                                         monkeypatch: pytest.MonkeyPatch,
                                                         tmp_path: Path) -> None:
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    mocker.patch('sbclaude.main.load_config', return_value=Config(modify=False))
    install = mocker.patch('sbclaude.remote.install_service')
    build = mocker.patch('sbclaude.container.ensure_image')
    result = runner.invoke(main, ['run', '--remote'])
    assert result.exit_code == 1
    assert 'sbclaude remote-service' in result.output
    install.assert_not_called()
    build.assert_not_called()


def test_remote_executor_omits_host_credentials(mocker: MockerFixture, tmp_path: Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / 'project'
    project.mkdir()
    credentials = tmp_path / 'paired'
    monkeypatch.setenv('CODEX_HOME', str(credentials))
    mocker.patch('sbclaude.container.Path.home', return_value=tmp_path)
    mocker.patch('sbclaude.container.which', side_effect={'codex': '/usr/bin/codex'}.get)
    socket = tmp_path / 'socket'
    mocker.patch('sbclaude.remote.control_socket', return_value=socket)
    launch = mocker.patch('sbclaude.remote.launch', return_value=17)
    spec = container.RunSpec(project=project,
                             name='box',
                             agent='codex',
                             image='custom',
                             remote=True,
                             claude_args=('private prompt',))
    assert container.run(spec) == 17
    argv = launch.call_args.args[1]
    launch.assert_called_once_with(socket, argv, project, 'box', spec.network, spec.claude_args)
    assert '--detach' in argv
    assert '-t' not in argv
    assert 'private prompt' not in argv
    sources = [Path(argv[i + 1].split(':', 1)[0]) for i, arg in enumerate(argv) if arg == '-v']
    assert project in sources
    assert not any(credentials.is_relative_to(source) for source in sources)


def test_explicit_service_setup_is_repeatable(runner: CliRunner, mocker: MockerFixture,
                                              monkeypatch: pytest.MonkeyPatch,
                                              tmp_path: Path) -> None:
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'codex state'))
    mocker.patch('sbclaude.remote.which', side_effect=lambda name: f'/opt/bin/{name}')
    systemctl = mocker.patch('sbclaude.remote.sp.run')
    for _ in range(2):
        assert runner.invoke(main, ['remote-service']).exit_code == 0
    unit = tmp_path / 'systemd/user/sbclaude-codex-remote.service'
    content = unit.read_text(encoding='utf-8')
    assert 'Type=oneshot' in content
    assert 'remote-control start' in content
    assert 'remote-control stop' in content
    assert 'enable' in systemctl.call_args.args[0]
    assert '--now' in systemctl.call_args.args[0]
    unit.write_text('# Custom unit.\n', encoding='utf-8')
    with pytest.raises(remote.RemoteError, match='differs'):
        remote.install_service()
    assert unit.read_text(encoding='utf-8') == '# Custom unit.\n'


@pytest.mark.parametrize('selected', [False, True])
def test_executor_registration_and_rollback(mocker: MockerFixture, tmp_path: Path, *,
                                            selected: bool) -> None:
    cid = 'ab' * 32
    docker = '/usr/bin/docker'
    mocker.patch('sbclaude.remote.which', return_value=docker)
    mocker.patch('sbclaude.remote.sys.stdin.isatty', return_value=False)
    launch = mocker.patch('sbclaude.remote.sp.check_output', side_effect=[cid, '127.0.0.1:54321'])
    logs = mocker.patch('sbclaude.remote.sp.Popen').return_value.__enter__.return_value
    logs.stdout = ['ws://0.0.0.0:8765\n']
    cleanup = mocker.patch('sbclaude.remote.sp.run')
    client = mocker.patch('sbclaude.remote.unix_connect').return_value.__enter__.return_value
    thread = {
        'id': 'thread-id',
        'environments': [{
            'environmentId': cid[:32] if selected else 'local'
        }]
    }
    client.recv.side_effect = [_reply(data) for data in ({}, {}, {}, {'thread': thread}, {})]
    args = [docker, 'run', '--detach', 'image']
    if selected:
        assert remote.launch(tmp_path / 'socket', args, tmp_path, 'box', 'bridge', ('hello',)) == 0
        cleanup.assert_not_called()
    else:
        with pytest.raises(remote.RemoteError, match='did not select'):
            remote.launch(tmp_path / 'socket', args, tmp_path, 'box', 'bridge', ('hello',))
        cleanup.assert_called_once_with([docker, 'rm', '--force', cid], check=False)
    requests = {
        request['method']: request.get('params')
        for request in (json.loads(call.args[0]) for call in client.send.call_args_list)
    }
    registration = requests['environment/add']
    assert registration['environmentId'] == cid[:32]
    assert registration['execServerUrl'] == 'ws://127.0.0.1:54321'
    assert requests['thread/start'] == {
        'cwd': str(tmp_path),
        'environments': [{
            'environmentId': cid[:32],
            'cwd': str(tmp_path)
        }]
    }
    token = registration['authBearerToken']
    command = launch.call_args_list[0].args[0]
    assert command[-1] == hashlib.sha256(token.encode()).hexdigest()
    assert token not in command
    assert '127.0.0.1::8765' in command
    assert ('turn/start' in requests) == selected
    if selected:
        assert requests['turn/start'] == {
            'threadId': thread['id'],
            'input': [{
                'type': 'text',
                'text': 'hello'
            }]
        }


@pytest.mark.parametrize(('args', 'message'), [
    (['-r'], "No such option '-r'"),
    (['-m', 'remote-service'], '--remote applies only to run'),
    (['run', '--remote', '--agent', 'claude'], '--remote requires Codex'),
    (['run', '--remote', '--', 'one', 'two'], 'one quoted argument'),
])
def test_invalid_remote_options(args: list[str], message: str, runner: CliRunner,
                                mocker: MockerFixture) -> None:
    mocker.patch('sbclaude.main.load_config', return_value=Config(modify=False))
    result = runner.invoke(main, args)
    assert result.exit_code == 2
    assert message in result.output


@pytest.mark.parametrize(('codex', 'message'), [(None, "'codex' not found on PATH"),
                                                ('/bin/codex', 'daemon-reload')])
def test_service_setup_reports_failure(codex: str | None, message: str, runner: CliRunner,
                                       mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch,
                                       tmp_path: Path) -> None:
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    mocker.patch('sbclaude.remote.which',
                 side_effect={
                     'codex': codex,
                     'systemctl': 'systemctl'
                 }.get)
    systemctl = mocker.patch('sbclaude.remote.sp.run',
                             side_effect=sp.CalledProcessError(1, ['systemctl', 'daemon-reload']))
    result = runner.invoke(main, ['remote-service'])
    assert result.exit_code == 1
    assert message in result.output
    assert systemctl.call_count == int(codex is not None)


def test_managed_socket_accepts_connecting_service(mocker: MockerFixture, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    mocker.patch('sbclaude.remote.Path.is_socket', return_value=True)
    connect = mocker.patch('sbclaude.remote.unix_connect')
    client = connect.return_value.__enter__.return_value
    client.recv.side_effect = [
        _reply({}), '{"method":"status/changed"}',
        _reply({'status': 'connecting'})
    ]
    socket = tmp_path / 'app-server-control/app-server-control.sock'
    assert remote.control_socket() == socket
    connect.assert_called_once_with(str(socket), open_timeout=3)


def test_foreground_socket_requires_private_directory_and_paired_identity(
        mocker: MockerFixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    (tmp_path / 'installation_id').write_text('paired\n')
    vanished, public, other, paired = (tmp_path / name
                                       for name in ('gone', 'public', 'other', 'paired'))
    for private in (other, paired):
        private.mkdir(mode=0o700)
    public.mkdir()
    public.chmod(0o755)
    mocker.patch('sbclaude.remote.gettempdir', return_value=str(tmp_path))
    mocker.patch('sbclaude.remote.Path.glob', side_effect=[[], [vanished, public, other, paired]])
    mocker.patch('sbclaude.remote.Path.is_socket', return_value=True)
    connect = mocker.patch('sbclaude.remote.unix_connect')
    client = connect.return_value.__enter__.return_value
    client.recv.side_effect = [
        _reply({}),
        _error('service offline'),
        _reply({}),
        _reply({
            'status': 'connected',
            'installationId': 'other'
        }),
        _reply({}),
        _reply({
            'status': 'connected',
            'installationId': 'paired'
        })
    ]
    assert remote.control_socket() == paired / 'rc.sock'
    assert [call.args[0] for call in connect.call_args_list] == [
        str(tmp_path / 'app-server-control/app-server-control.sock'),
        str(other / 'rc.sock'),
        str(paired / 'rc.sock')
    ]


@pytest.mark.parametrize(('network', 'prompt', 'message'), [
    ('none', ('hello',), 'network'),
    ('container:other', ('hello',), 'network'),
    ('host', (), 'without a terminal'),
    ('host', ('  ',), 'must include text'),
])
def test_invalid_launch_stops_before_connecting(network: str, prompt: tuple[str, ...], message: str,
                                                mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.remote.sys.stdin.isatty', return_value=False)
    connect = mocker.patch('sbclaude.remote.unix_connect')
    with pytest.raises(remote.RemoteError, match=message):
        remote.launch(tmp_path / 'socket', ['docker', 'run'], tmp_path, 'box', network, prompt)
    connect.assert_not_called()


def test_socket_connection_error(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('sbclaude.remote.unix_connect', side_effect=ConnectionRefusedError('refused'))
    with pytest.raises(remote.RemoteError, match='refused') as exc:
        remote.launch(tmp_path / 'socket', ['docker', 'run'], tmp_path, 'box', 'host', ('hello',))
    assert isinstance(exc.value.__cause__, ConnectionRefusedError)


@pytest.mark.parametrize('output', [None, ['executor startup failed\n']])
def test_missing_executor_port_removes_box(output: list[str] | None, mocker: MockerFixture,
                                           tmp_path: Path) -> None:
    mocker.patch('sbclaude.remote.which', return_value='docker')
    mocker.patch('sbclaude.remote.sp.check_output', return_value='container-id\n')
    logs = mocker.patch('sbclaude.remote.sp.Popen').return_value.__enter__.return_value
    logs.stdout = output
    cleanup = mocker.patch('sbclaude.remote.sp.run')
    client = mocker.patch('sbclaude.remote.unix_connect').return_value.__enter__.return_value
    client.recv.return_value = _reply({})
    with pytest.raises(remote.RemoteError, match='container-id did not report its listening port'):
        remote.launch(tmp_path / 'socket', ['docker', 'run'], tmp_path, 'box', 'host', ('hello',))
    logs.terminate.assert_called_once_with()
    cleanup.assert_called_once_with(['docker', 'rm', '--force', 'container-id'], check=False)


def _use_terminal(args: list[str], host: MagicMock, project: Path) -> sp.CompletedProcess[str]:
    assert args[:2] == ['codex', '--remote']
    assert args[3:] == ['resume', 'chat']
    address = Path(args[2].removeprefix('unix://'))
    assert address.parent.stat().st_mode & 0o077 == 0
    replies: Queue[str | None] = Queue()
    host.__iter__.side_effect = lambda: iter(replies.get, None)
    host.send.side_effect = replies.put
    host.close.side_effect = lambda: replies.put(None)
    with unix_connect(str(address)) as terminal:
        for method, chat in [('turn/start', 'chat'), ('thread/settings/update', 'chat'),
                             ('turn/start', 'other'), ('thread/read', 'chat')]:
            request = {'method': method, 'params': {'threadId': chat, 'cwd': str(project)}}
            terminal.send(json.dumps(request))
            observed = json.loads(terminal.recv(timeout=5))
            if chat == 'chat' and method != 'thread/read':
                assert observed['params'].pop('environments') == [{
                    'environmentId': 'abc',
                    'cwd': str(project)
                }]
            assert observed == request
    return sp.CompletedProcess(args, 7)


@pytest.mark.parametrize(('history_error', 'elapsed', 'resumes'), [
    ('no rollout found', 1, True),
    ('rollout is empty', 10, False),
    ('permission denied', 1, False),
])
def test_terminal_waits_for_thread_history(history_error: str, elapsed: int, mocker: MockerFixture,
                                           tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *,
                                           resumes: bool) -> None:
    mocker.patch('sbclaude.remote.sys.stdin.isatty', return_value=True)
    mocker.patch('sbclaude.remote.sys.stdout.isatty', return_value=True)
    clock = mocker.patch('sbclaude.remote.time')
    clock.monotonic.side_effect = [0, elapsed]
    clock.time.return_value = 100
    mocker.patch('sbclaude.remote.which', side_effect={'docker': 'docker', 'codex': 'codex'}.get)
    docker = mocker.patch('sbclaude.remote.sp.check_output', return_value='abc\n')
    logs = mocker.patch('sbclaude.remote.sp.Popen').return_value.__enter__.return_value
    logs.stdout = ['starting\n', 'ws://127.0.0.1:4567\n']
    terminal = mocker.patch('sbclaude.remote.sp.run')
    socket = tmp_path / 'app-server-control/app-server-control.sock'
    long_tmp = tmp_path / ('x' * 108)
    long_tmp.mkdir()
    monkeypatch.setattr(tempfile, 'tempdir', str(long_tmp))
    client = mocker.patch('sbclaude.remote.unix_connect').return_value.__enter__.return_value
    thread = {'id': 'chat', 'environments': [{'environmentId': 'abc'}]}
    client.recv.side_effect = [
        _reply({}),
        _reply({}),
        _reply({}),
        _reply({'thread': thread}),
        _reply({}),
        _error(history_error),
        _reply({'thread': thread})
    ]
    args = ['docker', 'run', '--detach', 'image']
    if resumes:
        terminal.side_effect = lambda args, **_: _use_terminal(args, client, tmp_path)
        assert remote.launch(socket, args, tmp_path, 'box', 'host', ()) == 7
        terminal.assert_called_once()
        clock.sleep.assert_called_once_with(0.1)
    else:
        with pytest.raises(remote.RemoteError, match=history_error):
            remote.launch(socket, args, tmp_path, 'box', 'host', ())
        terminal.assert_not_called()
        clock.sleep.assert_not_called()
    assert docker.call_count == 1
    requests = [json.loads(call.args[0]) for call in client.send.call_args_list]
    registration = next(req['params'] for req in requests if req['method'] == 'environment/add')
    assert registration['execServerUrl'] == 'ws://127.0.0.1:4567'
    naming = next(req['params'] for req in requests if req['method'] == 'thread/name/set')
    assert naming == {'threadId': 'chat', 'name': 'box'}
    methods = [req['method'] for req in requests]
    assert 'turn/start' not in methods[:methods.index('thread/resume')]


def test_terminal_bind_error_reports_running_box(mocker: MockerFixture, tmp_path: Path,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    mocker.patch('sbclaude.remote.sys.stdin.isatty', return_value=True)
    mocker.patch('sbclaude.remote.sys.stdout.isatty', return_value=True)
    mocker.patch('sbclaude.remote.which', return_value='docker')
    mocker.patch('sbclaude.remote.sp.check_output', return_value='abc\n')
    logs = mocker.patch('sbclaude.remote.sp.Popen').return_value.__enter__.return_value
    logs.stdout = ['ws://127.0.0.1:4567\n']
    client = mocker.patch('sbclaude.remote.unix_connect').return_value.__enter__.return_value
    thread = {'id': 'chat', 'environments': [{'environmentId': 'abc'}]}
    client.recv.side_effect = [
        _reply({}),
        _reply({}),
        _reply({}),
        _reply({'thread': thread}),
        _reply({}),
        _reply({'thread': thread})
    ]
    mocker.patch('sbclaude.remote.unix_serve', side_effect=OSError('address unavailable'))
    process = mocker.patch('sbclaude.remote.sp.run')
    socket = tmp_path / 'app-server-control/app-server-control.sock'
    with pytest.raises(remote.RemoteError,
                       match='Could not open the Codex terminal: address unavailable'):
        remote.launch(socket, ['docker', 'run'], tmp_path, 'box', 'host', ())
    assert 'sbclaude stop -n box' in capsys.readouterr().err
    process.assert_not_called()
