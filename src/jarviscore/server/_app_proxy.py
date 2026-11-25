"""app.py'den çıkarılan modüller için geç bağlanan vekil.

routes/chat/_impl.py'deki _AppObjectProxy ile aynı desen: store'lar ve
fonksiyonlar app modülüne çağrı anında bağlanır — app.py import
sırasında döngüsel import olmaz, testler app.*'ı yeniden
bağladığında vekil de yeni hedefi görür.
"""

from __future__ import annotations

from jarviscore.server import app as _srv


class AppObjectProxy:
    """app modülündeki bir attribute'a çağrı anında delege eder."""

    def __init__(self, name: str) -> None:
        object.__setattr__(self, "_app_name", name)

    def _target(self):
        return getattr(_srv, self._app_name)

    def __getattr__(self, item):
        return getattr(self._target(), item)

    def __setattr__(self, item, value):
        setattr(self._target(), item, value)

    def __call__(self, *a, **kw):
        return self._target()(*a, **kw)

    def __iter__(self):
        return iter(self._target())

    def __len__(self):
        return len(self._target())

    def __bool__(self):
        return bool(self._target())

    def __getitem__(self, key):
        return self._target()[key]

    def __setitem__(self, key, value):
        self._target()[key] = value

    def __contains__(self, item):
        return item in self._target()

    def __truediv__(self, other):
        return self._target() / other

    def __enter__(self):
        return self._target().__enter__()

    def __exit__(self, *exc):
        return self._target().__exit__(*exc)


def bind(names: list[str], module_globals: dict) -> None:
    """Bir modülün global'lerine app attribute vekilleri koyar."""
    for name in names:
        module_globals[name] = AppObjectProxy(name)
