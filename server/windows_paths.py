"""Portable path checks for release files and project snapshots, independent of host OS."""
import re
import unicodedata

_DEVICES = re.compile(r'(?i)^(con|prn|aux|nul|conin\$|conout\$|com[1-9¹²³]|lpt[1-9¹²³])$')


def windows_length(text):
    return len(text.encode('utf-16-le')) // 2


def valid_component(part):
    return (bool(part) and not part.endswith((' ', '.'))
            and not re.search(r'[\x00-\x1f<>:"\\|?*]', part)
            and not _DEVICES.match(part.partition('.')[0].rstrip(' '))
            and windows_length(part) <= 255)


def preflight(names):
    """Conservative transfer check. Never change spelling or merge similar names."""
    seen = {}
    longest = 0
    for name in names:
        path = []
        components = name.split('/')
        longest = max(longest, windows_length(name))
        for index, part in enumerate(components):
            if not valid_component(part):
                raise ValueError("无法在 Windows 上保留某个文件名或目录名")
            path.append(unicodedata.normalize('NFC', part).casefold())
            identity = (part, index == len(components) - 1)
            if seen.setdefault(tuple(path), identity) != identity:
                raise ValueError("存在可能在 Windows 上相互覆盖的目录或文件")
    return longest
