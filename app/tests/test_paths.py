"""Тесты app/paths.py: корень проекта в исходном и packaged-режиме (сборка exe)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def main():
    # исходный режим: корень = каталог проекта, интерпретатор = sys.executable
    check(not paths.is_frozen(), "исходный режим не frozen")
    check(paths.project_root() == ROOT,
          "project_root в исходном режиме == каталог проекта: %s"
          % paths.project_root())
    check(paths.python_executable() == sys.executable,
          "python_executable в исходном режиме == sys.executable")

    # packaged-режим: корень = каталог exe; python из PATH (или "python")
    saved = (getattr(sys, "frozen", None), sys.executable)
    try:
        sys.frozen = True
        sys.executable = str(ROOT / "dist" / "EDTraderAssistant"
                             / "EDTraderAssistant.exe")
        check(paths.is_frozen(), "frozen определяется по sys.frozen")
        check(paths.project_root() == ROOT / "dist" / "EDTraderAssistant",
              "project_root в frozen == каталог exe: %s" % paths.project_root())
        exe = paths.python_executable()
        check(bool(exe), "python_executable в frozen непустой: %r" % exe)
    finally:
        if saved[0] is None:
            del sys.frozen
        else:
            sys.frozen = saved[0]
        sys.executable = saved[1]

    # --- пользовательские рантайм-пути (%LOCALAPPDATA% + переопределение env) ---
    import os
    import tempfile
    from app import paths as _p
    from app import settings as _st
    with tempfile.TemporaryDirectory() as td:
        prev_env = os.environ.get("ED_TRADER_USER_DATA")
        os.environ["ED_TRADER_USER_DATA"] = td
        try:
            check(_p.user_data_root() == Path(td),
                  "user_data_root уважает ED_TRADER_USER_DATA")
            check(_p.region_cache_dir() == Path(td) / "data" / "economy",
                  "region_cache_dir внутри user_data_root")
            check(_st._default_settings_path() == Path(td) / "settings.json",
                  "путь настроек по умолчанию — в пользовательском каталоге")
            s0 = _st.default_settings()
            s0.ship_name = "Python"
            _st.save_settings(s0)
            s1, _w = _st.load_settings()
            check(s1.ship_name == "Python"
                  and (Path(td) / "settings.json").is_file(),
                  "save/load настроек round-trip в пользовательском каталоге")
        finally:
            if prev_env is None:
                os.environ.pop("ED_TRADER_USER_DATA", None)
            else:
                os.environ["ED_TRADER_USER_DATA"] = prev_env

    print("OK test_paths: %d checks" % CHECKS)


if __name__ == "__main__":
    main()