import os


def child_environment():
    # Subprocesses receive executable lookup and platform paths only.
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "TMPDIR"}
    return {name: value for name, value in os.environ.items() if name.upper() in allowed}
