"""Pinned, stable native keychain reader for locally signed Mac test builds.

The executable independently validates its parent's certificate and identifier.
Credentials travel over inherited pipes, never command arguments or files.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess

from keyring.errors import KeyringError
from server.credential_store import SystemCredentialStore


class MacCredentialAgentStore(SystemCredentialStore):
    def __init__(self, executable: Path, expected_sha256: str):
        super().__init__('mingyan-ai-platform-local-test')
        self.executable = Path(executable)
        self.expected_sha256 = expected_sha256

    def _check_agent(self):
        try:
            info = self.executable.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise ValueError('unsafe executable')
            if self.executable.parent.stat().st_mode & 0o022:
                raise ValueError('unsafe directory')
            if hashlib.sha256(self.executable.read_bytes()).hexdigest() != self.expected_sha256:
                raise ValueError('modified executable')
        except (OSError, ValueError) as error:
            raise KeyringError('明琰凭据组件缺失或校验失败；请修复安装，不会改用未验证的程序') from error

    def _call(self, operation, name, value=None):
        self._check_agent()
        request = dict(operation=operation, name=name)
        if value is not None:
            request['value'] = value
        try:
            response = subprocess.run([str(self.executable)], input=json.dumps(request),
                capture_output=True, text=True, timeout=300,
                env={'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LANG': 'en_US.UTF-8'})
            data = json.loads(response.stdout)
            if response.returncode != 0 or not isinstance(data, dict) or data.get('ok') is not True:
                raise ValueError('agent rejected request')
            result = data.get('value')
            if operation == 'get' and result is not None and not isinstance(result, str):
                raise ValueError('invalid value type')
            return result
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            # Never log a child reply, stderr, request, or key in an exception.
            raise KeyringError('明琰凭据组件未获授权或不可用；请检查系统授权后通过测试连接重试') from error

    def _read(self, name):
        return self._call('get', name)

    def _write(self, name, value):
        self._call('set', name, value)
