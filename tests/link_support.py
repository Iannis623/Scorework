"""Windows may restrict creating symlinks to developers or administrators."""

import sys


def make_link(link, target):
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as exc:
        if sys.platform != "win32" or exc.winerror != 1314:
            raise
        print("Skipping symlink check because this account lacks the Windows privilege.")
        return False
    return True
