"""FastAPI route modülleri — app.py'den ayrıştırılmış endpoint grupları.

Her modül `APIRouter` sunar; app.py `include_router` ile bağlar.
Store'lara (`reminders`, `journal` vb.) app modülü üzerinden tembel
 erişimle ulaşılır — app.py import döngüsünü önlemek için attribute
lookup'lar istek anında yapılır.
"""
