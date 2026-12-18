#!/usr/bin/env python3
"""Build small online installers exclusively from the reviewed Git tree on Ubuntu."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "Scorework"))
import releases
from requirements_check import PACKAGES


def run(*args, **kwargs):
    subprocess.run(args, cwd=REPO, check=True, **kwargs)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO, text=True).strip()


def linux(source, archive, out, epoch):
    version = releases.VERSION
    target = out / releases.installer_name(version, False)
    with target.open("xb") as file:
        file.write(b"#!/usr/bin/python3 -I\n")
        with zipfile.ZipFile(file, "w") as app:
            for name, data in [
                ("__main__.py", (source / "packaging/linux_installer.py").read_bytes()),
                ("version.txt", version.encode()),
                ("packages.txt", " ".join(PACKAGES).encode()),
                ("source.zip", archive.read_bytes()),
            ]:
                entry = zipfile.ZipInfo(name)
                entry.external_attr = 0o100644 << 16
                app.writestr(entry, data)
    target.chmod(0o755)
    deb = source.parent / "deb"
    depends = ", ".join("python3 (>= 3.10)" if name == "python3" else name for name in PACKAGES)
    control = f"""Package: scorework
Version: {version}
Architecture: amd64
Maintainer: Scorework contributors <contributors@scorework.invalid>
Section: sound
Priority: optional
Depends: {depends}
Homepage: https://github.com/{releases.REPOSITORY}
Description: Local music transcription and score editing
 Launch Scorework from the applications menu after installing this package.
 On first launch the installer prepares a per-user audio engine and playback
 sounds using an internet connection. Optional models are managed in the app.
"""

    def put(name, data, mode=0o644):
        path = deb / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        path.chmod(mode)

    put("DEBIAN/control", control)
    put("usr/lib/scorework/scorework.run", target.read_bytes(), 0o755)
    put("usr/bin/scorework", '#!/bin/sh\nexec /usr/bin/python3 -I -B /usr/lib/scorework/scorework.run --launch "$@"\n', 0o755)
    desktop = (source / "Scorework/scorework.desktop").read_text()
    put("usr/share/applications/scorework.desktop", desktop.replace("Exec=scorework ", "Exec=/usr/bin/scorework "))
    put("usr/share/icons/hicolor/scalable/apps/scorework.svg", (source / "Scorework/scorework.svg").read_bytes())
    put("usr/share/doc/scorework/copyright", (source / "THIRD_PARTY.md").read_bytes() + b"\n" + (source / "LICENSE").read_bytes())
    for directory in [deb, *deb.rglob("*")]:
        if directory.is_dir():
            directory.chmod(0o755)
        os.utime(directory, (epoch, epoch))
    run("dpkg-deb", "--root-owner-group", "-Zxz", "--build", deb, out / f"scorework_{version}_amd64.deb",
        env=dict(os.environ, SOURCE_DATE_EPOCH=str(epoch)))


def artwork(source):
    """Reuse the application's own vector icon in the installer."""
    from PyQt6.QtCore import QSize, Qt
    from PyQt6.QtGui import QColor, QImage, QImageReader, QPainter, QPen

    def logo(width):
        reader = QImageReader(str(source / "Scorework/scorework.svg"))
        reader.setScaledSize(QSize(width, width))
        image = reader.read()
        if image.isNull():
            raise RuntimeError("Qt SVG support is required.")
        return image

    folder = source.parent
    if not logo(256).save(str(folder / "logo.ico"), "ICO"):
        raise RuntimeError("Could not write Windows setup icon.")
    banner = QImage(164, 314, QImage.Format.Format_RGB32)
    banner.fill(QColor("#161924"))
    painter = QPainter(banner)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.drawImage(44, 58, logo(76))
    heights = (6, 12, 19, 9, 15, 27, 38, 21, 14, 7, 11, 28, 18, 13, 30, 43, 26, 17, 7, 12, 25, 16, 11, 6)
    for i, size in enumerate(heights):
        pen = QPen(QColor("#81e4c3" if i < 12 else "#b9a2ff"))
        pen.setWidth(3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(1 + i * 7, 230 - size, 1 + i * 7, 230 + size)
    painter.end()
    if not banner.save(str(folder / "banner.bmp"), "BMP"):
        raise RuntimeError("Could not write Windows setup artwork.")


def windows(source, out):
    artwork(source)
    target = out / releases.installer_name(releases.VERSION, True)
    run("makensis", "-V2", "-WX", f"-DVERSION={releases.VERSION}", f"-DSOURCE={source}",
        f"-DOUTPUT={target}", f"-DICON={source.parent / 'logo.ico'}",
        f"-DBANNER={source.parent / 'banner.bmp'}", source / "packaging/windows.nsi")
    if target.read_bytes()[:2] != b"MZ":
        raise RuntimeError("Installer is missing its Windows executable header.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=REPO / "dist")
    parser.add_argument("--staged", action="store_true", help="Local packaging tests only. Use the reviewed index.")
    args = parser.parse_args()
    version = releases.VERSION
    releases.parts(version)
    run("git", "diff", "--exit-code", "--quiet")
    if not args.staged:
        run("git", "diff", "--cached", "--exit-code", "--quiet")
    run(sys.executable, "-I", "-B", "tools/check_source.py")
    tree = git("write-tree") if args.staged else git("rev-parse", "HEAD")
    epoch = int(git("show", "-s", "--format=%ct", "HEAD"))
    destination = args.out.resolve()
    if destination.exists() and any(destination.iterdir()):
        parser.error("Choose an empty output directory.")
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="scorework-build-") as directory:
        work = Path(directory)
        out = work / "artifacts"
        out.mkdir()
        prefix = f"Scorework-{version}"
        archive = out / (prefix + "-source.zip")
        run("git", "archive", "--format=zip", f"--prefix={prefix}/", f"--output={archive}", tree)
        with zipfile.ZipFile(archive) as z:
            if z.testzip() is not None:
                raise RuntimeError("The Git source archive is corrupt.")
            z.extractall(work)
        source = work / prefix
        if (source / "Scorework/version.txt").read_text().strip() != version:
            raise RuntimeError("The working copy and release versions disagree.")
        linux(source, archive, out, epoch)
        windows(source, out)
        entries = []
        for path in sorted(out.iterdir()):
            if path.stat().st_size > releases.MAX_INSTALLER:
                raise RuntimeError(f"Unexpected installer size for {path.name}")
            entries.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n")
        (out / "SHA256SUMS.txt").write_text("".join(entries), encoding="ascii")
        for path in out.iterdir():
            shutil.copy2(path, destination / path.name)
        print(f"Built Scorework {version} from {tree} in {destination}")


if __name__ == "__main__":
    main()
