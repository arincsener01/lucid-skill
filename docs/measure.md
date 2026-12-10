# Ölçüm: skill yolu mu, luseit anlatıcısı mı? (NAR-74)

Soru şu: Run'ı, işi yapan ajanın kendisi bir skill ile anlatırsa ne olur? Bunu, luseit'in ayrı anlatıcısının (Haiku) anlatmasıyla maliyet, süre, güvenilirlik ve işletme yükü açısından karşılaştırıyoruz.

## Nasıl ölçüldü

Ölçüm 10 Aralık 2026'da, tek bir gerçek Claude Code oturumunda yapıldı. Oturumdaki model `claude-opus-5-5`'ti.

1. **Kurulum:** Ajan, `C:\dev\lucid-demo` reposunda küçük bir sepet modülü yazdı ve "initial cart" mesajıyla commit'ledi.
2. **Raporlanan iş:** Ajan sepete kargo ve `SAVE10` indirim kodunu ekledi. Kargo kuralı yeni bir dosyaya (`shop/shipping.py`) yazıldı ve `cart.py` bu dosyayı kullanıyor. Testler eklendi, commit atılmadı.
3. **Rapor:** Ayrı bir mesajla `/lucid-report` yazıldı.

İki taraf da aynı run'ı ve aynı olguları kullandı. Run olarak `#2` seçildi, diff tabanı `dccd946`, olgu sayısı 7.

- **Skill yolu:** Ajan `skills/lucid-report/SKILL.md`'deki adımları izledi. Token sayıları oturum log'undaki `usage` alanlarından alındı. Skill çağrısından başlayan run'daki 3 model çağrısı toplandı. Dolar tutarı `cost.py` içindeki fiyat tablosuyla hesaplandı.
- **luseit yolu:** `luseit-live` (`1c24ef0`) koduna dokunulmadı. Ölçüm, luseit'in `scripts/cost_compare.py` dosyasındaki `luseit_spend` yöntemiyle yapıldı: aynı run'ın olayları anlatıcıya verildi ve run sonunda tek bir çağrı yapıldı. Kullanılan betik [measure/luseit_narrate.py](measure/luseit_narrate.py). Arka uç, kullanıcının kendi `claude` CLI'ı (Haiku). Tutar arka ucun kendi raporundan alındı.
- **Sayfalar:** İki spec de aynı `lucid-skill report` komutuyla, aynı sayfa koduyla çizildi. Fark yalnızca yazılan metinde: [skill-spec.json](measure/skill-spec.json), [luseit-spec.json](measure/luseit-spec.json).

## Sonuçlar

