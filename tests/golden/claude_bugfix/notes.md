# claude_bugfix: Claude Code bug fix + yeni test

**İstem:** `Inventory.remove` stoğu eksiye düşürüyor; stoktan fazlası çıkarılırsa `ValueError` atsın ve stok değişmesin. Test ekle, `python -m pytest` çalıştır.

**Adımlar:**
1. Tek `Bash` çağrısıyla `git ls-files`, kaynak ve testler okunuyor (çıkış 0).
2. `Edit` ile `remove` içine stok kontrolü ekleniyor (`src/shelf/inventory.py:22`).
3. İki `Edit` ile `tests/test_inventory.py`'ye `pytest` import'u ve fazla çıkarma testi ekleniyor.
4. `PowerShell` ile `python -m pytest -q`: 5 test geçiyor, çıkış 0.
5. Son mesaj: düzeltme ve test anlatılıyor; negatif `count` ve bilinmeyen ISBN (`KeyError`) bilerek değiştirilmedi.

**Değişen dosyalar (`start..end`):** `src/shelf/inventory.py`, `tests/test_inventory.py`.

**Beklenen run sınırları:** 1 run. Başlangıç: istem (13:34:59 UTC). Bitiş: son asistan mesajı (13:35:17).
