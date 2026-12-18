## 2026-12-18 – QAAgentError için güvenli alt-kategoriler
- **Sorun:** Sinem'in Athena Library bulgusu: QA Agent F-1'de failed oldu ama `core/orchestrator.py`'deki `_safe_stage_error` şema dışı her hatayı aynı genel "stage_failure" mesajına indiriyor — gerçek sebep (geçersiz JSON mı, bilinmeyen test_id mi, eksik kriter kapsamı mı, self-scoped within mi) loglardan ayırt edilemiyor.
- **Yapılan:** `agents/qa.py`'ye `qa_error_category(exc)` eklendi: mesajı sabit, güvenli bir `(category, detail)` çiftine sınıflandırıyor (self_scoped_within, wrong_page, unknown_test_id, unknown_criterion_id, missing_criterion_coverage, invalid_json, + " step["/"cases[" önekine dayanan invalid_step/invalid_shape yedek kovaları). `detail` her zaman sabit bir cümle, hiçbir zaman exception metninden kurulmuyor — model tarafından üretilmiş hiçbir id/metin sızmıyor.
- **Dosyalar:** `agents/qa.py`, `tests/test_qa.py` (`TestQAErrorCategory`, 9 test)
- **Commit / PR:** 39c31dd / ? (branch `irem/qa-error-categories`, henüz PR açılmadı — `core/orchestrator.py`'ye bağlanması Ceren'in işi)
- **Test:** `pytest -q` tam suite: 1029 passed, 2 skipped, 0 failed.
- **Risk / not:** Yok; bu PR sadece sınıflandırıcıyı ekliyor, orchestrator'a henüz bağlanmadı.
- **Limitation (rapor için):** -

## 2026-12-18 – Demo suite süre bütçesi ölçeklendi
- **Sorun:** Seray'ın bulgusu: `TEST_SUITE_SECONDS_PER_CASE` varsayılan 0 (kapalı), tarayıcı suite bütçesi sabit 120s — kümülatif regresyon case'leri F-3/F-4'e kadar büyüdükçe (ve kural 12 her case'i kendi kaydını yaptığı için yavaşlattığı için) bütçe dolup `core/orchestrator.py`'nin anında `_StopProject("Browser test suite time budget reached.")` atmasına yol açabiliyordu — Seray'ın orchestrator seviyesindeki "tek şey bütün projeyi durduruyor" bulgusunun başka bir boyutu.
- **Yapılan:** `setup_demo.sh` ve `setup_demo.ps1`'e `TEST_SUITE_SECONDS_PER_CASE=10` eklendi, `PROJECT_TIMEOUT_SECONDS=1800`'ün yanına. Kod değişikliği yok, sadece demo ortam değişkeni.
- **Dosyalar:** `setup_demo.sh`, `setup_demo.ps1`
- **Commit / PR:** 2700d9b / ? (branch `irem/demo-suite-time-budget`, merge bekleniyor)
- **Test:** Python kodu değişmedi, test gerektirmiyor.
- **Risk / not:** Yok.
- **Limitation (rapor için):** Bu, Seray'ın "tek şey tüm projeyi durduruyor" bulgusunun ikinci bir örneği — asıl çözüm (feature bazlı/no-progress'te durmama) Ceren'in alanında.

## 2026-12-18 – Disabled kontrollere aksiyon denemek de aynı şekilde timeout'a düşer
- **Sorun:** Kendi kendimi denetlerken (AC-8/gizli link bulgusundan yola çıkarak): `click`/`fill`/`check` gibi aksiyonlar sadece gizli değil, **disabled** elemanlarda da aynı şekilde timeout'a düşüyor (Playwright'ın actionability kontrolü ikisini de bekliyor) — henüz gerçek bir koşuda görülmedi ama gerçek tarayıcıda doğruladım.
- **Yapılan:** `prompts/qa.txt` kural 13 genişletildi: "hidden/removed → assert_hidden/assert_no_text/assert_count 0" ve "disabled → assert_disabled" ayrı ayrı belirtildi.
- **Dosyalar:** `prompts/qa.txt`, `tests/test_qa.py`, `tests/test_runner.py` (`TestActionTimesOutOnHiddenOrDisabled`)
- **Commit / PR:** a09b28f / #91 (merge edildi)
- **Test:** `pytest -q` tam suite: 1012 passed, 2 skipped, 0 failed.
- **Risk / not:** Yok.
- **Limitation (rapor için):** -

## 2026-12-18 – QA, gizli bir elemana tıklayarak erişilemezliğini kanıtlamaya çalışmamalı
- **Sorun:** Gerçek koşuda (Quizora, F-1:TC-8/AC-8) giriş yapılmamışken gizli olan `nav-dashboard-link`'e QA tıklamaya çalışmış, doğru şekilde gizlenmiş olduğu için `step[0] (click) timed out` ile düşmüş — uygulama doğru davranıyor, test yanlış kurgulanmış.
- **Yapılan:** `prompts/qa.txt`'e kural 13 eklendi: erişilemezliği kanıtlamak için asla aksiyon kullanılmaz, direkt `assert_hidden`/`assert_no_text`/`assert_count 0` kullanılır. Gerçek tarayıcıda birebir aynı hata imzasıyla tekrar ürettim.
- **Dosyalar:** `prompts/qa.txt`, `tests/test_qa.py`
- **Commit / PR:** a918a32 / #90 (merge edildi)
- **Test:** `pytest -q` tam suite: 1003 passed, 2 skipped, 0 failed.
- **Risk / not:** Yok.
- **Limitation (rapor için):** -

