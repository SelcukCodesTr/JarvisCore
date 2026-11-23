# Eval fixtures (Faz H)

Bu dizin, eval/CI araçlarının kullandığı **sürüm kontrollü** fixture'ları
barındırır. `data/eval/` (gitignore) yerine burası tercih edilir; araçlar
bulunamazsa eski `data/eval/` yoluna geri döner.

## Dosyalar

| Dosya | İçerik |
| --- | --- |
| `bfcl_exec_simple.json` | BFCL v3 exec_simple — 100 tek-çağrılı tool-call görevi |
| `bfcl_exec_parallel.json` | BFCL v3 exec_parallel — 50 paralel/çok-çağrılı görev |
| `coder_tasks.json` | Coder-Next kod benchmark'ı — 12 Python kod görevi |
| `coder_known_good.json` | Kod görevleri için bilinen-doğru çözümler (`--dry-run`) |

## BFCL şeması

Her dosya bir **JSON array**'idir; her kayıt şu alanları içerir:

```jsonc
{
  "id": "exec_simple_0",              // benzersiz görev kimliği (string)
  "question": [[                       // tur listesi; her tur mesaj listesi
    {"role": "user", "content": "..."}
  ]],
  "function": [{                       // modele verilen tool şemaları
    "name": "calc_binomial_probability",
    "description": "...",
    "parameters": {
      "type": "dict",
      "properties": {"n": {"type": "integer", "description": "..."}},
      "required": ["n"]
    }
  }],
  "execution_result_type": ["exact_match"],  // her ground truth çağrısı için
  "ground_truth": ["calc_binomial_probability(n=20, k=5, p=0.6)"]
}
```

`ground_truth` ve `execution_result_type` aynı uzunlukta listelerdir;
`exec_parallel` kayıtlarında birden çok öğe bulunur. CLI şu an ilk çağrıyı
(`ground_truth[0]`) puanlar; bu davranış korunmuştur.

## Kod benchmark şeması

`coder_tasks.json` bir JSON array'dir:

```jsonc
{
  "id": "coder_01_two_sum",
  "prompt": "Write a Python function ...",
  "language": "python",
  "reference_tests": "from solution import two_sum\n\ndef test_...(): ...",
  "timeout_seconds": 20
}
```

Harness, model yanıtındaki ` ```python ` bloklarını `solution.py` olarak yazar,
`reference_tests` değerini `test_solution.py` olarak kaydeder ve geçici bir
dizinde `pytest` çalıştırır. `coder_known_good.json`, görev kimliğinden ham
Python kaynak koduna eşleme yapar; `--dry-run` ağ kullanmadan bu çözümleri
besler.

## Köken (provenance)

BFCL kayıtları, yerel `data/eval/BFCL_v3_exec_simple.json` (100) ve
`data/eval/BFCL_v3_exec_parallel.json` (50) dosyalarından dönüştürülmüştür;
orijinal Berkeley Function Calling Leaderboard (v3) exec kategorisinin
yerel kopyalarıdır. Dönüşümde yalnızca `id`, `question`, `function`,
`execution_result_type` ve `ground_truth` alanları korunmuş; tool şemaları
sabit bir alan alt kümesine indirgenmiş, mesajlar `role`/`content` ile
sınırlandırılmıştır. İçerik (doğal dil ve doğru cevaplar) değiştirilmemiştir.

Kod görevleri ve bilinen-doğru çözümler bu depo için yazılmış özgün
fixture'lardır; dış veri/kaynak içermez.
