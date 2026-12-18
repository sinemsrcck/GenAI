## 2026-12-18 – QA aşamasında güvenli hata kategorileri
- **Sorun:** Athena Library F1'de QA başarısız olduktan sonra genel hata mesajı teşhisi engelledi.
- **Yapılan:** PR #95'teki QA kategorileri execution log ve callback'e bağlandı. Exception zincirindeki LLM ve şema hata kategorileri önceliğini koruyor.
- **Dosyalar:** `core/orchestrator.py`, `tests/test_orchestrator.py`, `docs/orchestration.md`, `docs/worklog/ceren.md`.
- **Commit / PR:** Henüz commit edilmedi.
- **Test:** Odaklı koşuda 277 test ve 31 alt test geçti. `STREAMLIT_GLOBAL_DEVELOPMENT_MODE=false` ile tam pakette 1046 test ve 290 alt test geçti, 2 test atlandı.
- **Risk / not:** Kategori teşhise yardımcı olur. QA başarısızlığında akış Runner başlamadan durur.
- **Limitation (rapor için):** Athena Library canlı LLM ile yeniden çalıştırılmadı.

## 2026-12-18 – Ara feature no-progress sonrasında final doğrulama
- **Sorun:** Quizora F1'de çözülemeyen bir test nedeniyle durdu ve kalan feature'lar ile final Reviewer çalışmadı.
- **Yapılan:** Ara feature'da no-progress doğrulanırsa çözülemeyen testler kimlikleri ve nedenle kaydedilir. Sonraki ara koşular bu testleri çalıştırmaz. Final koşusu orijinal test listesinin tamamını çalıştırır ve Reviewer onayı ister.
- **Dosyalar:** `core/orchestrator.py`, `tests/test_orchestrator.py`, `docs/orchestration.md`, `docs/worklog/ceren.md`.
- **Commit / PR:** Henüz commit edilmedi.
- **Test:** 209 odaklı test geçti. `STREAMLIT_GLOBAL_DEVELOPMENT_MODE=false` ile tam pakette 1017 test ve 263 alt test geçti, 2 test atlandı.
- **Risk / not:** Ertelenen bir test gerçek uygulama hatasını gösterebilir. Hata finalde sürerse proje başarıyla tamamlanmaz.
- **Limitation (rapor için):** Quizora canlı LLM ile yeniden çalıştırılmadı.

## 2026-12-18 – Final Reviewer için ek revizyon
- **Sorun:** Quizora'da iki normal revizyon kullanıldıktan sonra tüm kümülatif testler geçse de final Reviewer bulgusu açık kaldı.
- **Yapılan:** Feature akışının final aşamasında tüm testler geçtiğinde Reviewer için üçüncü revizyon hakkı eklendi. Ek revizyon log ve callback üzerinden bildirilir, ardından kümülatif testler ve Reviewer yeniden çalışır.
- **Dosyalar:** `core/orchestrator.py`, `tests/test_orchestrator.py`, `docs/orchestration.md`, `docs/worklog/ceren.md`.
- **Commit / PR:** Henüz commit edilmedi.
- **Test:** Odaklı koşuda 184 geçti. `STREAMLIT_GLOBAL_DEVELOPMENT_MODE=false` ile tam koşuda 977 test ve 233 alt test geçti, 2 test atlandı.
- **Risk / not:** Üçüncü revizyon ve yeniden doğrulama kalan global süreyi kullanır. Deadline ve no-progress kontrolleri uygulanmaya devam eder.
- **Limitation (rapor için):** Quizora canlı LLM ile yeniden çalıştırılmadı.

# Ceren — Orkestratör, LLM Client ve Manager worklog

GitHub: Ceren999. Aşağıdaki tarih ve commit'ler PR açılış tarihlerini ve PR'ın son commit'ini gösterir. Test sonuçları ilgili PR'ın kendi doğrulama koşusuna aittir; güncel main için yeni bir test koşusu değildir. Tüm belirtilen PR'ların main'e merge edildiği doğrulandı.

