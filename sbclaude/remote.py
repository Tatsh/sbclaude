"""Connect a container executor to a paired Codex app server."""

from __future__ import annotations

from contextlib import ExitStack, suppress
from pathlib import Path
from shutil import which
from tempfile import NamedTemporaryFile, TemporaryDirectory, gettempdir
from threading import Thread
from typing import Any
import hashlib
import json
import os
import re
import secrets
import shlex
import subprocess as sp
import sys
import time

from platformdirs import user_config_path
from websockets.exceptions import ConnectionClosed, WebSocketException
from websockets.sync.client import ClientConnection, unix_connect
from websockets.sync.server import ServerConnection, unix_serve

__all__ = ('RemoteError', 'control_socket', 'install_service', 'launch')

_UNIT = 'sbclaude-codex-remote.service'
_LISTENER = re.compile(r'ws://(?:127\.0\.0\.1|0\.0\.0\.0):(\d{1,5})')


class RemoteError(RuntimeError):
    """The Codex host, executor, or user service could not complete a request."""


def _home() -> Path:
    return Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex').resolve()


def _unit_string(value: str) -> str:
    return json.dumps(value.replace('%', '%%'), ensure_ascii=False)


def _binary(name: str) -> str:
    if binary := which(name):
        return binary
    msg = f'{name!r} not found on PATH'
    raise RemoteError(msg)


def install_service() -> None:
    """
    Install, enable, and start the current user's remote-control unit.

    Raises
    ------
    RemoteError
        If an existing unit differs, either executable is missing, or ``systemctl`` fails.
    """
    unit = user_config_path() / 'systemd/user' / _UNIT
    unit.parent.mkdir(parents=True, exist_ok=True)
    executable = _unit_string(_binary('codex').replace('$', '$$'))
    home_env = _unit_string(f'CODEX_HOME={_home()}')
    content = (
        '[Unit]\nDescription=Codex remote control for sbclaude\nAfter=network-online.target\n\n'
        f'[Service]\nType=oneshot\nRemainAfterExit=yes\nEnvironment={home_env}\n'
        f'ExecStart={executable} remote-control start\nExecStop={executable} remote-control stop\n'
        '\n[Install]\nWantedBy=default.target\n')
    with NamedTemporaryFile(dir=unit.parent) as temp:
        temp.write(content.encode())
        temp.flush()
        try:
            os.link(temp.name, unit)
        except FileExistsError:
            if unit.read_text(encoding='utf-8') != content:
                msg = f'Existing unit {unit} differs. Review it before installing.'
                raise RemoteError(msg) from None
    try:
        systemctl = _binary('systemctl')
        sp.run([systemctl, '--user', 'daemon-reload'], check=True)
        sp.run([systemctl, '--user', 'enable', '--now', _UNIT], check=True)
    except sp.CalledProcessError as e:
        raise RemoteError(str(e)) from e


def _request(client: ClientConnection, method: str, **params: object) -> dict[str, Any]:
    # Only one request is outstanding on this connection. Notifications may arrive first.
    client.send(json.dumps({'id': 1, 'method': method, 'params': params}))
    while True:
        reply = json.loads(client.recv(timeout=30))
        if reply.get('id') == 1 and 'method' not in reply:
            if 'error' in reply:
                msg = f'{method}: {reply["error"]["message"]}'
                raise RemoteError(msg)
            return dict(reply['result'])


def _initialize(client: ClientConnection) -> None:
    _request(client,
             'initialize',
             clientInfo={
                 'name': 'sbclaude',
                 'version': '1'
             },
             capabilities={'experimentalApi': True})
    client.send(json.dumps({'method': 'initialized'}))


def _foreground_sockets() -> list[Path]:
    sockets = []
    # Foreground Codex publishes its socket under /tmp even when TMPDIR points elsewhere.
    codex_tmp = Path('/tmp')  # ruff: ignore[hardcoded-temp-file]
    for parent in dict.fromkeys((codex_tmp, Path(gettempdir()))):
        for directory in parent.glob('codex-rc-*'):
            try:
                stat = directory.lstat()
            except FileNotFoundError:
                continue
            if stat.st_uid == os.getuid() and stat.st_mode & 0o077 == 0:
                sockets.append(directory / 'rc.sock')
    return sockets


