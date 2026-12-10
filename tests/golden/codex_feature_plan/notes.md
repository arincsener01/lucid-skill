# codex_feature_plan: Codex küçük özellik + plan güncellemeleri

**İstem:** `Inventory.low_stock(threshold=3)` ekle (eşiğin altındaki kitaplar, başlığa göre sıralı) ve `report()` sonuna `Low stock: ...` satırı koy. Başlamadan `update_plan` ile kısa plan yaz, adımları bitirdikçe güncelle. Test ekle, `python -m pytest` çalıştır.

**Kayıt:** `codex exec -s workspace-write`, Codex CLI 0.163.0, model `gpt-5.6-sol`.

**Önemli gözlem:** `codex exec` oturumunda `update_plan` aracı yok; ajan bunu bir mesajında açıkça söylüyor. Plan, yapılandırılmış bir araç çağrısı olarak değil, `phase: "commentary"` olan `AgentMessage`'lar olarak geliyor: ilk mesaj planı ilan ediyor, sonra "Plan phase 1/2/3 is complete" mesajları geliyor. [04]'teki plan eşlemesi bu metin biçimini de hesaba katmalı.

**Adımlar:**
1. Plan ilanı (13:36:10).
2. İki PowerShell komutu: `AGENTS.md` araması, kaynak ve test okuma. Ardından "Plan phase 1 is complete".
3. Tek `FileChange` (13:36:42) iki dosyayı birlikte değiştiriyor. "Plan phase 2 is complete".
4. `python -m pytest`: 7 test geçiyor, çıkış 0. Sonra `git diff --check` ve `git status`. "Plan phase 3 is complete".
5. Son mesaj (13:37:03): özet.

**Değişen dosyalar (`start..end`):** `src/shelf/inventory.py`, `tests/test_inventory.py`.

**Beklenen run sınırları:** 1 run. Başlangıç: istem (13:36:07 UTC). Bitiş: son asistan mesajı (13:37:03) ve `task_complete`.

**Beklenen plan:** yok (`Plan.source = "none"`). Plan yalnızca ajanın metin mesajlarında ve liste değil, cümle halinde ("Plan phase 1 is complete"). Metin planı kuralı liste ister, bu yüzden lucid plan çıkarmaz.
