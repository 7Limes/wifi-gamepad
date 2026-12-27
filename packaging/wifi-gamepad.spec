# PyInstaller recipe for the desktop app. Run packaging/build.sh to use it.
import re
from pathlib import Path

root = Path(SPECPATH).parent

analysis = Analysis(
    [str(root / "gui.py")],
    pathex=[str(root)],
    datas=[(str(root / "static"), "static")],
    runtime_hooks=[str(root / "packaging/restore_library_path.py")],
)

# Parts of Qt for devices without a desktop, and for networking, which Qt isn't used for here.
UNUSED = re.compile(
    r"/plugins/(egldeviceintegrations|generic|networkinformation|tls)/"
    r"|/plugins/platforms/libq(eglfs|linuxfb|minimal|minimalegl|vkkhrdisplay|vnc)\.so"
    r"|libQt6(EglF[Ss]\w*|Network)\.so"
)
# Libraries that desktops may not have installed. The rest have to be the system's own: Qt loads
# the system's GTK to match the desktop's theme, and that fails if it finds older versions here.
RARE = re.compile(r"libxcb-|libxkbcommon")


def wanted(entry):
    name, source, _kind = entry
    if UNUSED.search(name):
        return False
    from_system = source.startswith(("/lib/", "/lib64/", "/usr/lib/", "/usr/lib64/"))
    return not from_system or RARE.match(Path(name).name)


# Symlinks to libraries are listed as data.
analysis.binaries = [entry for entry in analysis.binaries if wanted(entry)]
kept = {name for name, _source, _kind in analysis.binaries}
analysis.datas = [
    entry
    for entry in analysis.datas
    if entry[2] != "SYMLINK" or str(Path(entry[0]).parent / entry[1]) in kept
]

exe = EXE(PYZ(analysis.pure), analysis.scripts, exclude_binaries=True, name="wifi-gamepad", console=True)
COLLECT(exe, analysis.binaries, analysis.datas, name="wifi-gamepad")