## 2026-12-18 – Self-scoping "within" kuralı şema seviyesinde de uygulanıyor
- **Sorun:** Kendi alanımı (QA/TestRunner) teslim öncesi baştan taradım. `agents/qa.py._validate_step` zaten `within.test_id == test_id`'yi reddediyordu (daha önceki bir bulgu, gerçek bir koşuda iki revizyon hakkını yakmıştı), ama `core/orchestrator.py` ayrıca `validate_output("test_cases", ...)` ile QA çıktısını şema seviyesinde de doğruluyor — `core/schemas.py`'deki `TestStep` bu kuralı hiç uygulamıyordu. Yani `agents/qa.py`'deki kontrol bir şekilde bozulsa/regresyona uğrasa, ikinci bir savunma katmanı yoktu.
- **Yapılan:** `TestStep`'in mevcut `before`-validator'ına aynı kontrol eklendi (`within.test_id == test_id` reddediliyor), `agents/qa.py` ile aynı hata mesajı mantığı.
- **Dosyalar:** `core/schemas.py`, `tests/test_schemas.py`
- **Commit / PR:** ee5af70 / ? (branch `irem/schema-reject-self-scoped-within`, henüz PR açılmadı — `core/schemas.py` Zehra'nın dosyası, onayını bekliyorum)
- **Test:** `pytest -q` tam suite: 944 passed, 2 skipped, 0 failed.
- **Risk / not:** Yok, sadece ek bir doğrulama katmanı; var olan davranışı değiştirmiyor.
- **Limitation (rapor için):** -

## 2026-12-18 – QA, görünürlük yerine gerçek içeriği kontrol etmeli
- **Sorun:** Gerçek koşuda (Quizora) F-1:TC-2 (AC-2) ve F-1:TC-6 (AC-6), hoş geldin başlığının kişiselleştirilmiş metni ("alex" / "Alex Smith") gerçekten gösterip göstermediğini hiç kontrol etmiyordu — sadece `assert_visible welcome-header` ve input'un kendi `assert_value`'su vardı. Fatma'nın bulgusu: başlık yanlış/eski bir metin gösterse bile bu testler geçerdi.
- **Yapılan:**
  - `prompts/qa.txt`'nin kural 6'sına yeni bir madde eklendi: bir değer sayfada başka, özet niteliğinde bir yerde de (başlık, profil kartı, dashboard kutusu) gösteriliyorsa, orada da gerçek içerik assertion'ı (`assert_text`/`assert_any_text`/`assert_value`) gerekir — `assert_visible` yeterli değildir; kriter birden fazla yer adlandırıyorsa hepsinde kontrol şart.
  - Gerçek tarayıcıda bağımsız doğruladım: "Welcome back!" gibi kişiselleştirilmemiş ama görünür bir metin yazan kasıtlı buggy bir sayfa kurdum — `assert_visible`-only case geçti (bug'ı yakalamadı), `assert_any_text` ile içerik kontrolü doğru şekilde düştü.
- **Dosyalar:** `prompts/qa.txt`, `tests/test_qa.py`
- **Commit / PR:** 30dc852 / #78 (merge edildi)
- **Test:** `pytest -q` tam suite: 942 passed, 2 skipped, 0 failed.
- **Risk / not:** Yok, sadece prompt metni.
- **Limitation (rapor için):** Quizora'nın bu spesifik koşusunu geriye dönük düzeltmiyor; AC-2'deki asıl eksiklik model uyumu (mevcut kural 6'ya zaten tam uymamış), yeni madde gelecekteki koşularda daha net bir hatırlatma.

## 2026-12-18 – QA'ya case'lerin oturum paylaşmadığı hatırlatıldı
- **Sorun:** Gerçek koşuda (Quizora) F-2'nin 4 case'i de ilk adımda doğrudan `start-quiz-btn`'e tıklıyordu — bu buton sadece giriş yapılmış dashboard'da var, ama F-1'in kayıt/giriş case'i ayrı bir browser context'inde çalıştığı için F-2'ye hiç taşınmıyor. Hepsi step[0]'da timeout aldı, 2 revizyon hakkı da boşa gitti, F-3 hiç başlamadı.
- **Yapılan:**
  - `prompts/qa.txt`'e kural 12 eklendi: her case kendi oturumunu (kayıt/giriş, gereken veri) kendi adımlarıyla kurmalı, başka bir case'in (hatta önceki bir feature'ın) bunu yaptığını varsaymamalı.
  - `testing/runner.py`'nin kendi docstring'i zaten "each case runs in its own fresh browser context" diyordu, ama bu bilgi QA'nın okuduğu prompt'ta hiç yoktu — kök neden buydu.
  - Kendi `TestRunner`'ımla bağımsız tekrar ürettim: F-1 benzeri bir case geçiyor, F-2 benzeri "oturumu varsayan" bir case gerçek hatayla (`step[0] (click) timed out`) birebir aynı şekilde düşüyor, kendi kaydını yapan versiyon geçiyor.
- **Dosyalar:** `prompts/qa.txt`, `tests/test_qa.py`
- **Commit / PR:** ead8b7c / #76 (merge edildi)
- **Test:** `pytest -q` tam suite: 941 passed, 2 skipped, 0 failed.
- **Risk / not:** Yok, sadece prompt metni.
- **Limitation (rapor için):** Bu kural gelecekteki QA üretimini iyileştirir; Quizora'nın bu spesifik koşusunu geriye dönük düzeltmiyor (yeni ücretli koşu yapılmadı).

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
