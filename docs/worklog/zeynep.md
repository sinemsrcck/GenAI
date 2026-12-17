# Worklog – Zeynep Seray Uğur (Reviewer, Revision, Evaluation)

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
