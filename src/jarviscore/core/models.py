"""Yerel model envanteri ve çalıştırıcı yönetimi.

docs/06 ilkesi: JarvisCore model seçimini kullanıcıya bırakır. Sistem
cihazdaki modelleri envantere alır, teknik ölçüm raporu çıkarır; hiçbir
modeli indirmez, silmez, varsayılan yapmaz veya değiştirmez. Model
ekleme/etkinleştirme her zaman PolicyEngine onayından geçer.

Bu modül çıkarımın kendisini yapmaz; llama.cpp tabanlı opsiyonel bir
sunucuya köprü kurar. RTX 3060 (12 GB VRAM) için büyük modellerde
kısmi GPU offload ölçümü ayrı bir rapor olarak tutulur.

Faz C3: sorumlulukler ayrı modüllere bölündü; bu dosya geriye dönük
uyumluluk için tek giriş noktası (re-export facade) olarak kalır.
"""

from .model_inventory import ModelInventory, ModelRecord
from .hardware_probe import HardwareProbe
from .llama_server import LlamaCppServer
from .ollama_server import OllamaServer

__all__ = [
    "ModelRecord", "ModelInventory", "HardwareProbe",
    "LlamaCppServer", "OllamaServer",
]
