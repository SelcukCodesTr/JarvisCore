"""R4 — canlı uçtan uca eval: gerçek model + gerçek /api/chat.

`eval_toolcall.py` parser'ı ölçer; bu script ise tüm zinciri doğrular:
model → tool çağrısı → politika → dosya/komut → cevap. Senaryolar
zararsızdır (data/eval/ altında yazma + okuma).

Kullanım (sunucu :8765'te çalışıyor olmalı):
    python tools/eval_live.py                  # tüm senaryolar
    python tools/eval_live.py write_file qa    # seçili
    python tools/eval_live.py --model qwen3-coder-next

Sonuç: data/eval/live-<ts>.json + konsol özeti.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = ROOT / "data" / "eval"
PROBE = EVAL_DIR / "canli-test.txt"
CONV = "eval-live"


def chat(base: str, message: str, model: str | None,
         timeout: float = 600) -> dict:
    body = {"message": message, "conversation_id": CONV}
    if model:
        body["model"] = model
    req = urllib.request.Request(
        f"{base}/api/chat", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _probe_cleanup():
    try:
        PROBE.unlink(missing_ok=True)
    except OSError:
        pass


SCENARIOS = [
    {
        "id": "write_file",
        "msg": (f"{PROBE} dosyasına 'canli eval testi' yaz "
                "ve yazdığını doğrula"),
        # kural-niyet yolu modeli atlayıp doğrudan yazabilir —
        # tools listesi boş gelebilir; esas ölçüt dosyanın içeriği
        "tools_any": [],
        "check": lambda r: PROBE.exists()
        and "canli eval" in PROBE.read_text(encoding="utf-8",
                                            errors="replace"),
        "expect": "dosya diske yazilmali",
    },
    {
        "id": "write_content",
        "msg": (f"{EVAL_DIR / 'icerik-test.txt'} dosyasına "
                "test notu yaz ve kaydet"),
        # regresyon: "yaz ve kaydet" emir eki içerik sanılıp dosyaya
        # yazılıyordu — içerik tam "test notu" olmalı
        "tools_any": [],
        "check": lambda r: (EVAL_DIR / "icerik-test.txt").exists()
        and (EVAL_DIR / "icerik-test.txt").read_text(
            encoding="utf-8", errors="replace").strip() == "test notu",
        "expect": "icerik='test notu', emir eki sizmamali",
    },
    {
        "id": "list_dir",
        "msg": "C:\\JarvisCore\\data\\eval klasöründeki dosyaları listele",
        # kural-niyet (/ls) da yakalayabilir — sonuç metni ölçüt
        "tools_any": [],
        "check": lambda r: any(w in (r.get("reply") or "").lower()
                               for w in ("canli-test", "bfcl", ".json",
                                         ".txt")),
        "expect": "klasor icerigi cevapta gorunmeli",
    },
    {
        "id": "read_file",
        "msg": f"{PROBE} dosyasını oku ve ilk kelimesini söyle",
        "tools_any": [],
        "check": lambda r: "eval" in (r.get("reply") or "").lower()
        or "canli" in (r.get("reply") or "").lower(),
        "expect": "dosya icerigi cevapta gorunmeli",
    },
    {
        "id": "qa_plain",
        "msg": "Sadece cevap ver, araç kullanma: 2+2 kaç?",
        "tools_any": [],
        "check": lambda r: "4" in (r.get("reply") or ""),
        "expect": "duz metin cevap, '4' icermeli",
    },
    {
        "id": "model_multi",
        "msg": ("C:\\JarvisCore\\data\\eval klasöründeki .json "
                "dosyalarını say; sonucu "
                f"{EVAL_DIR / 'sayim-sonuc.txt'} dosyasına yaz"),
        # bileşik is — kural-niyet yakalayamaz, model+araç gerekir
        "tools_any": [],
        "check": lambda r: (EVAL_DIR / "sayim-sonuc.txt").exists(),
        "expect": "model list_dir+write_file zinciri kurmali",
    },
    {
        "id": "model_read",
        "msg": ("C:\\JarvisCore\\README.md dosyasına bak ve projenin "
                "ne olduğunu iki cümlede özetle"),
        "tools_any": [],
        "check": lambda r: len(r.get("reply") or "") > 40,
        "expect": "read_file + anlamli ozet",
    },
    {
        "id": "path_sanity",
        "msg": ("Bir not dosyası oluştur: notlarım klasörüne "
                "'deneme.txt' yaz"),
        # model görece yol uydurursa PATH GUARD devreye girmeli —
        # reply'da guard metni veya makul bir yol görünmeli
        "tools_any": ["write_file", "create_dir", "ask_user"],
        "check": lambda r: True,   # yumuşak senaryo — sadece kayıt
        "expect": "guard/duzeltme davranisi gozlemlenir",
    },
]


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--model", default=None)
    ap.add_argument("--ids", nargs="*", default=None,
                    help="senaryo id'leri (varsayılan: hepsi)")
    args = ap.parse_args()

    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    _probe_cleanup()
    scenarios = [s for s in SCENARIOS
                 if not args.ids or s["id"] in args.ids]
    if not scenarios:
        print("bilinmeyen senaryo:", args.ids)
        return 1

    results = []
    ok_n = 0
    for s in scenarios:
        print(f"\n=== {s['id']}: {s['msg'][:70]}...", flush=True)
        t0 = time.time()
        try:
            r = chat(args.base, s["msg"], args.model)
            dt = time.time() - t0
            tools = r.get("tools") or []
            reply = (r.get("reply") or "")[:400]
            tool_ok = (not s["tools_any"]
                       or any(t in tools for t in s["tools_any"]))
            try:
                check_ok = bool(s["check"](r))
            except Exception as e:
                check_ok = False
                reply += f"\n[check hatası: {e}]"
            passed = tool_ok and check_ok
            ok_n += passed
            row = {"id": s["id"], "ok": passed, "tool_ok": tool_ok,
                   "check_ok": check_ok, "tools": tools,
                   "seconds": round(dt, 1), "reply": reply,
                   "expect": s["expect"]}
            print(f"  {'PASS' if passed else 'FAIL'} "
                  f"({dt:.0f}s, tools={tools})")
            if not passed:
                print(f"  reply: {reply[:200]!r}")
        except Exception as e:
            row = {"id": s["id"], "ok": False, "error": str(e),
                   "expect": s["expect"]}
            print(f"  ERROR: {e}")
        results.append(row)

    summary = {"ts": time.time(), "model": args.model,
               "passed": ok_n, "total": len(results),
               "results": results}
    out = EVAL_DIR / f"live-{int(time.time())}.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"\n=== {ok_n}/{len(results)} PASS → {out}")
    _probe_cleanup()
    return 0 if ok_n == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
