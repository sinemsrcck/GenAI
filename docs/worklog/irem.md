## 2026-12-17 – Kök README eklendi
- **Sorun:** Repoda kök `README.md` yoktu; proje özeti, ajan listesi, kurulum ve test çalıştırma adımları hiçbir yerde toplu değildi (Seray'ın bulgusu).
- **Yapılan:**
  - Proje özeti, 6 ajanlı pipeline diyagramı, her ajanın sahibi eklendi (sahiplik `git log --format='%an' -- <path>` ile doğrulandı; `docs/contracts.md`'deki "Zeynep" güncel değilmiş, Reviewer'ın gerçek tek yazarı Seray).
  - Kurulum (venv, `requirements.txt`, `playwright install chromium`, `setup_demo.sh`), `streamlit run app.py`, `pytest -q` bölümleri eklendi.
- **Dosyalar:** `README.md` (yeni)
- **Commit / PR:** 7e2811f / #68 (merge edildi)
- **Test:** `pytest -q` tam suite: 886 passed, 2 skipped, 0 failed.
- **Risk / not:** Yok, salt dokümantasyon değişikliği.
- **Limitation (rapor için):** -

## 2026-12-17 – QA'ya criteria_coverage ipucu eklendi
- **Sorun:** İki kriter yüzeysel olarak birbirine benziyorsa ("boş X alanı hata göstermeli" gibi) QA yanlış alanı test edebiliyordu (kütüphane koşusundaki AC-4 bulgusuyla ilişkilendirildi, ama o koşunun verisi kayıp olduğu için kesin kök neden olarak değil, genel sağlamlaştırma olarak eklendi — Sinem/Zehra onayıyla).
- **Yapılan:**
  - `prompts/qa.txt`'e kural 10: `architecture.design.criteria_coverage` bir kriter için test_id listeliyorsa, QA o kriter için oradan başlamalı (komşu kriterin alanıyla karıştırmamalı).
  - Zehra'nın geri bildirimiyle kural yumuşatıldı: "başlangıç noktası, tavan değil" — coverage eksikse QA yine de gereken diğer test_id'leri kullanabiliyor.
- **Dosyalar:** `prompts/qa.txt`, `tests/test_qa.py`
- **Commit / PR:** e290e1d, 03fc221 / #66 (merge edildi)
- **Test:** `pytest -q` tam suite yeşil (bu PR'ın push'larında birden fazla kez doğrulandı, 879-883 passed aralığında, 2 skipped, 0 failed — ana dalın o anki haline göre sayı değişti, kesin push anı sayısı net değil).
- **Risk / not:** Sonraki StudySpace koşusunda QA'nın coverage'ı doğru kullandığı gözlemlendi (destekleyici, kesin kanıt değil).
- **Limitation (rapor için):** Orijinal kütüphane AC-4 olayının kök nedeni asla kesinleşemedi — o koşunun Requirements/Architecture/QA çıktıları diskte kayıtlı değildi.

## 2026-12-17 – Revision'a başarısız case'in adımları ve hatalı adım indeksi iletildi
- **Sorun:** `testing/runner.py`'nin ürettiği `test_report.errors[]`, Revision'a yalnızca `"step[10] (assert_any_text): ..."` gibi bir mesaj veriyordu; adımların kendisi (test_id, within, equals) hiç gitmiyordu — Revision bir assert'in yanlış anda çalıştığını (örn. düzenleme formu açıkken) fark edemiyordu (Seray'ın "Revision loop design" analizinin 2. maddesi).
- **Yapılan:**
  - `errors[]`'e `"steps"` (case'in tam adım listesi) ve `"failed_step"` (mesajdaki `step[N]`'den regex ile ayrıştırılan indeks) eklendi. `_run_case`'in `(status, message)` dönüş imzası değiştirilmedi (Seray'ın `tests/test_budgets.py`'deki monkeypatch'i bozmamak için).
  - `core/schemas.py`'deki `TestError` (`extra="forbid"`) bu iki alanı tanımıyordu, eklenmesi gerekti; `failed_step` için Zehra'nın isteğiyle `Field(ge=0)` kısıtı eklendi.
  - `docs/contracts.md`'ye yeni alanlar belgelendi.
- **Dosyalar:** `testing/runner.py`, `core/schemas.py`, `docs/contracts.md`, `tests/test_runner.py`, `tests/test_schemas.py`
- **Commit / PR:** 69995f2, e36e910 / #62 (merge edildi)
- **Test:** `pytest -q` tam suite yeşil (push'larda 865-883 passed aralığında, 2 skipped, 0 failed; ana dal o sırada hızla değiştiği için kesin push anı sayısı net değil).
- **Risk / not:** Yeni alanlar `exclude_unset` ile opsiyonel; eski raporlar (bu alanları içermeyen) hâlâ doğrulanıyor.
- **Limitation (rapor için):** Revision hâlâ "test mi hatalı, uygulama mı" ayrımını kendi başına yapamıyor (Seray'ın önerisi C maddesi — kapsam dışı bırakıldı).

## 2026-12-17 – QA, düzenleme formu açıkken display elemanını kontrol etmemeli
- **Sorun:** Gerçek koşuda (library app, F-1:TC-4/AC-4) QA, boş yazarla kaydı reddeden uygulamayı doğru teşhis ettikten sonra, düzenleme formu hâlâ açıkken eski yazar metnini `admin-book-author` üzerinden kontrol etmişti — admin.js düzenleme modunda bu elemanı DOM'dan tamamen kaldırıyor, assertion hiç eşleşmediği için yanlış alarm veriyordu.
- **Yapılan:**
  - `prompts/qa.txt`'e kural 7: açık kalan bir düzenleme formu genelde satırın display elemanlarını DOM'dan kaldırır; kaydedilmediğini doğrulamak için önce formu kapatmak (Cancel/reload) ya da `assert_value` ile input'u kontrol etmek gerekir.
  - `admin.js`'in gerçek davranışını taklit eden regresyon testi eklendi (`TestClosedFormBeforeDisplayAssertion`).
- **Dosyalar:** `prompts/qa.txt`, `tests/test_qa.py`, `tests/test_runner.py`
- **Commit / PR:** 6719f50 / #61 (merge edildi)
- **Test:** `pytest -q` tam suite: 863 passed, 2 skipped, 0 failed.
- **Risk / not:** Yok.
- **Limitation (rapor için):** -

## 2026-12-17 – "within" kendi kendini kapsayamaz
- **Sorun:** Gerçek koşuda `within.test_id`, step'in kendi `test_id`'siyle aynıydı (ör. bir elemanın kendi içinde aranması) — Playwright konteynerin içinde arıyor ama eleman kendisini bulamıyor, 5 saniyelik timeout'lar birikip iki revizyon hakkını da yakıyor, proje F-3/F-4'e hiç geçemiyordu.
- **Yapılan:** `agents/qa.py`'nin `_validate_step`'ine, `within.test_id == test_id` olduğunda üretim anında (gerçek tarayıcı timeout'undan önce) reddeden bir kontrol eklendi; QA'nın mevcut tek-retry mekanizmasına giriyor. `prompts/qa.txt`'e de aynı uyarı eklendi.
- **Dosyalar:** `agents/qa.py`, `prompts/qa.txt`, `tests/test_qa.py`
- **Commit / PR:** 3eab9c9 / #60 (merge edildi)
- **Test:** Bu oturumda tam suite tekrar koşulmadı (önceki oturumda doğrulanmıştı); bu oturumda sadece main'de merge olduğu `git merge-base --is-ancestor` ile teyit edildi.
- **Risk / not:** Yok.
- **Limitation (rapor için):** -