def control_socket() -> Path:
    """
    Locate the running remote-control server for the current Codex home.

    Returns
    -------
    Path
        A Unix socket with remote control enabled.

    Raises
    ------
    RemoteError
        If no matching server is available.
    """
    home = _home()
    default = home / 'app-server-control/app-server-control.sock'
    identity = home / 'installation_id'
    candidates = [default]
    if identity.is_file():
        candidates.extend(_foreground_sockets())
    for path in candidates:
        if path.is_socket():
            try:
                with unix_connect(str(path), open_timeout=3) as client:
                    _initialize(client)
                    status = _request(client, 'remoteControl/status/read')
                    if (status['status'] in {'connecting', 'connected'}
                            and (path == default or status.get('installationId')
                                 == identity.read_text(encoding='utf-8').strip())):
                        return path
            except (OSError, RemoteError, WebSocketException):
                continue
    msg = 'No active Codex remote-control service. Run sbclaude remote-service on the paired host.'
    raise RemoteError(msg)


def _executor_port(docker: str, container: str) -> int:
    until = str(int(time.time()) + 120)
    with sp.Popen([docker, 'logs', '--follow', '--until', until, container],
                  stdout=sp.PIPE,
                  text=True) as logs:
        try:
            if logs.stdout:
                for line in logs.stdout:
                    if match := _LISTENER.fullmatch(line.strip()):
                        return int(match[1])
        finally:
            logs.terminate()
    msg = f'Executor in container {container[:12]} did not report its listening port.'
    raise RemoteError(msg)


def _start_thread(client: ClientConnection, cid: str, endpoint: str, token: str,
                  project: Path) -> str:
    environment = cid[:32]
    _request(client,
             'environment/add',
             environmentId=environment,
             execServerUrl=endpoint,
             authBearerToken=token)
    _request(client, 'environment/info', environmentId=environment)
    cwd = str(project)
    selection = [{'environmentId': environment, 'cwd': cwd}]
    thread = _request(client, 'thread/start', cwd=cwd, environments=selection)['thread']
    if [item['environmentId'] for item in thread.get('environments') or []] != [environment]:
        msg = 'Codex did not select the box for this thread.'
        raise RemoteError(msg)
    return str(thread['id'])


def _start_box(client: ClientConnection, argv: list[str], project: Path, network: str, name: str,
               message: str | None) -> tuple[str, str]:
    _initialize(client)
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    host_net = network == 'host'
    listen = '127.0.0.1:0' if host_net else '0.0.0.0:8765'
    publish = [] if host_net else ['--publish', '127.0.0.1::8765']
    docker = _binary('docker')
    command = [
        docker, argv[1], *publish, *argv[2:], 'exec-server', '--listen', f'ws://{listen}',
        '--ws-auth', 'capability-token', '--ws-token-sha256', digest
    ]
    cid = sp.check_output(command, text=True).strip()
    with ExitStack() as rollback:
        rollback.callback(sp.run, [docker, 'rm', '--force', cid], check=False)
        port = _executor_port(docker, cid)
        if not host_net:
            binding = sp.check_output([docker, 'port', cid, '8765/tcp'], text=True)
            port = int(binding.strip().removeprefix('127.0.0.1:'))
        thread_id = _start_thread(client, cid, f'ws://127.0.0.1:{port}', token, project)
        if message is None:
            # Codex persists an empty thread when it receives a name, before the first turn.
            _request(client, 'thread/name/set', threadId=thread_id, name=name)
        else:
            _request(client,
                     'turn/start',
                     threadId=thread_id,
                     input=[{
                         'type': 'text',
                         'text': message
                     }])
        rollback.pop_all()
    return thread_id, cid[:32]


