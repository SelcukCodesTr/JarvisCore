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


class PendingToolsProxy:
    """app._pending_tools bağlantısının yeniden bağlanmasına dayanıklı
    vekil — routes/chat/_impl.py'deki sınıfın ortak karşılığı."""

    def _list(self):
        lst = getattr(_srv, "_pending_tools", None)
        return lst if isinstance(lst, list) else []

    def __iter__(self):
        return iter(self._list())

    def __len__(self):
        return len(self._list())

    def __bool__(self):
        return bool(self._list())

    def __getitem__(self, key):
        return self._list()[key]

    def __setitem__(self, key, value):
        self._list()[key] = value

    def append(self, item):
        self._list().append(item)

    def extend(self, items):
        self._list().extend(items)

    def pop(self, *a):
        return self._list().pop(*a)

    def clear(self):
        self._list().clear()

    def copy(self):
        return list(self._list())

    def index(self, *a):
        return self._list().index(*a)

    def count(self, *a):
        return self._list().count(*a)

    def remove(self, *a):
        return self._list().remove(*a)

    def sort(self, *a, **kw):
        return self._list().sort(*a, **kw)


_MISSING = object()
_IMPL_MOD_NAME = "jarviscore.server.routes.chat._impl"


def _impl_module():
    import sys
    return sys.modules.get(_IMPL_MOD_NAME)


class ImplObjectProxy(AppObjectProxy):
    """routes/chat/_impl.py attribute'una çağrı anında delege eder.

    Testler `_impl.engine` gibi isimleri monkeypatch'ler; chat alt
    modüllerindeki fonksiyonlar bu isimleri _impl üzerinden çözmeli.
    _impl'de bulunmayan isimlerde app modülüne düşer.
    """

    def _target(self):
        m = _impl_module()
        if m is not None:
            v = getattr(m, self._app_name, _MISSING)
            if v is not _MISSING:
                return v
        return getattr(_srv, self._app_name)


class ImplPendingToolsProxy(PendingToolsProxy):
    """_impl._pending_tools'a delege eden varyant — testler oraya
    düz liste bağlayabilir; proxy ya da liste fark etmez."""

    def _list(self):
        m = _impl_module()
        v = getattr(m, "_pending_tools", None) if m is not None else None
        if isinstance(v, list):
            return v
        inner = getattr(v, "_list", None)
        if callable(inner):
            try:
                return inner()
            except Exception:
                pass
        return getattr(_srv, "_pending_tools", []) or []


def bind(names: list[str], module_globals: dict) -> None:
    """Bir modülün global'lerine app attribute vekilleri koyar."""
    for name in names:
        module_globals[name] = AppObjectProxy(name)
