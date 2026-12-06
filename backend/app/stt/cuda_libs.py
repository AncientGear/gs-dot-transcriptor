"""Make pip-installed CUDA libraries loadable without exporting LD_LIBRARY_PATH.

CTranslate2 links against cuBLAS/cuDNN at load time. When those come from pip
(``nvidia-cublas-cu12`` / ``nvidia-cudnn-cu12``, see ``backend/requirements-gpu.txt``)
they live inside site-packages and the dynamic loader never looks there, so
faster-whisper fails with "libcublas.so.12: cannot open shared object file"
unless the user exports LD_LIBRARY_PATH.

Loading them here with ``ctypes.CDLL(..., RTLD_GLOBAL)`` puts them in the
process the same way, so ``WHISPER_DEVICE=cuda`` works out of the box.

Both packages are *namespace* packages (``nvidia/cublas/lib`` has no
``__init__.py``), so they expose ``__path__`` and no ``__file__``: the directory
comes from ``list(pkg.__path__)[0]``.
"""

from __future__ import annotations

import ctypes
import glob
import importlib
import logging
import os

log = logging.getLogger(__name__)

PACKAGES = ("nvidia.cublas.lib", "nvidia.cudnn.lib")
_CORE = ("libcublas.so", "libcublasLt.so", "libcudnn.so")  # depend on the rest: load last
_preloaded = False


def preload_cuda_libraries() -> bool:
    """Load every CUDA .so found in the pip packages. True if anything loaded."""
    global _preloaded
    if _preloaded:
        return True
    _preloaded = True

    paths: list[str] = []
    for name in PACKAGES:
        try:
            package = importlib.import_module(name)
        except ImportError:
            log.debug("%s is not installed", name)
            continue
        directories = list(getattr(package, "__path__", []) or [])
        if not directories:
            log.debug("%s has no __path__", name)
            continue
        paths.extend(sorted(glob.glob(os.path.join(directories[0], "*.so*"))))
    paths = list(dict.fromkeys(paths))  # both packages may resolve to the same directory
    if not paths:
        log.debug("no pip-installed CUDA libraries to preload")
        return False

    # Dependencies first, then the dispatcher libraries that need them.
    paths.sort(key=lambda path: (os.path.basename(path).startswith(_CORE), path))
    failures: list[str] = []
    loaded = _load_all(paths, failures)
    if failures:  # one retry: a sibling may have been the missing dependency
        loaded += _load_all(failures, [])
    if loaded:
        log.info("preloaded %d CUDA libraries from pip packages", loaded)
    return loaded > 0


def _load_all(paths: list[str], failures: list[str]) -> int:
    loaded = 0
    for path in paths:
        if not path.endswith(".so") and ".so." not in os.path.basename(path):
            continue
        try:
            ctypes.CDLL(path, mode=ctypes.RTLD_GLOBAL)
            loaded += 1
        except OSError as exc:
            log.debug("could not preload %s: %s", path, exc)
            failures.append(path)
    return loaded
