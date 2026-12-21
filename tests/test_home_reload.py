"""A deploy updates src/ under a running server: the next run must import the
new code instead of failing on names the already-loaded modules lack."""
import os
import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
HOME = str(ROOT / "Home.py")  # the reload check is copied from it, not run with its pages


def test_changed_src_is_imported_fresh(monkeypatch, tmp_path):
    module = tmp_path / "src" / "common" / "deploy_probe.py"
    module.parent.mkdir(parents=True)
    for pkg in (tmp_path / "src", module.parent):
        (pkg / "__init__.py").write_text("")
    module.write_text("VERSION = 1\n")
    home = tmp_path / "Home.py"
    home.write_text(Path(HOME).read_text(encoding="utf-8").split("_reload_src_if_changed()\n")[0]
                    + "_reload_src_if_changed()\n\nfrom src.common.deploy_probe import VERSION\nst.write(f'v{VERSION}')\n",
                    encoding="utf-8")
    saved = {m: sys.modules.pop(m) for m in list(sys.modules) if m == "src" or m.startswith("src.")}
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        at = AppTest.from_file(str(home)).run()
        assert not at.exception and at.markdown[0].value == "v1"
        at.run()
        assert at.markdown[0].value == "v1"  # unchanged files: nothing reloaded
        module.write_text("VERSION = 2\n")
        st = module.stat()
        os.utime(module, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
        at.run()
        assert not at.exception and at.markdown[0].value == "v2"
    finally:
        for m in [m for m in sys.modules if m == "src" or m.startswith("src.")]:
            sys.modules.pop(m)
        sys.modules.update(saved)