## 2026-12-18 – Birleşik rapor ve sunumun güncellenmesi
- **Sorun:** Teslim belgelerinin son entegrasyon değişikliklerini yansıtması gerekiyordu.
- **Yapılan:** Birleşik rapor ve 12 slaytlık sunum, incelenen main `b48f72c` üzerinden güncellendi; geçmiş deneyler ile son değişiklikler ayrıştırıldı. Raporun kişisel ve tekrarlayan editoryal notları temizlendi.
- **Dosyalar:** Repo dışında birleşik Word raporu ve sunum; kaynak kodda değişiklik yok.
- **Commit / PR:** Repo dışı belge çalışması; commit edilmedi.
- **Test:** Belge düzeni ve kaynak tutarlılığı kontrol edildi; yeni pytest veya ücretli LLM koşusu yapılmadı.
- **Risk / not:** #83 sonradan main'e girdi; Sinem'in son canlı koşusu ve Seray'ın değerlendirme sonuçları geldiğinde teslim belgeleri güncellenmeli. #72'deki 120 saniye timeout değişikliği Zehra tarafından yapıldı.
- **Limitation (rapor için):** Son canlı koşu sonuçları bu çalışma sırasında henüz mevcut değildi.

## 2026-12-17 – Feature bazlı ölçümler
- **Sorun:** Artımlı üretimde her feature için sonuç ve süre ayrı izlenemiyordu.
- **Yapılan:** `FinalResult.reports.feature_metrics` ve callback'e feature kimliği, başlığı ve monotonic elapsed_seconds eklendi. Son Runner raporundan yeni feature ve regresyon test sayıları ayrıldı; rapor yoksa null kullanıldı. Mevcut retry, revision ve proje bütçesi korundu.
- **Dosyalar:** `core/orchestrator.py`, `tests/test_orchestrator.py`.
- **Commit / PR:** `fd051c0` / [#64](https://github.com/sinemsrcck/GenAI/pull/64).
- **Test:** 18 odaklı test; tam paket 882 passed, 2 skipped, 210 subtests. Canlı API çağrısı yapılmadı.
- **Risk / not:** Süre feature içindeki revizyonları da kapsar; ölçüm proje toplam süresiyle aynı değildir.
- **Limitation (rapor için):** Retry ve fallback çağrıları dahil güvenilir provider usage toplama gerektirdiğinden feature bazlı token takibi ertelendi.

## 2026-12-16 – HTTP 503 beklemelerinin uzatılması
- **Sorun:** Geçici servis yoğunluğu kısa beklemelerde giderilemeyebiliyordu.
- **Yapılan:** 503 retry beklemeleri 30/45/60 saniyeye çıkarıldı, sonraki beklemeler 60 saniye ile sınırlandı. Retry-After, pacing, deadline ve tek seferlik fallback davranışları korundu.
- **Dosyalar:** `core/llm.py`, `docs/orchestration.md`, `tests/test_llm.py`, `tests/test_orchestrator.py`.
- **Commit / PR:** `308b8f5` / [#59](https://github.com/sinemsrcck/GenAI/pull/59).
- **Test:** 138 odaklı test; 845 passed, 2 skipped, 210 subtests. Canlı API çağrısı yapılmadı.
- **Risk / not:** Varsayılan iki retry 30 ve 45 saniye bekler; 75 saniyelik toplam bekleme fallback için kalan proje süresini azaltabilir.
- **Limitation (rapor için):** Provider yoğunluğu ve kota problemleri tamamen ortadan kalkmaz.

## 2026-12-16 – İlk HTTP 503 retry iyileştirmesi
- **Sorun:** Gemini 503 hatalarında önceki kısa retry aralıkları yetersizdi.
- **Yapılan:** 503 beklemeleri 5/15/30 saniye olarak değiştirildi; daha uzun geçerli Retry-After, pacing, deadline ve fallback korundu. Demo için Gemini/Groq ayarları belgelendi.
- **Dosyalar:** `core/llm.py`, `docs/orchestration.md`, `tests/test_llm.py`, `tests/test_orchestrator.py`.
- **Commit / PR:** `52a3780` / [#58](https://github.com/sinemsrcck/GenAI/pull/58).
- **Test:** 136 odaklı test; 843 passed, 2 skipped, 210 subtests. Canlı API çağrısı yapılmadı.
- **Risk / not:** Bu ara sürümdeki süreler daha sonra #59 ile değiştirildi.
- **Limitation (rapor için):** Gerçek provider çağrısı ile doğrulanmadı.

## 2026-12-15 – Manager feature gruplama dokümantasyonu
- **Sorun:** Orkestrasyon dokümanı eski Manager davranışını anlatıyordu.
- **Yapılan:** Manager'ın küçük uygulamalarda boş feature listesi ve daha büyük uygulamalarda 2–4 feature üretmesi dokümana işlendi. Gereksiz feature bölmenin maliyeti korundu.
- **Dosyalar:** `docs/orchestration.md`.
- **Commit / PR:** `fbfc013` / [#55](https://github.com/sinemsrcck/GenAI/pull/55).
- **Test:** #53 ile ifade uyumu ve git diff --check doğrulandı; kaynak kod değişmedi.
- **Risk / not:** Manager aktivasyonu Zehra'nın #53 PR'ına bağlıydı.
- **Limitation (rapor için):** -

## 2026-12-14 – Feature QA kapsamının düzeltilmesi
- **Sorun:** Aynı sayfayı kullanan sonraki feature'ların test ID'leri ilk feature'ın QA bağlamına erken giriyordu.
- **Yapılan:** `criteria_coverage` üzerinden aktif kriterlere ve ortak hedeflere göre QA kapsamı filtrelendi. Önceki testler regresyonda korundu; mevcut hedef eksikse Revision çalışmaya devam eder.
- **Dosyalar:** `core/orchestrator.py`, `docs/orchestration.md`, `tests/test_orchestrator.py`.
- **Commit / PR:** `7656d15` / [#52](https://github.com/sinemsrcck/GenAI/pull/52).
- **Test:** 121 odaklı test, 17 subtests; tam paket 816 passed, 2 skipped, 208 subtests. Mock LLM ve gerçek Chromium kullanıldı.
- **Risk / not:** Eşleme eksikse mevcut sayfa kapsamı davranışı korunur.
- **Limitation (rapor için):** Canlı LLM koşusu ile doğrulanmadı.

## 2026-12-13 – Artımlı feature üretimi ve kümülatif regresyon
- **Sorun:** Önceki tek geçişli üretim daha büyük uygulamalarda karmaşık bağlam ve eksik işlev riski oluşturuyordu.
- **Yapılan:** Manager/Architect birer kez; Developer her feature için önceki doğrulanmış dosyalarla çalışacak şekilde orkestrasyon bağlandı. QA yeni kriterleri üretir, Runner önceki testleri tekrar çalıştırır. Reviewer son turda çalışır; iki revizyon ve global deadline ortak kalır. Legacy iki parametreli Developer akışı korundu.
- **Dosyalar:** `core/orchestrator.py`, `docs/orchestration.md`, `tests/test_llm.py`, `tests/test_orchestrator.py`.
- **Commit / PR:** `7cc0ef9` / [#50](https://github.com/sinemsrcck/GenAI/pull/50).
- **Test:** #49 ile geçici birleşimde 793 passed, 2 skipped, 202 subtests; odaklı paket 195 passed, 67 subtests. Gerçek Developer + mock transport ile 2 feature, 6 dosya, 5/5 tarayıcı kontrolü ve ZIP doğrulandı.
- **Risk / not:** Sinem'in #49 Developer arayüzüyle entegrasyon ve Zehra'nın Manager aktivasyonu ile uyum gözetildi.
- **Limitation (rapor için):** Feature başına ayrı revizyon bütçesi veya başarısız QA testinin yeniden üretilmesi uygulanmadı.

## 2026-12-13 – Opsiyonel LLM fallback ve ortak feature doğrulama
- **Sorun:** Birincil sağlayıcı geçici hatalarda kullanılamaz olduğunda proje başarısız olabiliyordu; feature doğrulamasının ortak sözleşmeyle uyumu gerekiyordu.
- **Yapılan:** 429/503/timeout retry hakları tükenince ve bütçe yeterliyse opsiyonel yedek sağlayıcıya tek çağrı eklendi. Ortak Requirements validator'ı bağlandı ve eski akış korundu.
- **Dosyalar:** `.env.example`, `core/llm.py`, `core/orchestrator.py`, `docs/orchestration.md`, `tests/test_llm.py`, `tests/test_orchestrator.py`.
- **Commit / PR:** `63ea047` / [#48](https://github.com/sinemsrcck/GenAI/pull/48).
- **Test:** 112 odaklı mock test; tam paket 748 passed, 2 skipped, 175 subtests. Canlı API olmadan doğrulandı.
- **Risk / not:** Fallback varsayılan kapalıdır; kalıcı hata veya truncation için devreye girmez. Yedek de başarısızsa birincil hata korunur.
- **Limitation (rapor için):** Fallback'in gerçek sağlayıcı koşusundaki performansı ölçülmedi.

## 2026-12-13 – LLM ve orkestrasyon dayanıklılığı
- **Sorun:** Ham dosya üretiminde JSON modu, kesilmiş yanıtlar ve browser vaka hatalarının yanlış sınıflandırılması güvenilirliği azaltıyordu.
- **Yapılan:** Bağlam bazlı text_mode, typed truncation hatası, 413 için retry yapmama ve yapılandırılabilir istek aralığı eklendi. Browser vaka hataları Revision'a iletilirken runner altyapı hataları fatal kaldı. Feature sırası ve kriter eşlemesi için doğrulama hazırlandı.
- **Dosyalar:** `.env.example`, `core/llm.py`, `core/orchestrator.py`, `docs/orchestration.md`, `tests/test_llm.py`, `tests/test_orchestrator.py`.
- **Commit / PR:** `579e254` / [#41](https://github.com/sinemsrcck/GenAI/pull/41).
- **Test:** 183 passed, 2 skipped, 82 subtests odaklı; tam paket 610 passed, 2 skipped, 3 setup errors, 152 subtests. Üç Streamlit layout kontrolü geliştirme modu kapatılarak ayrı çalıştırıldığında geçti.
- **Risk / not:** Truncation istemci seviyesinde tekrar edilmez; Developer'ın kontrollü dosya retry'ı kullanılır.
- **Limitation (rapor için):** Canlı model çağrısı yapılmadı.

## 2026-12-08 – Ara çıktıları koruma
- **Sorun:** Hata veya revizyon durumunda doğrulanmış ara ajan çıktılarının kaybı demo ve teşhisi zorlaştırıyordu.
- **Yapılan:** Manager Requirements, Architect Architecture ve QA Test Cases `FinalResult.reports` içinde korundu. Revizyon sonrasında eski dosya sürümüne ait test/review/decision raporları temizlendi.
- **Dosyalar:** `core/orchestrator.py`, `docs/orchestration.md`, `tests/test_orchestrator.py`.
- **Commit / PR:** `dba1c30` / [#29](https://github.com/sinemsrcck/GenAI/pull/29).
- **Test:** 25 test ve 7 subtests, mock LLM; canlı API çağrısı yapılmadı.
- **Risk / not:** Ortak şema, callback ve bütçe davranışı korundu.
- **Limitation (rapor için):** -

## 2026-12-08 – Güvenli gözlemlenebilirlik
- **Sorun:** Ajan başarısızlıkları ve revizyon sebepleri yeterince anlaşılır değildi.
- **Yapılan:** Güvenli aşama hata kategorileri ve revizyon sebepleri log/callback'e eklendi. LLM retry nedeni, deneme numarası ve bekleme süresi kaydedildi. Hassas sağlayıcı içeriği, prompt ve anahtarlar loglara eklenmedi.
- **Dosyalar:** `core/llm.py`, `core/orchestrator.py`, `docs/orchestration.md`, `examples/orchestrator/` örnekleri, `tests/test_llm.py`, `tests/test_orchestrator.py`.
- **Commit / PR:** `edc0d5f` / [#27](https://github.com/sinemsrcck/GenAI/pull/27).
- **Test:** 89 test, 7 subtests odaklı mock koşu. Canlı API çağrısı yapılmadı.
- **Risk / not:** Mevcut FinalResult şeması değiştirilmedi.
- **Limitation (rapor için):** -

## 2026-12-07 – LLM güvenlik ve retry bütçesi
- **Sorun:** Sağlayıcı hata metinlerinin sızması ve retry beklemelerinin proje süresini aşması riski vardı.
- **Yapılan:** Güvenli hata sınıflandırması, JSON Mode ayarı ve yinelenen JSON anahtarlarının downstream doğrulamada reddedilebilmesi korundu. Kalan proje süresi socket timeout ve retry beklemelerine uygulandı; bütçe yetmiyorsa stopped sonucu üretilir.
- **Dosyalar:** `.env.example`, `core/llm.py`, `core/orchestrator.py`, `docs/orchestration.md`, `tests/test_llm.py`, `tests/test_orchestrator.py`.
- **Commit / PR:** `cce2c90` / [#26](https://github.com/sinemsrcck/GenAI/pull/26).
- **Test:** 85 test ve 7 subtests odaklı mock koşu; canlı API çağrısı yapılmadı.
- **Risk / not:** Senkron operasyonlar deadline sonrasına taşabilir.
- **Limitation (rapor için):** Socket timeout ve deadline kesin bir wall-clock kesintisi garantilemez.

## 2026-12-04 – İlk Manager, LLM Client ve orkestrasyon entegrasyonu
- **Sorun:** Ortak model istemcisi ve ajanlar arası çalışma akışı henüz birleştirilmemişti.
- **Yapılan:** HTTPS tabanlı yapılandırılabilir ortak LLM client, Manager prompt'u ve doğrulanmış Requirements üretimi geliştirildi. `run_project` ile Manager, Architect, Developer, QA, TestRunner, Reviewer ve Revision bağlandı; iki revizyon sınırı, event/callback, loglar ve Documentation hook belgelendi. Mock örnekler ve entegrasyon testleri eklendi.
- **Dosyalar:** `.env.example`, `.gitignore`, `agents/manager.py`, `prompts/manager.txt`, `core/llm.py`, `core/orchestrator.py`, `docs/orchestration.md`, `examples/manager/`, `examples/orchestrator/`, `tests/test_integration.py`, `tests/test_llm.py`, `tests/test_manager.py`, `tests/test_orchestrator.py`.
- **Commit / PR:** `ffa42be` / [#14](https://github.com/sinemsrcck/GenAI/pull/14).
- **Test:** Tam paket 472 passed, 100 subtests, 1 skipped. Bağımsız tarayıcı kabul kontrolleri 19/21; iki To-Do vakası mevcut assert_count sorunundan etkilendi. Canlı API çağrısı yapılmadı.
- **Risk / not:** İlk entegrasyonda takım sağlayıcısının ve UI bağlantısının doğrulanması gerekiyordu; sonraki PR'larda geliştirmeler gerçekleştirildi.
- **Limitation (rapor için):** İlk sürüm canlı LLM davranışını doğrulamıyordu.
