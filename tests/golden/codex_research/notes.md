# codex_research: Codex araştırma (web), kod değişikliği yok

**İstem:** Python'da ISBN-13 kontrol hanesini doğrulamanın önerilen yolu ne? Bakımı süren kütüphaneleri (ör. isbnlib) web'de ara, son sürüm ve lisanslarını not et, kendimiz yazmakla karşılaştır. Kod değiştirme.

**Kayıt:** `codex exec -s read-only -c web_search="live"`, Codex CLI 0.163.0, model `gpt-5.6-sol`.

**Adımlar:**
1. İki PowerShell komutu (`CommandExecution`): `src` içinde ISBN araması ve proje dosyalarının okunması. İkisi de çıkış 0.
2. Beş web adımı (`item_completed` içinde `Extension`, `kind: "web.search"`): üç arama (`action.type: "search"`, birden çok `queries`), bir sayfa açma (`action.type: "other"`), bir sayfa içi arama (`action.type: "findInPage"`). Taşınan adapter bunları henüz okumuyor; [04]'te `WEB_SEARCH` / `WEB_FETCH` olacak.
3. Ara asistan mesajı (13:33:14) ve tablo içeren son öneri (13:33:55): python-stdnum, pyisbn, isbnlib, isbnlib2 karşılaştırması. Öneri: kontrolü `src/shelf` içinde yaklaşık 10 satırla yazmak.

**Değişen dosyalar:** yok (`start` ve `end` aynı commit).

**Beklenen run sınırları:** 1 run. Başlangıç: istem (13:32:37 UTC). Bitiş: son asistan mesajı (13:33:55) ve `task_complete`.
