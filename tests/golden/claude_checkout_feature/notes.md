# claude_checkout_feature: Claude Code özellik, bir istek yolu ekliyor

Diğer vakalardan farklı olarak örnek repo `shelf` değil, küçük bir `shop`: bir checkout formu, bir orders API ve fiyatlama. Narrator'ın sequence seçtiği gerçek bir run için kaydedildi (NAR-46, NAR-52). Ajan `claude -p ... --model sonnet --allowedTools "Read,Edit,Write,Glob,Grep,Bash(python -m pytest*)"` ile çalıştırıldı.

**İstem:** Add discount codes at checkout. The customer types a code in the checkout form; the orders API passes it to pricing, which takes 10% off for a valid code and raises an error for an expired one. Add tests and run them.

**Adımlar:**
1. Altı `Read` ile `shop/` modülleri ve test dosyası okunuyor.
2. Dört `Edit`: `pricing.py` `total(items, code=None)`, `CODES` sözlüğü ve `ExpiredCodeError`; `orders_api.py` `body.get("code")` ile kodu fiyatlamaya geçiriyor; `checkout_form.py` `submit(cart, code=None)`; testlere geçerli, süresi geçmiş ve bilinmeyen kod ile formdan fiyatlamaya giden yolun testleri.
3. `Bash` ile `python -m pytest -q`: 5 test geçiyor.
4. Son mesaj: istenmeyen bir davranış da eklendi, bilinmeyen kod da hata veriyor.

**Değişen dosyalar (`start..end`):** `shop/pricing.py`, `shop/orders_api.py`, `shop/checkout_form.py`, `tests/test_pricing.py`.

**Beklenen run sınırları:** 1 run. Başlangıç: kullanıcı istemi. Bitiş: son asistan mesajı.

**Beklenen çizim:** sequence (form → orders API → pricing, cevaplar geri). Kapsam dışı uyarısı: bilinmeyen kodun hata vermesi.