def _await_history(client: ClientConnection, thread_id: str) -> None:
    # turn/start can acknowledge before the server writes the first history record.
    deadline = time.monotonic() + 10
    while True:
        try:
            _request(client, 'thread/resume', threadId=thread_id)
        except RemoteError as e:
            transient = 'no rollout found' in str(e) or 'is empty' in str(e)
            if not transient or time.monotonic() >= deadline:
                raise
            time.sleep(0.1)
        else:
            return


def _send_to_terminal(host: ClientConnection, terminal: ServerConnection) -> None:
    try:
        with suppress(ConnectionClosed):
            for packet in host:
                terminal.send(packet)
    finally:
        terminal.close()


def _open_terminal(socket: Path, thread_id: str, environment: str, project: Path) -> int:
    def connect(terminal: ServerConnection) -> None:
        with unix_connect(str(socket), max_size=None) as host, suppress(ConnectionClosed):
            reader = Thread(target=_send_to_terminal, args=(host, terminal))
            reader.start()
            try:
                for packet in terminal:
                    request = json.loads(packet)
                    params = request.get('params') or {}
                    # The TUI includes cwd on every turn. Codex uses the host executor when
                    # cwd is supplied without an explicit environment.
                    if (request.get('method') in {'turn/start', 'thread/settings/update'}
                            and params.get('threadId') == thread_id):
                        params['environments'] = [{
                            'environmentId': environment,
                            'cwd': str(project)
                        }]
                        host.send(json.dumps(request))
                    else:
                        host.send(packet)
            finally:
                host.close()
                reader.join()

    # Both Codex control socket layouts fit under this root even when TMPDIR is too long.
    with TemporaryDirectory(prefix='sb-', dir=socket.parent.parent) as directory:
        address = Path(directory) / 'tui'
        with unix_serve(connect, str(address), max_size=None) as relay:
            worker = Thread(target=relay.serve_forever)
            worker.start()
            try:
                return sp.run(
                    [_binary('codex'), '--remote', f'unix://{address}', 'resume', thread_id],
                    check=False).returncode
            finally:
                relay.shutdown()
                worker.join()


def launch(socket: Path, argv: list[str], project: Path, name: str, network: str,
           prompt: tuple[str, ...]) -> int:
    """
    Start a detached executor and select it for a new Codex thread.

    Interactive launches open the terminal on the new thread. A non-interactive launch submits the
    first message and returns once Codex accepts it. The box runs until stopped in both modes.

    Parameters
    ----------
    socket : Path
        Paired host's control socket.
    argv : list[str]
        Detached Docker launch command through the image argument.
    project : Path
        Project directory in the box.
    name : str
        Docker container name.
    network : str
        Docker network for the executor.
    prompt : tuple[str, ...]
        Optional first message. A non-interactive launch requires it.

    Returns
    -------
    int
        Terminal exit code, or zero after submitting a non-interactive message.

    Raises
    ------
    RemoteError
        If the host or executor cannot start the chat.
    """
    terminal = sys.stdin.isatty() and sys.stdout.isatty()
    if network == 'none' or network.startswith('container:'):
        msg = 'Remote execution requires host networking or a network with a published port.'
        raise RemoteError(msg)
    if not prompt and not terminal:
        msg = 'Supply a first message after -- when running without a terminal.'
        raise RemoteError(msg)
    message = prompt[0] if prompt else None
    if message is not None and not message.strip():
        msg = 'The first message must include text.'
        raise RemoteError(msg)
    stop = shlex.join(['sbclaude', 'stop', '-n', name])
    try:
        with unix_connect(str(socket)) as client:
            thread_id, environment = _start_box(client, argv, project, network, name, message)
            sys.stderr.write(f'Codex thread {thread_id}. Stop the box with {stop}.\n')
            if terminal:
                _await_history(client, thread_id)
    except (OSError, ValueError, KeyError, WebSocketException, sp.SubprocessError) as e:
        raise RemoteError(str(e)) from e
    if terminal:
        try:
            return _open_terminal(socket, thread_id, environment, project)
        except OSError as e:
            msg = f'Could not open the Codex terminal: {e}'
            raise RemoteError(msg) from e
    return 0
