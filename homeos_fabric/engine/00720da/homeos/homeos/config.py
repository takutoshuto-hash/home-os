"""家庭の設定（family.json）を読む。数字の根拠は family.json の _src に書いてある。"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


class Cfg(dict):
    """dict を属性でも読めるようにしたもの（cfg.energy.tariff.night）。"""

    def __getattr__(self, k):
        try:
            v = self[k]
        except KeyError as e:
            raise AttributeError(k) from e
        return v


def _wrap(x):
    if isinstance(x, dict):
        return Cfg({k: _wrap(v) for k, v in x.items()})
    if isinstance(x, list):
        return [_wrap(v) for v in x]
    return x


def load(path: str | Path | None = None, **override) -> Cfg:
    p = Path(path) if path else HERE / "family.json"
    raw = json.loads(p.read_text(encoding="utf-8"))
    for k, v in override.items():           # 例: load(engine={"futures": 6})
        if isinstance(v, dict):
            raw[k].update(v)
        else:
            raw[k] = v
    return _wrap(raw)


HOUSEHOLDS = {"family": "family.json", "single": "single.json", "elderly": "elderly.json"}


def load_household(name: str = "family", **override) -> Cfg:
    """family（共働きの夫婦＋小学生2人）／single（独身の会社員）／elderly（老夫婦）。"""
    return load(HERE / HOUSEHOLDS[name], **override)
