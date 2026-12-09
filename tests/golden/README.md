# Altın vakalar

Her klasör gerçek bir ajan oturumudur. Örnek repo (`shelf`, küçük bir kitapçı envanteri) her vakada aynı başlangıç commit'inden çıkar.

- `session.jsonl`: Anonimleştirilmiş oturum logu (`scripts/anonymize.py`).
- `repo.bundle`: `git clone repo.bundle` ile açılır. `start` etiketi işlemin başı, `end` etiketi işlemin sonundaki çalışma ağacıdır (ajan commit atmadıysa tek bir "Working tree after the agent session" commit'i). Değişiklik yoksa `start` ile `end` aynıdır.
- `notes.md`: İstem, adımlar, değişen dosyalar, beklenen run sınırları.
- `expected_facts.json`: Olguların kararlı alanları (id, tür, özet, kanıtlar) ve dosya özeti. Elle gözden geçirildikten sonra `python tests/facts_golden.py --update` ile yeniden yazılır.

`tests/test_golden.py` her vakayı adapter'dan geçirir, tool çağrısı sayısını sabitler, anonimleştirmeyi ve bundle'ı denetler.

## Yeni vaka kaydetmek

1. Örnek repoyu OneDrive dışında bir klasöre koy: `git init`, ilk commit, `git tag start`.
2. Ajanı orada çalıştır (`claude -p "..."` ya da `codex exec "..."`).
3. Çalışma ağacını commit'le, `git tag end`, `git bundle create repo.bundle main start end`.
4. `python scripts/anonymize.py <log> tests/golden/<vaka>/session.jsonl --root <repo yolu>`
5. `notes.md` yaz; `tests/test_golden.py` içindeki `CASES` tablosuna tool çağrısı sayısını ekle.

Loglar: Claude Code `~/.claude/projects/<kodlanmış cwd>/<oturum>.jsonl`, Codex `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`.
