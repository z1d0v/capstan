"""python -m capstan_shell and bin/capstan-shell: the shell's entry point.

This is the composition root: it installs capstan-settings' page opener (an
optional package, imported on first use) into the chrome, then runs it.
"""
from collections.abc import Callable


def _open_settings(page: str, on_done: Callable[[bool], None]) -> None:
    from capstan_settings.launch import open_settings_async

    open_settings_async(page, on_done)


def run() -> int:
    from capstan_shell import chrome

    chrome.set_settings_opener(_open_settings)
    return chrome.main()


if __name__ == "__main__":
    raise SystemExit(run())
