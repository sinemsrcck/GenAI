# Worklog – Zeynep Seray Uğur (Reviewer, Revision, Evaluation)

## 2026-12-18 – Feature bazlı koşu sonuçlarını rapora hazırlama
- **Sorun:** evaluation/ yalnızca compare.py'nin kendi koştuğu single/multi deneyini okuyordu. Streamlit'ten koşulan Quizora/Library gibi feature bazlı koşuların final_result.json'unu (feature testleri, regression, revision, süre) okuyan bir araç yoktu; sonuçlar elle özetleniyordu.
- **Yapılan:** `evaluation/feature_runs.py` eklendi. Bir ya da birden çok final_result.json okuyup `evaluation/feature_results.csv` (koşu x feature satırı) ve `evaluation/charts/feature_summary.md` (koşu başına rapora yapıştırılacak tablo) yazıyor. Manager'ın planlayıp koşunun ulaşamadığı feature "not run" görünüyor; durma nedeni koşunun kendi logundan alınıyor. `--append` ile eski koşular korunuyor, aynı etiket yeniden verilirse yerine yazılıyor. #94 sonrası ertelenen testler (`deferred_tests`) "Deferred" sütununda gösteriliyor.
- **Dosyalar:** evaluation/feature_runs.py, tests/test_feature_runs.py
- **Commit / PR:** d5a212b, 31ffbd7 / #84
- **Test:** tests/test_feature_runs.py: 8 passed (Deferred dahil); ilk sürümde tam suite 962 passed, 2 skipped.
- **Risk / not:** Mevcut evaluation dosyalarına dokunulmadı. Gerçek bir feature koşusunun JSON'uyla henüz denenmedi (makinede yok); testler son Quizora koşusunun şekliyle yazıldı.
- **Limitation (rapor için):** Feature sonuçları için PNG grafik yok, yalnızca CSV ve markdown tablo.
## 2026-12-18 – Revision: silinen CSS kurallarını ve kaybolan isimleri yakala
- **Sorun:** Revision bir dosyayı yeniden yazarken yalnızca silinen data-testid'yi, kırık linki ve tanımsız id aramasını kontrol ediyordu. Hâlâ kullanılan sınıfların CSS kurallarını, custom property'leri, element id'lerini ya da fonksiyonları silerse bulgu çıkmıyor, retry de istenmiyordu. Developer'da bu kontroller vardı (`_preservation_findings`).
- **Yapılan:** `agents/build_plan.py` içindeki plan gerektirmeyen koruma kontrolleri `lost_name_findings` adıyla ayrı fonksiyona alındı; Developer davranışı aynı. `check_revision` bunu da çağırıyor: kullanılan sınıfın kuralı, kullanılan custom property, script'in aradığı id, başka dosyanın çağırdığı fonksiyon silinirse ya da dosya %60'tan kısaya düşerse zorunlu olmayan bulgu çıkıyor; Revision bir kez daha soruyor, en az bulgulu sürüm seçiliyor.
- **Dosyalar:** agents/build_plan.py, agents/revision.py, tests/test_revision.py
- **Commit / PR:** henüz commit edilmedi (dal: zeynep/revision-style-preservation)
- **Test:** tests/test_revision.py + test_developer*.py: 131 passed (4 yeni test). Tam suite (main 602b30c, #87 dahil): 1006 passed, 2 skipped.
- **Risk / not:** Bulgular zorunlu değil, Revision'ı hiçbir zaman düşürmez; en kötü durumda bir ek LLM çağrısı. Sinem'in Quizora koşusunda (final_result 4) Revision feature build'lerde style.css'i hedeflemiyordu (review yok, test hataları HTML+JS gösteriyor); eksik kurallar büyük olasılıkla Developer'dan geliyordu; Sinem bunu #87 ile Developer tarafında çözdü (eksik kural tespiti), bu değişiklik onu tamamlıyor (var olan kuralın korunması).
- **Limitation (rapor için):** Kullanılan ama hiç stillenmemiş yeni sınıflar için zorunlu kontrol yok; yalnızca daha önce var olan kuralın silinmesi yakalanıyor.

## 2026-12-18 – Revision: eksik test ön koşulunu uygulama hatasından ayır
- **Sorun:** Quizora koşusunda F-2'nin 4 testi kayıt/giriş yapmadan Start Quiz'e bastı; dashboard gizli olduğu için hepsi ilk adımda timeout aldı. Revision bunu uygulama hatası sandı, iki hakkı boşa harcadı (bir önceki koşuda da F-1'in 3 testini bozmuştu).
- **Yapılan:** `setup_gap_hint` eklendi: başarısız adım timeout ise, öncesinde sayfayı değiştiren adım (click/fill/select/check/uncheck/press/hover) yoksa ve o data-testid uygulamada varsa, FAILING TEST STEPS'te adımın altına "note: possible missing test setup" notu yazılıyor. Prompt'un 13. kuralına ek: her case boş localStorage ile yeni tarayıcıda başlar; kayıt/giriş/veri adımını atlayan test eksik kurulumludur, gizli ekranı göstermek, girişi atlamak ya da veri eklemek için uygulama değiştirilmez.
- **Dosyalar:** agents/revision.py, prompts/revision.txt, tests/test_revision.py
- **Commit / PR:** henüz commit edilmedi (dal: zeynep/revision-precondition-triage)
- **Test:** tests/test_revision.py: 47 passed (7 yeni test). Tam suite: 955 passed, 2 skipped.
- **Risk / not:** Kod değiştirilmiyor, yalnızca prompt'a not ve kural ekleniyor; hedef dosya seçimi, orchestrator ve revision_policy aynı. Gereksinim "bu öğe sayfa açılınca görünür" diyorsa model yine düzeltebilir. Gerçek LLM ile canlı koşuda denenmedi.
- **Limitation (rapor için):** Revision eksik kurulumlu testi düzeltemez (QA'ya geri göndermiyor); yalnızca uygulamayı bozmamak için temkinli davranır, asıl çözüm İrem'in QA kuralı.

## 2026-12-18 – Test raporuna JS/konsol hataları
- **Sorun:** Runner, sayfadaki yakalanmamış JS hatalarını ve `console.error` çıktısını hiç dinlemiyordu. Revision sadece "hangi assertion düştü"yü görüyor, sayfanın neden bozulduğunu (ör. `x is not defined`) göremiyordu.
- **Yapılan:** `testing/runner.py` her case'te `pageerror` ve `console` (sadece error) olaylarını topluyor. Başarısız case'in `errors[]` kaydına `console_errors` ekleniyor (en çok 5, her biri ≤300 karakter, tekrarsız; hata yoksa alan yok). JS hatası tek başına case'i düşürmüyor. `TestError` şemasına opsiyonel `console_errors` eklendi, `docs/contracts.md` güncellendi. Revision test raporunu JSON olarak gördüğü için alan prompta kendiliğinden giriyor.
- **Dosyalar:** testing/runner.py, core/schemas.py, docs/contracts.md, tests/test_runner.py
- **Commit / PR:** henüz commit edilmedi (dal: deneme)
- **Test:** tests/test_runner.py içinde 4 yeni test (değişiklik olmadan 2'si failed). Tam suite bulut kopyasında (main 8692a80 + bu değişiklik): 891 passed, 2 skipped; deneme'deki Revision değişiklikleriyle birlikte: 896 passed, 2 skipped.
- **Risk / not:** Plana göre İrem'in işiydi; runner/şema onun alanı, PR'da İrem'e haber verilmeli. Dış istekler runner tarafından engellendiği için bunların "Failed to load resource" hataları da listeye girebilir.
- **Limitation (rapor için):** JS hatası olan ama testleri geçen case'ler raporlanmıyor; hata sadece başarısız case'e bağlı gösteriliyor.

## 2026-12-18 – Revision: hatalı test için çalışan işlevi bozma riskini azalt
- **Sorun:** Revision, başarısız testin adımlarını sadece JSON içinde indeks olarak görüyordu ve hangi testlerin zaten geçtiğini bilmiyordu. Hatalı bir test (ör. şık seçmeden skor kontrol eden test) yüzünden çalışan kodu bozabiliyordu.
- **Yapılan:** Prompta "FAILING TEST STEPS" bölümü eklendi: başarısız case'in adımları tek tek yazılıyor, başarısız adım ">> FAILED" ile işaretleniyor. "PASSING TESTS" bölümüyle zaten geçen davranışlar listeleniyor. İki yeni kural: geçen davranışı bozma; test gereksinimlerle çelişiyor ya da kurmadığı durumu kontrol ediyorsa uygulamayı ona göre değiştirme, başka düzeltme yoksa NO CHANGE de.
- **Dosyalar:** agents/revision.py, prompts/revision.txt, tests/test_revision.py
- **Commit / PR:** henüz commit edilmedi (dal: deneme)
- **Test:** Tam test paketi bulut kopyasında: 892 passed, 2 skipped (tests/test_revision.py: 40 passed, 5 yeni test).
- **Risk / not:** Sadece Revision prompt'u ve prompt'a giren metin değişti. Orchestrator, politika ve no_progress dokunulmadı. Gerçek LLM ile canlı koşuda denenmedi; prompt kuralının etkisi canlı koşuda görülecek.
- **Limitation (rapor için):** Hatalı testi gerçekten düzeltmek (QA'ya geri göndermek) yapılmadı; Revision hatalı teste karşı yalnızca temkinli davranıyor.

## 2026-12-18 – Ekip worklog düzeni
- **Sorun:** Ekip üyelerinin yaptıkları işler rapor için tek bir yerde toplanmıyordu.
- **Yapılan:** Kişi başına `docs/worklog/<isim>.md` düzeni kuruldu. AI asistanlarının her değişiklikten sonra kendiliğinden worklog kaydı eklemesi için `AGENTS.md` yazıldı; `GEMINI.md`, `.github/copilot-instructions.md` ve `.cursor/rules/worklog.mdc` da aynı kurala yönlendiriyor.
- **Dosyalar:** AGENTS.md, GEMINI.md, .github/copilot-instructions.md, .cursor/rules/worklog.mdc, docs/worklog/zeynep.md
- **Commit / PR:** henüz commit edilmedi
- **Test:** Kod değişikliği yok; testler çalıştırılmadı.
- **Risk / not:** Uygulama koduna dokunulmadı. CLAUDE.md bilerek repoya eklenmedi (Zehra'nın kendi git dışı CLAUDE.md'si ile çakışır).
- **Limitation (rapor için):** -

## 2026-12-17 – Final deney sonuçları, rapor ve sunum
- **Sorun:** Repodaki rapor, grafik ve CSV hâlâ Groq pilotuna (7/9 vs 2/9) aitti, final Gemini sonuçlarıyla çelişiyordu.
- **Yapılan:** `results.csv` ve grafikler final sonuçlarla güncellendi (multi-agent 6/9, single-agent 3/9). `report_evaluation.md` final hale getirildi (Library vaka çalışması ve yapısal limitation'lar eklendi), eski `slides_9_10.pptx` kaldırıldı. Deney slaytları ve değerlendirme özeti güncellendi. `docs/demo_checklist.md` eklendi, `setup_demo.*` içine proje süre bütçesi eklendi.
- **Dosyalar:** evaluation/results.csv, evaluation/charts/*, docs/zeynep/*, docs/demo_checklist.md, setup_demo.sh, setup_demo.ps1
- **Commit / PR:** e39d9ec, c416217, 12a8c34, ffea6bd, fbf1910, ad97bfc / doğrudan main
- **Test:** Kod değişikliği yok (sadece doküman ve veri); testler çalıştırılmadı.
- **Risk / not:** -
- **Limitation (rapor için):** Deney 3 görev × 3 koşu ile küçük bir örneklem; LLM çıktıları deterministik değil (temperature ayarlanmıyor).

## 2026-12-17 – Revision: ilerleme yoksa dur, JS dosyalarını da düzelt
- **Sorun:** Revision, sadece test raporundaki HTML sayfalarını hedefliyordu, davranışın asıl yeri olan JS dosyalarına dokunmuyordu. Hiçbir şey değiştirmeyen ya da aynı hatayı tekrarlayan revizyonlar da revizyon hakkını boşuna tüketiyordu.
- **Yapılan:** `revision_targets`, başarısız sayfaların yüklediği JS dosyalarını da hedefe ekliyor. `revision_policy.no_progress_reason` eklendi (dosya değişmediyse ya da aynı testler aynı mesajla başarısızsa durur). Orchestrator bu durumda "Revision made no progress." ile projeyi durduruyor.
- **Dosyalar:** agents/revision.py, core/revision_policy.py, core/orchestrator.py, tests/test_revision.py, tests/test_revision_policy.py, tests/test_orchestrator.py
- **Commit / PR:** c3b3840 / doğrudan main
- **Test:** Tüm test paketi origin/main 2a5f8d5 üzerinde (bu değişikliği içeriyor) 886 passed.
- **Risk / not:** Orchestrator'a küçük bir dokunuş var (Ceren'in alanı).
- **Limitation (rapor için):** Revision test senaryolarını düzeltemiyor; hatalı bir QA testi revizyon hakkı harcıyor. Revizyon bütçesi (2) feature başına değil, proje başına.

## 2026-12-15 – Final deney koşusu (Gemini) dokümanlara
- **Sorun:** Değerlendirme özeti ve slaytlar pilot sonuçlarını gösteriyordu.
- **Yapılan:** gemini-3.6-flash ile yapılan final koşuların (commit 648cd4d) sonuçları değerlendirme özetine ve deney slaytlarına işlendi.
- **Dosyalar:** docs/zeynep/Zeynep_Evaluation_Summary.docx, docs/zeynep/Zeynep_Experiment_Slides.pptx
- **Commit / PR:** ae8d1d9, 57d580d / doğrudan main
- **Test:** Kod değişikliği yok; testler çalıştırılmadı.
- **Risk / not:** -
- **Limitation (rapor için):** Tüm multi-agent başarısızlıkları Manager LLM hatası, tüm single-agent başarısızlıkları ise geçersiz JSON.

## 2026-12-13 – Dosya bazlı Revision ve Reviewer, süre bütçeleri
- **Sorun:** Revision ve Reviewer tüm uygulamayı tek seferde ele alıyordu, bu da büyük sitelerde kesilmeye ve hedefsiz düzeltmelere yol açıyordu. Süre limitleri de kodun içine sabit yazılmıştı.
- **Yapılan:** Revision artık `revision_targets` listesindeki her dosyayı ayrı ayrı yeniden yazıyor. Reviewer dosya bazlı çalışıyor ve `issues[].paths` alanını dolduruyor; dosyalar arası statik kontroller eklendi. `core/budgets.py` ile PROJECT_TIMEOUT_SECONDS, TEST_SUITE_TIMEOUT_SECONDS, TEST_SUITE_SECONDS_PER_CASE ve TEST_STEP_TIMEOUT_MS ortam değişkenleri eklendi.
- **Dosyalar:** agents/revision.py, agents/reviewer.py, prompts/revision.txt, prompts/reviewer.txt, core/budgets.py, core/schemas.py, core/orchestrator.py, testing/runner.py, docs/contracts.md, ilgili testler
- **Commit / PR:** 32ba473 / doğrudan main
- **Test:** Bulut kopyasında tarayıcı gerektirmeyen testler geçti; sayı ?
- **Risk / not:** -
- **Limitation (rapor için):** Reviewer sadece son feature'da çalışıyor.

## 2026-12-11 – Streamlit arayüzü (daylight tema)
- **Sorun:** Demo arayüzü sadeydi, ajan durumları okunaklı değildi.
- **Yapılan:** Yeni tema, bileşenler ve sayfa düzeni.
- **Dosyalar:** app.py, ui/theme.py, ui/components.py, .streamlit/config.toml
- **Commit / PR:** 82606ec / #33
- **Test:** ?
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-07 / 12-09 – Pilot deney ve acceptance test düzeltmeleri
- **Sorun:** Deney Groq'ta 403 ve 429 hataları alıyordu; acceptance testlerinde tutarsız sonuç veren bir runner kontrolü vardı.
- **Yapılan:** `core/llm.py` içine User-Agent, isteğe bağlı JSON modu ve 429 bekleme süresi eklendi. Pilot sonuçları, grafikler ve rapor taslağı hazırlandı. Tutarsız 500 ms runner kontrolü kaldırıldı. Değerlendirme özeti ve slaytlar eklendi.
- **Dosyalar:** core/llm.py, evaluation/*, docs/zeynep/*, evaluation/acceptance/*
- **Commit / PR:** 5753f0d / #24, bfcb926 / #25, eabb161 / doğrudan main
- **Test:** ?
- **Risk / not:** Pilot sonuçları (Groq) final sonuçlarla değiştirildi.
- **Limitation (rapor için):** -

## 2026-12-03 – Reviewer ajanı, acceptance testleri ve deney altyapısı
- **Sorun:** Projede kod inceleme ajanı ve single-agent ile multi-agent'ı karşılaştıracak bir değerlendirme düzeni yoktu.
- **Yapılan:** Şemaya uygun `review_report` üreten Reviewer ajanı. Üç deney görevi için bağımsız acceptance testleri. Single-agent baseline, deney çalıştırıcısı, grafikler, entegrasyon testi ve rapor/slayt taslağı.
- **Dosyalar:** agents/reviewer.py, prompts/reviewer.txt, evaluation/*, tests/test_reviewer.py, tests/test_acceptance.py
- **Commit / PR:** 6499922 / #7, c055b00 / #8, 82dde89, 17a88b7, 738489a
- **Test:** ?
- **Risk / not:** -
- **Limitation (rapor için):** -