| | Skill (ajanın kendisi, Opus 5.5) | luseit anlatıcısı (Haiku) |
|---|---|---|
| Model çağrısı | 3 | 1 |
| Girdi token'ı | 188,2k (179,0k önbellekten okuma, 9,2k önbelleğe yazma) | 17,0k (önbelleğe yazma) |
| Ajanın okuduğu `facts` çıktısı | 7,7 KB, yaklaşık 2,5k token | aynı olgular, kendi biçimiyle |
| Çıktı token'ı | 1,9k (spec 1,9 KB) | 3,7k |
| Maliyet | **$0,119** | **$0,0052** |
| Süre (skill'in başından cevaba kadar) | 20 sn | 17 sn (tek çağrı) |
| Doğrulayıcının attığı öğe | 0 | 0 |
| Betik süresi | `facts` 0,9 sn · `report` 1,3 sn | sunucu gerekiyor |

Skill yolu yaklaşık **23 kat** daha pahalı. Maliyetin dağılımı şöyle:

- Önbelleğe yazma: $0,046
- Çıktı: $0,038
- Oturum bağlamını önbellekten okuma: $0,036

Bu maliyetin çoğu olgulardan gelmiyor. Ajan zaten açık bir oturumun içinde çalışıyor ve her çağrıda o oturumun bağlamını yeniden okuyor. Olgular yalnızca yaklaşık 2,5k token tutuyor. luseit'in `docs/cost.md` ölçümüyle tutarlı: orada da ajanın kendi modeli Haiku'dan 30–47 kat pahalı çıkmıştı. Bu sayılar Claude aboneliği olan bir kullanıcı için dolar olarak ödenmez, kullanım limitinden düşer.

### Statik ölçüler

| | lucid-skill | luseit (`1c24ef0`) |
|---|---|---|
| Python satır sayısı (`src/`) | 5.028 | 11.632 |
| Wheel boyutu | 744 KB | 859 KB |
| Temiz kurulum: paket sayısı / boyut | 14 / 19 MB | 21 / 22 MB |
| Doğrudan bağımlılıklar | `pydantic`, `typer` | + `psutil`, `rich`, `starlette`, `uvicorn` (`anthropic` ve `openai` isteğe bağlı) |
| Çalışma şekli | iki komut, sunucu ve hook yok | arka planda sunucu, hook'lar, ayarlar |
| HTML dosyası | 1,98 MB (çizimli; ~1,6 MB'ı `elk`) | aynı sayfa |

Satır sayısındaki fark büyük, ama kurulum boyutundaki fark küçük. Kurulumun çoğunu `pydantic-core` ve derlenmiş sayfa tutuyor.

## İki sayfa

| Skill | luseit anlatıcısı |
|---|---|
| ![skill](measure/skill.png) | ![luseit](measure/luseit.png) |

Kalite açısından elle yapılan kısa bir karşılaştırma:

- **İkisi de doğru ve olgulara bağlı.** Hiçbir öğe atılmadı. İkisi de aynı resmi seçti: sepet, kargo kuralı ve testler arasında bir `graph`. İkisi de aynı iki kapsam dışı değişikliği yakaladı: boş sepete kargo yazılmaması ve eski testlerin ara toplama çevrilmesi.
- **Skill, işi yapanın bildiğini de söylüyor.** Bilerek açık bırakılan soruyu (indirimden sonra tutar 500 TL'nin altına düşerse ne olur) skill açıkça cevapladı: "yine 30 TL kargo öder". Ayrıca kendi verdiği bir kararı da uyarı olarak yazdı: "yuvarlama kuralını ben seçtim". luseit bunu bilemezdi.
- **Bu aynı zamanda bir risk.** Skill'in yazdığı ayrıntılar (örneğin "kuruşa yukarı yuvarlanıyor") olgu metninde yok; ajanın kendi hafızasından geliyor. Doğrulayıcı yalnızca `refs`'in var olan bir olguyu gösterip göstermediğine bakıyor, metnin olguyla uyuşup uyuşmadığına bakmıyor. luseit'te bu açığı kapatan bağımsız iddia kontrolü (`narrator/verify.py`) skill yolunda yok.
- **luseit'te dil hataları var.** Çizimdeki bağlantı etiketleri İngilizce kaldı ("calls", "checks"). Başlıkta dosya adı ve `total()` geçiyor; kod okumayan biri için daha ağır.
- **Skill kendi işini olduğundan iyi göstermedi.** Kendi tercihlerini ayrıca uyarı olarak yazdı. Ama açık bırakılan kuralı `unverified_assumption` olarak işaretlemek yerine bir davranış satırı olarak yazdı. Yani bu kural, kontrol edilmiş bir bilgi gibi görünüyor.

## Bilinen sınırlar

- **Tek bir run ölçüldü.** Ölçüm küçük ve tek; skill yolunun maliyeti oturum ne kadar uzunsa o kadar artar. luseit'in canlı anlatımı da bir run'da genelde birkaç çağrı yapar; burada tek çağrı ölçüldü, bu yüzden luseit tarafı bir alt sınırdır.
- **Diff bugünkü çalışma ağacına göre ölçülüyor (NAR-75 ile daraltıldı).** Ölçümden sonra eklenen `report.own_changes`, run'ın hiçbir adımının yazmadığı dosyaları rapordan çıkarıyor ve bunun için not düşüyor. Böylece run'dan önce kirli ya da izlenmeyen dosyalar ve sonraki run'ların dosyaları artık görünmüyor. İki durum kalıyor. Run'ın yazdığı bir dosyayı başka bir şey de değiştirdiyse, o dosyanın diff'i tamamıyla görünüyor. Shell komutuyla yazılan bir dosya ise son yazılma zamanına göre eşleştiriliyor. Dosya sonradan yeniden yazıldıysa (sonraki bir düzenleme ya da `git switch` ile) rapordan çıkıyor. Rapor işten hemen sonra istenince ikisi de sorun çıkarmıyor.
- **Codex'te denendi (NAR-76), aşağıdaki bölüme bakın.** Codex de çalıştırdığı komutlara `CODEX_THREAD_ID` veriyor; log artık bu kimlikle bulunuyor.
- **Windows'ta exe engeli.** Bu makinede App Control `lucid-skill.exe` shim'ini engelliyor. Skill bu yüzden her zaman `python -m lucid_skill` ile çağırıyor. `uvx --from <repo> python -m lucid_skill` çalışıyor ve derlenmiş sayfa paketle geliyor.
- **Arayüz henüz uyarlanmadı.** Sayfanın kendi metinleri ("luseit", "NEEDS YOU", "READ IT AS") hâlâ İngilizce ve eski adı taşıyor. Bu React tarafının işi ve bu task'ın kapsamı dışında.

## Codex denemesi (NAR-76)

Codex CLI 0.174.0, `codex exec`, `workspace-write` sandbox. Skill `~/.agents/skills/lucid-report/` altına kopyalandı. Demo reponun temiz bir kopyasında (`dccd946`) aynı kargo/indirim görevi verildi, ardından aynı oturumda `$lucid-report` yazıldı.

- **Skill bulundu ve çağrıldı.** `$lucid-report` prompt'u log'da olduğu gibi görünüyor; `pick_run` bu çıplak çağrıyı atlayıp işin run'ını (#1) seçti. Değişen 3 dosya doğru geldi, not yok. Sayfa açıldı; 0 öğe atıldı. Rapor turu 33.8k token tuttu.
- **Yanlış oturum seçildi (düzeltildi).** Codex, onu başlatan terminalin ortamını devralıyor. Claude Code içinden başlatılınca `CLAUDE_CODE_SESSION_ID` de geliyordu ve `facts` Claude Code oturumunu raporladı. Ajan bunu fark edip `--log` ile doğru rollout'u kendisi verdi. Düzeltme: Codex komutlarına `CODEX_THREAD_ID` veriyor (değeri rollout dosya adının sonundaki oturum kimliği, denendi); CLI önce ona, sonra `CLAUDE_CODE_SESSION_ID`'ye bakıyor ve `find_log` bu kimlikle rollout'u buluyor.
- **uv önbelleği sandbox'ta açılamadı.** `workspace-write` sandbox'ı ev klasöründeki uv önbelleğini engelledi (`os error 5`). Ajan `UV_CACHE_DIR`'i geçici klasöre verip devam etti. Bu çözüm SKILL.md'ye yazıldı. PyPI'den `uvx` ile çalışmada da (NAR-77) aynı durum olacak.
- **Ajanın kendi sorunu raporda.** Codex, istenen `pytest` çağrısının App Control'e takıldığını ve `python -m pytest` ile geçtiğini risk satırı olarak yazdı.

## Öneri: aşama 1 skill olmalı mı?

**Evet.** Aşama 1 skill olarak yayınlanmalı, ama iki şartla.

Gerekçeler:
- **İşletme yükü çok daha az.** Sunucu, arka plan süreci, hook ve ayar yok. Kod yarıdan az. Kurulum `uv` ve tek bir skill klasöründen ibaret.
- **Kullanıcı için ek bir model ya da key yok.** Raporu, kullanıcının zaten kullandığı ajan yazıyor.
- **Sayfanın kalitesi luseit'le aynı düzeyde, bazı yerlerde daha iyi.** Ajan kendi aldığı kararları biliyor ve söyleyebiliyor.

Bedeli: Rapor başına maliyet yaklaşık 20 kat daha yüksek, burada $0,12. Kullanıcı bunu bir kez, iş bittiğinde ve kendi isteğiyle ödüyor; canlı izleme yapılmadığı için başka çağrı da yok. Bu yüzden kabul edilebilir.

Şartlar:
1. **Kendi işini anlatan ajanın açığı kapatılmalı.** Metnin olguyla uyuşup uyuşmadığına bakılmıyor. Aşama 2'de, isteğe bağlı ve ucuz bir bağımsız kontrol (luseit'teki `verify` adımının Haiku ile çalışan hali) geri eklenmeli. O zamana kadar SKILL.md'deki "kendi işini olduğundan iyi gösterme" kuralı ve `unverified_assumption` uyarıları tek güvence.
2. **Yayından önce:**
   - Run başında ve sonunda çalışma ağacının anlık görüntüsü alınmalı (diff sınırı).
   - Codex'te bir deneme yapılmalı.
   - Paket PyPI'ye çıkmalı ve SKILL.md'deki komut satırı sabit sürümlü `uvx` çağrısına dönmeli.
   - Arayüzün metinleri ve adı uyarlanmalı.
