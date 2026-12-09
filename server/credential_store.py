from __future__ import annotations

from typing import Protocol
from threading import RLock

import keyring
from keyring.errors import KeyringError


class CredentialStore(Protocol):
    def get(self, name: str) -> str | None: ...

    def set(self, name: str, value: str) -> None: ...


class SystemCredentialStore:
    def __init__(self, service_name: str = "mingyan-ai-platform") -> None:
        self.service_name = service_name
        # One application lifetime only. Nothing is persisted outside keyring.
        # Serialize lookups so concurrent settings/task requests cannot produce
        # several authorization dialogs for the same item.
        self._lock = RLock()
        self._values: dict[str, str | None] = {}
        self._failed_reads: set[str] = set()

    def get(self, name: str) -> str | None:
        with self._lock:
            if name in self._values:
                return self._values[name]
            if name in self._failed_reads:
                raise KeyringError("系统凭据读取未获准或暂不可用，请通过测试连接重试授权")
            try:
                value = self._read(name)
            except KeyringError:
                self._failed_reads.add(name)
                raise
            self._values[name] = value
            return value

    def set(self, name: str, value: str) -> None:
        with self._lock:
            # Do not replace a cached working key until the system store accepts
            # the new value. A denied save must not look like a successful save.
            self._write(name, value)
            self._values[name] = value
            self._failed_reads.discard(name)

    def retry_failed(self, name: str) -> None:
        """An explicit connection test may request authorization again."""
        with self._lock:
            self._failed_reads.discard(name)

    def _read(self, name: str) -> str | None:
        return keyring.get_password(self.service_name, name)

    def _write(self, name: str, value: str) -> None:
        keyring.set_password(self.service_name, name, value)
