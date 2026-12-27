"""Runs before the packaged app starts.

PyInstaller points LD_LIBRARY_PATH at the app's own libraries. This process has already read it, but
system programs like nmcli and openssl would inherit it and could load the wrong versions.
"""
import os

original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
if original is None:
    os.environ.pop("LD_LIBRARY_PATH", None)
else:
    os.environ["LD_LIBRARY_PATH"] = original
