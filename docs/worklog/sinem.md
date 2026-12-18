# Worklog – Sinem Sarıçiçek

Rol: Developer Agent, başlangıçtaki Revision Agent, ilgili test, entegrasyon ve UI geliştirmeleri.
Git kimliği: `sinemsrcck` (commit'ler) / `Sinem Sarıçiçek` (PR merge'leri).
Kayıtlar yeniden eskiye sıralıdır. Test sonuçları PR açıklamalarından veya yerel oturum kayıtlarından alınmıştır; kaynağı bulunamayan alanlar "?" ile işaretlidir.

## 2026-12-18 – Dinamik CSS kontrolünde seçici eşleşme hatası

- **Sorun:** PR #87 ile eklenen dinamik CSS kontrolü, elemanın class'larından biri CSS'te herhangi bir yerde geçiyorsa elemanı stilli sayıyordu. Son Quizora koşusunda (`582f2217…`) CSS'te yalnızca `.count-item.correct` varken `review-item correct` elemanı stilli kabul edildi ve eksik stil bildirilmedi. Elemanın temel stil almadığı Chromium'da doğrulandı. Bu koşunun durma nedeni CSS değil, F-1'de başarısız kalan bir testti.
- **Yapılan:**
  - Bir kural artık yalnızca seçicinin hedeflediği son parçadaki tüm class'lar elemanda varsa geçerli sayılıyor; etiket veya id yazılmışsa o da uymalı.
  - Descendant, child ve virgülle ayrılmış seçiciler, `:is`, `:where`, `:not`, `:nth-child` ve iç içe `&` kuralları buna göre değerlendiriliyor. Uygulamaya özel class veya kural yok.
  - Bulgular zorunlu değil, dosya başına en fazla iki LLM çağrısı sınırı korunuyor. İkinci NO CHANGE'de mevcut CSS korunuyor ve warning yazılıyor.
- **Dosyalar:** `agents/file_generation.py`, `tests/test_file_generation.py`, `tests/test_developer_features.py`
- **Commit / PR:** d807302 / PR numarası henüz yok (branch `sinem/css-selector-coverage`)
- **Test:** (LLM'ler mock; `test_runner.py` gerçek Chromium kullanır)
  - 3 yeni regresyon testi; eski kodda üçü de başarısız, yeni kodda başarılı. Seçici testi 27 CSS senaryosunu kapsıyor.
  - 8 kayıtlı projede tek fark, son Quizora'da gerçek bir eksik olan `review-item` elemanının artık yakalanması; denenen feature senaryolarında çağrı ve retry sayısı değişmedi. 18 ek uygulamada hiç aday çıkmadı.
  - PR #83, #87 ve #89 uyumluluğu: Developer ve Revision için 389 senaryoda eski kodla sonuç, prompt ve log farkı yok.
  - Bağımsız tam suite (kullanıcı koşusu): 1015 passed, 2 skipped, 0 failed, 14 warnings, 206.31 s.
  - `git diff --check` temiz.
- **Risk / not:** Daha doğru eşleşme, başka projelerde yeni gerçek eksikler bulup bir ek CSS retry'ına yol açabilir. Analiz statiktir:
  - Tek başına `.correct` veya `.hidden` gibi genel bir kural, o class'ı taşıyan elemanı hâlâ stilli saydırır.
  - Yalnızca `.entry:hover` kuralı olan eleman stilli sayılır (önceki davranış).
  - Üst elemanın gerçekten eşleştiği bilinemez; `classList` ile eklenen state'ler yalnızca ada göre kontrol edilir.
- **Limitation (rapor için):** Gerçek LLM doğrulaması henüz yapılmadı; kontrol, modelin eksik kuralları yazacağını garanti etmez.

## 2026-12-18 – Dinamik elemanlar için CSS kapsam denetimi

- **Sorun:** Son Quizora koşusunda (`c7fe8943…`) 20/20 fonksiyonel test geçti, ancak Reviewer JavaScript'in oluşturduğu seçenek, geçmiş ve sonuç inceleme elemanlarının stilsiz olduğunu bildirdi. Global revision limiti dolduğu için proje stopped oldu.
  - **Kök neden:** Class adları CSS prompt'una ulaşıyordu; context aktarımında kayıp yoktu. Developer, kullanılan ama stili olmayan elemanları hiçbir aşamada denetlemiyordu: modelin NO CHANGE cevabı veya eksik CSS'i uyarısız kabul ediliyordu. HTML ve JS değişmediğinde CSS, eksik olsa bile modele sunulmayabiliyordu.
  - Ara sürümler ve model cevapları kayıtlı olmadığı için eksikliğin hangi aşamada oluştuğu kesin değil. En olası tetikleyici, modelin listelenen class'lar için kural yazmaması. Denetim boşluğu sahte LLM ile yeniden üretildi.
- **Yapılan:**
  - **Genel CSS kapsam denetimi:** JS'in oluşturduğu stilsiz elemanlar ve `classList` ile eklenen, kuralı olmayan state'ler bulunuyor. Uygulamaya özel class veya selector yok. Semantic parçalar, utility class'lar, hook'lar ve etiketiyle yeterli stil alan elemanlar elenmeye çalışılıyor; `button:focus-visible` gibi pseudo-class kuralları temel stil sayılmıyor. `classList.toggle` içindeki karşılaştırma değerleri artık class adı olarak algılanmıyor.
  - Bulgular zorunlu değil, tek başına hata veya failed/stopped sonucu üretmez. Retry mevcut stilleri silerse, yalnızca stil eksiği olan önceki sürüm tercih edilir.
  - **NO CHANGE retry:** Aday varken gelen ilk NO CHANGE bir kez sorgulanıyor. İkinci NO CHANGE'de veya kullanılamayan retry cevabında mevcut CSS korunuyor ve warning yazılıyor. Tek retry sınırı ve PR #83 davranışı korunuyor.
  - **Build plan:** Stilsiz aday varsa CSS, HTML ve JS değişmese de modele sunuluyor. Kapsam tüm CSS dosyalarında aranıyor; aynı sayfanın birden çok CSS'i varsa yalnızca en son yazılana soruluyor.
  - Mevcut CSS'in feature prompt'unda eksik elemanlar açık talimatla listeleniyor.
- **Dosyalar:** `agents/file_generation.py`, `agents/build_plan.py`, `agents/developer.py`, `tests/test_file_generation.py`, `tests/test_developer.py`, `tests/test_developer_features.py`, `tests/test_revision.py`
- **Commit / PR:** 165339c / PR #87 (branch `sinem/dynamic-css-coverage`)
- **Test:** (LLM'ler mock; `test_runner.py` gerçek Chromium kullanır)
  - 25 yeni regresyon testi. Yeni davranış olmadan 18 test beklendiği gibi başarısız oldu; diğerleri mevcut doğru davranışı korur.
  - Tüm test dosyaları (paralel parçalar hâlinde): 995 passed, 2 skipped, 0 failed. Sonrasında yalnızca bulgu metni kısaltıldı; file_generation, Developer, Revision, orchestrator ve integration testleri yeniden çalıştırıldı ve geçti.
  - Son bağımsız tam suite: 995 passed, 2 skipped, 14 warnings, 0 failed, 198.04 s.
  - **False positive:** Eski ve yeni kod 7 kayıtlı projede sahte LLM ile karşılaştırıldı. 3 başarılı ve 1 failed projede ek çağrı yok; 3 stopped projede gerçek stil eksikleri bulundu. Ayrıca incelenen 17 uygulamada hiç aday çıkmadı.
  - `git diff --check` temiz.
- **Risk / not:**
  - **Ek çağrı maliyeti:** Dosya başına en fazla iki çağrı sınırı korunuyor. Normalde atlanacak CSS'te aday varsa feature başına en fazla iki ek çağrı olur; model eksikleri bilerek bırakırsa bu her feature'da tekrarlanır.
  - Revision'ın prompt şablonu, NO CHANGE davranışı ve çağrı sayısı değişmedi. Ortak tarayıcı düzeldiği için context'indeki class listesinden sahte adlar çıktı; kayıtlı projelerden yalnızca son Quizora'da fark görüldü.
  - Tespit ad tabanlıdır: yardımcı fonksiyonla oluşturulan elemanlar, çalışma anında kurulan class adları ve stilli grubun içindeki stilsiz parçalar kaçabilir. `.nav-btn.active` gibi bir kural `active` state'ini her yerde stilli saydırır. Yalnızca hook olan bir class bazen retry'a yol açabilir.
  - Revision'ın mevcut CSS kurallarını silmesi hâlâ yakalanmıyor (kapsam dışı).
- **Limitation (rapor için):** Canlı LLM doğrulaması yapılmadı; denetim eksik stilin sessizce geçmesini önlemeyi amaçlar, modelin kuralları yazacağını garanti etmez.

## 2026-12-18 – Retry'da NO CHANGE kod kaybı (B1) ve has_text uyumlu seçenek metinleri (R1), sayı formatı uyumu (N1)

- **Sorun:**
  - **B1:** İlk yanıttaki kod kullanılabilir olup yalnızca zorunlu olmayan bir bulgu içerdiğinde model retry'da NO CHANGE derse, yanıt "eski dosya değişmesin" sayılıyor ve geçerli yeni kod kayboluyordu.
  - **R1:** Prompt'lar, aynı data-testid'yi paylaşan seçeneklerde ID'nin hangi elemana konacağını söylemiyordu. ID metni olmayan input'a ya da önek içeren bir label'a konursa QA'nın `has_text` adımı seçeneği bulamıyordu.
  - **N1:** PR #79 ile Manager sayıları ekrandaki biçimiyle (80%, 2 of 5) yazıyor; Developer prompt'u ise "yalnızca sayı, etiket veya birim olmadan" istiyordu. QA `80%` beklerken eleman `80` gösterebilirdi. Çelişki PR #79 incelemesinde bulundu; bu yüzden düşen bir test görülmedi.
- **Yapılan:**
  - **B1:** Retry'da NO CHANGE gelirse zorunlu bulgusu olmayan ilk sürüm korunuyor. Zorunlu bulgu içeren kod hiçbir zaman kabul edilmiyor: uyarı loglanıyor ve eski dosya kullanılıyor; eski dosya da yeterli değilse mevcut hata yönetimi çalışıyor. Tek retry sınırı değişmedi.
  - **R1:** HTML ve JS prompt'larına genel kural eklendi: ID, tüm metni tam olarak seçenek metni olan elemana konur (butonun kendisi, label veya label içindeki metin elemanı). Önek, numara ve durum sözcükleri bu elemanın dışında kalır.
  - Native input, label ve klavye kullanımı korunuyor. Liste satırındaki checkbox gibi kendi seçenek metni olmayan kontrollerde ID input'ta kalıyor.
  - **N1:** HTML ve JS prompt'ları güncellendi: sayı, kabul kriterinin belirttiği formatta gösterilir; belirtilen yüzde işareti, birim veya oran korunur. Kriterde olmayan ek metin ve neyin sayıldığını anlatan etiketler ("3 correct answers") elemanın dışında kalır. Format belirtilmemişse yalnızca sayı gösterilir.
  - **B1, PR incelemesi sonrası:** Revision owner incelemesi sonucunda retry prompt'una NO CHANGE açıklaması, gerçek kod davranışıyla uyumlu şekilde eklendi: önceki sürüm korunur, zorunlu bulgusu varsa reddedilir. Açıklama yalnızca NO CHANGE'e izin verilen ve önceki sürümü okunabilen retry'da yer alır. Mevcut warning log yeterli bulundu, değiştirilmedi.
- **Dosyalar:** `agents/file_generation.py`, `prompts/developer_html.txt`, `prompts/developer_js.txt`, `tests/test_developer.py`, `tests/test_developer_features.py`, `tests/test_file_generation.py`, `tests/test_revision.py`, `tests/test_runner.py`
- **Commit / PR:** 8ec9673 / PR #83 (branch `sinem/retry-no-change-and-option-text`); retry prompt açıklaması henüz commit edilmedi
- **Test:** (LLM'ler mock; `test_runner.py` gerçek Chromium kullanır)
  - Toplam 15 yeni regresyon testi (B1/R1: 14, N1: 1). B1/R1 testlerinden sekizinin eski kodda başarısız olduğu doğrulandı.
  - B1/R1 hedefli testler: 361 passed, 2 skipped.
  - N1: 1 yeni regresyon testi (`test_number_format_follows_the_criterion`); prompt değişikliğinden önce başarısız olduğu doğrulandı. N1 sonrası hedefli testler: 187 passed.
  - Tam suite (N1 öncesi): 957 passed, 2 skipped, 14 warnings, 342.82 s; başarısız test yok. Uyarılar mevcut Matplotlib/Pyparsing deprecation uyarıları.
  - Entegrasyon sonrası tam suite (`origin/main` c00d9e4 çakışmasız merge edildikten sonra): 962 passed, 2 skipped, 14 warnings, 256.53 s; başarısız test yok. N1 de bu koşuyla tam suite kapsamında doğrulandı.
    Bu sonuç son retry prompt değişikliğinden önceye ait; değişiklikten sonra tam suite çalıştırılmadı.
  - Retry prompt açıklaması: beş mevcut test genişletildi, yeni test eklenmedi (toplam 15 olarak kaldı). Genişletilen testlerin üçü eski kaynak kodda beklendiği gibi başarısız oldu.
  - Son hedefli testler: file_generation 47, Revision 42, Developer 91; toplam 180 passed, 0 failed.
  - `git diff --check` temiz.
- **Risk / not:** `agents/file_generation.py` ortak modül olduğu için B1 düzeltmesi Revision Agent'ı da etkiler: retry'da NO CHANGE gelirse kullanılabilir düzeltme artık korunur, test ID'si kaybolan düzeltme ise kabul edilmez ve eski dosya kalır. `agents/revision.py` değişmedi; bu iki durum için Revision testi eklendi. Korunan sürüm, loglanan zorunlu olmayan bulguları içerebilir. PR #79 (Manager) bu entegrasyona henüz dahil değil; 962 passed sonucu onu kapsamıyor.
- **Limitation (rapor için):** Canlı LLM çağrısı yapılmadı; R1'in gerçek LLM davranışına etkisi ve N1'deki sayı formatı uyumu canlı koşuda henüz doğrulanmadı. Statik kontroller davranışsal garanti vermez. Canlı doğrulama ve ortak main testi bekleniyor.

## 2026-12-18 – Feature'lar arası veri koruma ve kullanıcı verisi izolasyonu

- **Sorun:** Son Quizora koşusu üzerine yapılan denetimde Developer tarafında üç genel eksik bulundu. Koşudaki seçenek değişikliğinin kaynağı Developer değil: Manager'ın aktardığı sabit veriler son kodda korunmuş, aktarılmayanları model yazmış.
  - Sonraki feature'da korunacaklar listesi mevcut verinin içeriğini saymıyordu; mevcut içerik REQUIREMENTS ile çelişirse hangisinin geçerli olduğu yazmıyordu. Statik kontrol de denenen altı veri bozulmasının hiçbirini yakalamadı.
  - Kesilen yanıtın tekrar talimatı "daha kısa yaz" derken sabit veriyi korunacaklar arasında saymıyordu.
  - Kullanıcı verisi izolasyonu için kural yoktu. Önceki bir koşunun kodunda (`52c3d137…`) yarım kalan quiz tüm kullanıcılar için ortaktı ve çıkışta sıfırlanmıyordu.
- **Yapılan:**
  - Feature talimatına mevcut verinin kayıtlarını, metinlerini, değerlerini ve sırasını koruma maddesi eklendi. Çelişkide REQUIREMENTS geçerli; istenen ekleme, değiştirme ve silme serbest. Feature filtreleme mekanizması değişmedi.
  - Kesilen yanıtın tekrar talimatına sabit verinin tüm öğe ve değerleriyle, aynı sırada korunması eklendi.
  - JS prompt'una çok kullanıcılı uygulamalar için genel izolasyon kuralı eklendi: kullanıcıya ait kayıtlar ve yarım kalan işlemler o kullanıcıya bağlı; giriş, çıkış ve kullanıcı değişiminde geçici state ve ekrandaki kişisel veri temizlenir, kalıcı kayıtlar silinmez. Ortak veriler ve tek kullanıcılı uygulamalar kapsam dışı.
- **Dosyalar:** `agents/developer.py`, `agents/file_generation.py`, `prompts/developer_js.txt`, `tests/test_developer.py`, `tests/test_developer_features.py`, `tests/test_file_generation.py`
- **Commit / PR:** 7c1e56f / PR #77
- **Test:** (mock LLM)
  - `test_developer.py`, `test_developer_features.py`, `test_file_generation.py`: 115 passed. `test_developer_revision_flow.py` ve `TestDeveloperIntegration`: 15 passed. `test_revision.py`: 40 passed. `git diff --check` temiz.
  - 3 yeni test, 1 genişletilmiş test. Kaynak değişikliği geçici olarak geri alınınca yeni kuralları denetleyen 3 test failed. Gizlenen kriterlerin kendi feature'ında değişmeden geldiğini doğrulayan test mevcut doğru davranışı korur, değişiklik olmadan da geçer.
  - PR #71 kurallarının testleri değişmeden geçti.
  - Tam suite (Sinem'in terminalinde, bu branch'te): 943 passed, 2 skipped, 14 warnings, 339.09 s; başarısız test yok. Uyarılar mevcut Matplotlib/Pyparsing deprecation uyarıları.
- **Risk / not:** `agents/file_generation.py` ortak modül olduğu için yeni tekrar talimatı Revision Agent'ın kesilen yanıt tekrarına da gider; `agents/revision.py` değişmedi, Revision testleri geçti. Çok büyük veri listelerinde "kısalt" ile "veriyi eksiksiz koru" birlikte sağlanamazsa dosya üretimi hata verebilir. Prompt'lar biraz uzadı.
- **Limitation (rapor için):** Prompt testleri gerçek LLM davranışını garanti etmez; canlı koşu yapılmadı ve izolasyon tarayıcıda test edilmedi. Veri bozulmasını yakalayacak statik kontrol ertelendi. Manager'ın aktarmadığı veri Developer'a ulaşmaz.

## 2026-12-18 – QA adımlarında has_text desteği

- **Sorun:** Aynı data-testid'yi paylaşan elemanlardan biri kendi görünen metniyle seçilemiyordu. Kök neden genel: `within` yalnızca farklı test ID'li bir çevreleyen kapsayıcıyı metinle seçebiliyor (QA, aynı ID'yle kapsamayı reddediyor), `within` olmayan tek elemanlık adımlar da her zaman ilk eşleşmeyi kullanıyordu. Bu yüzden seçenek, seçim butonu veya sekme gibi metni kendisi taşıyan tekrarlanan elemanlarda testler hep ilk elemana gidiyordu. Görev İrem'in onayıyla tarafımdan üstlenildi; JS console error kontrolünü Seray (Zeynep Seray Uğur) üstlendi.
- **Yapılan:**
  - Şema (`TestStep.has_text`) ve QA doğrulaması aynı kuralları uyguluyor: boş, yalnızca whitespace, string olmayan ve geçersiz UTF-8 değerler ile `reload`/`goto` üzerinde kullanım reddediliyor; alan yoksa veya `None` ise eski davranış. QA'nın kendi-kapsama hata mesajı `has_text`'i öneriyor. QA prompt'una `within`/`has_text` farkı ve filtrelenmiş elemanlar üzerinde `assert_count`/metin kontrollerinin davranışı eklendi.
  - Runner (yalnızca `_run_step` ve iki yardımcı fonksiyon): tam metin eşleşmesi (trim, büyük-küçük harf duyarlı, regex karakterleri escape edilir, içerdeki whitespace dizileri tek boşluk sayılır). Tek elemanlık işlemlerde ilk eşleşme beklenir (dinamik içerik), birden fazla tam eşleşmede açıklayıcı belirsizlik hatası verilir; `assert_count`, `assert_any_text`, `assert_no_text` çoklu eşleşmeye izin verir.
  - `within` ile birlikte kullanılabilir (önce kapsayıcı, sonra metin); `within` davranışı değişmedi. Eşleşme yoksa mevcut timeout mekanizmasıyla yalnızca ilgili test düşer.
- **Dosyalar:** `core/schemas.py`, `agents/qa.py`, `prompts/qa.txt`, `testing/runner.py`, `tests/test_schemas.py`, `tests/test_qa.py`, `tests/test_runner.py`
- **Commit / PR:** ? / ? (henüz oluşturulmadı; branch `sinem/qa-step-has-text`)
- **Test:**
  - Hedefli (`test_schemas.py`, `test_qa.py`, `test_runner.py`): 281 passed. Yeni gerçek Chromium testleri: 13/13 passed (tam eşleşme ve alt-dize ayrımı, case, trim, içerdeki whitespace, regex karakterleri, geç eklenen eleman, `within` ile birlikte, belirsizlik hatası, koleksiyon kontrolleri, gizli eleman, eşleşme yokken suite'in devam etmesi, alan yok/`None`).
  - Runner değişikliği geçici olarak geri alınınca: 11 yeni test failed, 2 geriye dönük uyumluluk testi passed.
  - Uyumluluk (runner/QA/şemayı kullanan diğer test dosyaları): 312 passed, 2 skipped. `git diff --check` temiz.
  - Tam suite (Sinem'in terminalinde, bu branch'te): 919 passed, 2 skipped, 14 warnings, 334.88 s.
- **Risk / not:** `core/schemas.py` Zehra'nın dosyası; şema değişikliğini PR üzerinden Zehra inceleyecek, `docs/contracts.md` güncellemesini de aynı PR'a o ekleyecek. Testler tek fonksiyonlarda olsa da `testing/runner.py` ve `tests/test_runner.py` Seray'ın console error çalışmasıyla aynı dosyalar; küçük bir ekleme çakışması çıkabilir.
- **Limitation (rapor için):** Belirsizlik kontrolü anlıktır: elemanlar art arda eklenirken ikinci eşleşme henüz yoksa ilk eleman kullanılabilir; `assert_hidden` beklemez. QA'nın `has_text`'i kullandığı canlı LLM koşusuyla henüz doğrulanmadı. PR #70 (Architect) ve Seray'ın console error PR'ı ile entegrasyon bekleniyor.

## 2026-12-18 – Tekrarlı işlemlerin önlenmesi, state ve persistence kuralları

- **Sorun:** JS prompt'unda işlemden önce mevcut durumun kontrol edilmesi, tekrarlı submit/yan etkinin önlenmesi ve render başına listener birikmesi ele alınmıyordu. Örnek verinin yalnızca storage key yokken yazılacağı da belirtilmemişti. Daha önce üretilmiş bir projede (`b5dcea79…/application/store.js`) kayıtlı liste boşalınca örnek veri yeniden yazılıyordu.
- **Yapılan:**
  - `developer_js.txt` "Correctness" bölümüne kural eklendi: işlem öncesi durum kontrolü; istenmeyen tekrarlı submit, yan etki ve çift event handler'ın önlenmesi; bilerek tekrarlanabilen işlemlerin korunması; render tekrarında listener birikmemesi.
  - Mevcut persistence maddesine eklendi: örnek veri yalnızca storage key yokken yazılır; kayıtlı boş koleksiyon yenilemeden sonra korunur; bozuk kayıtlı veri, geçerli kullanıcı verisinin üzerine sessizce yazılmadan güvenli şekilde ele alınır.
  - PR #65 doğrulama kuralı ve mevcut persistence kuralları aynen korundu.
- **Dosyalar:** `prompts/developer_js.txt`, `tests/test_developer.py`, `tests/test_developer_features.py`
- **Commit / PR:** ? / ? (henüz oluşturulmadı; branch `sinem/state-and-fixed-data-rules`)
- **Test:**
  - Yeni regresyon testleri: `test_state_and_persistence_rules_only_in_the_script_prompt` (kurallar yalnızca JS prompt'unda; PR #65 ve eski persistence ifadeleri korunmuş) ve `test_fixed_data_and_state_rules_reach_every_feature` (feature modu, F-1 ve F-2).
  - Prompt değişikliği geçici olarak geri alınınca 3 yeni test failed; değişiklikle passed.
  - Hedefli mock testleri: 127 passed (Developer, Features, file_generation, Revision flow, `TestDeveloperIntegration`; önceki 124 + 3 yeni). `tests/test_revision.py`: 35 passed. `git diff --check` temiz.
  - Tam suite (Sinem'in terminalinde, bu branch'te): 890 passed, 2 skipped, 14 warnings, 258.67 s.
- **Risk / not:** JS prompt'u yaklaşık 1.000 karakter uzadı (iki iyileştirme birlikte). Uygulamaya özel kural yok; mevcut yasak kelime testi geçti.
- **Limitation (rapor için):** Prompt kuralları davranışsal garanti vermez; henüz canlı LLM koşusuyla doğrulanmadı.

## 2026-12-18 – Açıkça belirtilen sabit verilerin korunması

- **Sorun:** Developer prompt'larında kullanıcının açıkça verdiği örnek kayıtların, soruların, cevap seçeneklerinin, sayıların, formüllerin ve sıralamaların aynen kullanılacağını söyleyen bir kural yoktu. Model bunları yeniden yazabilir, sırasını değiştirebilir, eleman ekleyip çıkarabilirdi.
- **Yapılan:**
  - `developer.txt` genel kurallarına 7. madde eklendi: REQUIREMENTS'ta açıkça belirtilen sabit veriler yeniden yazılmaz, sırası değiştirilmez, eleman eklenip çıkarılmaz (açıkça istenmedikçe).
  - Kapsam yalnızca REQUIREMENTS'ta belirtilen verilerle sınırlandı; model uygulamanın ihtiyaç duyduğu diğer içerikleri kendisi yazmaya devam eder.
  - Kural ortak prompt çerçevesinde olduğu için HTML, JS ve CSS'e ve her feature adımına gider.
- **Dosyalar:** `prompts/developer.txt`, `tests/test_developer.py`, `tests/test_developer_features.py`
- **Commit / PR:** ? / ? (henüz oluşturulmadı; branch `sinem/state-and-fixed-data-rules`)
- **Test:**
  - Yeni regresyon testleri: `test_fixed_data_rule_is_in_every_prompt` (üç prompt türü) ve `test_fixed_data_and_state_rules_reach_every_feature` (feature modu, F-1 ve F-2).
  - Prompt değişikliği geçici olarak geri alınınca 3 yeni test failed; değişiklikle passed.
  - Hedefli mock testleri 127 passed, `tests/test_revision.py` 35 passed. Tam suite (Sinem'in terminalinde): 890 passed, 2 skipped, 14 warnings, 258.67 s. Sonuçlar yukarıdaki kayıtla aynı koşulara ait.
- **Risk / not:** HTML ve CSS prompt'ları yaklaşık 330 karakter uzadı. Kural, sıralama belirtilmemiş durumlarda modeli gereğinden katı yapabilir. Developer kullanıcının ham isteğini değil Manager çıktısını görür; Manager'ın düşürdüğü veri bu kuralla geri gelmez.
- **Limitation (rapor için):** Prompt kuralları davranışsal garanti vermez; henüz canlı LLM koşusuyla doğrulanmadı.

## 2026-12-17 – Final rapor ve sunum (Developer/Revision bölümü)

- **Sorun:** Kişisel katkıların ve final demo sonuçlarının (Athena Library, StudySpace) rapor ve sunumda belgelenmesi gerekiyordu.
- **Yapılan:**
  - 7 sayfalık rapor ve 2 slaytlık sunum hazırlandı; kişisel katkılar ekip katkılarından ayrıldı.
  - 2026-12-18'de son düzeltmeler: F-3 ifadesi, timeout değerlerinin ayrılması, `run()` geriye dönük uyumluluğu, "Zeynep Seray Uğur" adı.
- **Dosyalar:** Repo dışında: `C:\GenAI_Report_Assets\Sinem_Developer_Revision_Report_FINAL.docx`, `Sinem_Developer_Revision_Slides_FINAL.pptx`.
- **Commit / PR:** - (repoya eklenmedi)
- **Test:** Biçimsel doğrulama (validate.py) iki dosyada geçti. Kişisel 5 test dosyası mock LLM ile: 141 passed (2026-12-17).
- **Risk / not:** Athena ve StudySpace metrikleri `generated_projects` altındaki `final_result.json` dosyalarından alındı; yeni LLM koşusu yapılmadı.
- **Limitation (rapor için):** F-3'teki revizyonu tetikleyen hatalar kayıtlı olmadığı için raporda anlatılmadı.

## 2026-12-17 – Doğrulama kurallarının tüm formlara uygulanması

- **Sorun:** Üretilen uygulamalarda gereksinimdeki doğrulama kuralları yalnızca ekleme formunda uygulanıyor, düzenleme formu ve ortak veri fonksiyonları atlanabiliyordu.
- **Yapılan:**
  - JS prompt'una kural eklendi: REQUIREMENTS'taki doğrulama ve iş kuralları her ekleme/düzenleme formunda ve ortak kaydetme fonksiyonlarında aynı şekilde uygulanır; yeni zorunlu alan uydurulmaz.
  - Kuralın prompt'ta bulunduğunu kontrol eden test eklendi.
- **Dosyalar:** `prompts/developer_js.txt`, `tests/test_developer.py`
- **Commit / PR:** 8c01872 / #65
- **Test:** Developer, features, file_generation, revision_flow ve `TestDeveloperIntegration` (mock LLM): 124 passed.
- **Risk / not:** Prompt kuralı riski azaltır, garanti etmez; davranış canlı LLM ile ayrıca ölçülmedi.
- **Limitation (rapor için):** -

## 2026-12-13 – Feature bazlı ve sayfa bazlı üretim

- **Sorun:** Tüm uygulamanın tek seferde üretilmesi büyük projelerde bağlamı aşıyor ve önceki özellikleri bozabiliyordu.
- **Yapılan:**
  - `build_plan.py`: LLM çağrısı olmadan, `criteria_coverage` ve `pages[].test_ids` üzerinden deterministik dosya seçimi ve ara/son build doğrulaması.
  - `run(requirements, architecture, *, files=None, feature=None)`: isteğe bağlı parametreler eklendi, eski çağrı geriye dönük uyumlu kaldı; önceki dosya ve özellikleri koruma kontrolleri.
  - Sayfaya özel test ID doğrulaması, script bağımlılıkları; truncation tek retry bütçesine bağlandı; CSS prompt'u için kompakt JS bağlamı.
- **Dosyalar:** `agents/build_plan.py`, `agents/developer.py`, `agents/file_generation.py`, `prompts/developer.txt`, `prompts/developer_html.txt`, `tests/test_developer.py`, `tests/test_developer_features.py`, `tests/test_file_generation.py`
- **Commit / PR:** c695e6e / #49
- **Test:** Tam suite (yerel): 780 passed, 2 skipped, 1 failed. Hata, `tests/test_llm.py` içindeki eski retry beklentisinden kaynaklı.
- **Risk / not:** `tests/test_llm.py` beklentisinin Ceren ile güncellenmesi gerekiyordu. Orkestrasyon entegrasyonu Ceren'in işi (PR #50).
- **Limitation (rapor için):** PR anındaki canlı LLM ve final regresyon koşuları sonraya bırakıldı.

## 2026-12-13 – Adaptif tasarım ve stylesheet tutarlılığı

- **Sorun:** Üretilen arayüzler tek renk/düzene bağlıydı. Birden fazla CSS dosyasında değişken ve stil tutarsızlığı oluşabiliyordu.
- **Yapılan:**
  - CSS prompt'una CSS değişkenleri, WCAG kontrastı ve 320 px'ten başlayan düzen kuralları eklendi.
  - Birden fazla stylesheet arasında tutarlılık için bağlam ve kontroller eklendi.
- **Dosyalar:** `agents/file_generation.py`, `prompts/developer_css.txt`, `prompts/developer_html.txt`, `prompts/developer_js.txt`, `tests/test_developer.py`, `tests/test_file_generation.py`
- **Commit / PR:** 07d632e / #37
- **Test:** Tam suite: 571 passed, 2 skipped, 0 failed (PR açıklaması).
- **Risk / not:** Görsel kalite prompt'a bağlı; kontrast otomatik ölçülmüyor.
- **Limitation (rapor için):** -

## 2026-12-13 – Dosya bazlı ham kod üretimi

- **Sorun:** Tüm dosyaların tek JSON içinde üretilmesi kaçış hatalarına ve uzun yanıtlarda kesilmeye yol açıyordu.
- **Yapılan:**
  - Her dosya ayrı çağrıda, `<<<FILE path>>>` … `<<<END FILE path>>>` ayraçlarıyla ham kod olarak üretiliyor; değişmeyen dosyalar `<<<NO CHANGE path>>>` ile işaretleniyor.
  - Developer ve Revision için ortak `file_generation.py` modülü eklendi: dosyaya özel prompt'lar, bağımlılık bağlamı, tutarlılık kontrolleri, dosya başına tek retry.
  - Mevcut path/content sözleşmesi ve yol güvenliği korundu.
- **Dosyalar:** `agents/developer.py`, `agents/file_generation.py`, `prompts/developer.txt`, `prompts/developer_css.txt`, `prompts/developer_html.txt`, `prompts/developer_js.txt`, `tests/file_llm.py`, `tests/test_developer.py`, `tests/test_developer_revision_flow.py`, `tests/test_file_generation.py`, `tests/test_integration.py`
- **Commit / PR:** 49478f8 / #35
- **Test:** Kendi testlerim 181/181 passed. Tam suite: 557 passed, 6 failed, 2 skipped (6 entegrasyon testi). Athenaeum mock üretimi: 3 çağrı, retry yok.
- **Risk / not:** GitHub'da bir revert dalı (`revert-35-…`, commit 393265d) oluşturuldu ama main'e alınmadı. PR anında `text_mode()` ve kesik yanıt işleme bekliyordu.
- **Limitation (rapor için):** Merge anında 6 entegrasyon testi ve canlı LLM doğrulaması tamamlanmamıştı.

## 2026-12-13 – Streamlit duyarlı düzen ve pipeline son durumları

- **Sorun:** Streamlit arayüzünde ajan kartlarının düzeni dar ekranlarda bozuluyordu. Pipeline bitince/hata alınca son durumlar doğru gösterilmiyordu.
- **Yapılan:**
  - Duyarlı ajan düzeni ve tema düzeltmeleri.
  - Pipeline son durumlarının (tamamlandı/hata) doğru yansıtılması.
  - Tarayıcı tabanlı düzen testleri ve UI birim testleri eklendi.
- **Dosyalar:** `app.py`, `ui/components.py`, `ui/theme.py`, `tests/test_streamlit_layout_browser.py`, `tests/test_streamlit_ui.py`
- **Commit / PR:** 6c502d2 / #34
- **Test:** Yerel oturum kaydı: düzen tarayıcı testleri 13 passed; aynı testler eski UI kodunda 7 failed. Tam suite 572 passed, 2 skipped.
- **Risk / not:** UI tabanı (Daylight UI, PR #33) Zeynep Seray Uğur'a ait; bu iş yalnızca düzeltmeleri kapsıyor.
- **Limitation (rapor için):** -

## 2026-12-08 – Canlı LLM doğrulaması (Developer + bağımsız Revision)

- **Sorun:** Developer ve Revision ajanlarının gerçek LLM ile çalıştığı doğrulanmamıştı.
- **Yapılan:**
  - Developer canlı testleri (Todo, Tip Calculator, Word Counter): `response_format` olmadan yanıtlar geçersiz JSON veya HTTP 503 döndü. JSON mode ile üçü de ilk denemede 7/7 kabul testini geçti.
  - Bağımsız Revision canlı testi: 1 çağrı, QA 5/5, kabul 7/7, tasarım korundu.
- **Dosyalar:** Repo dışında: `C:\GenAI_Live_Results` (script'ler ve koşu kayıtları).
- **Commit / PR:** - (JSON mode `core/llm.py`'ye Ceren'in PR #26'sı ile girdi)
- **Test:** Yukarıdaki canlı sonuçlar (2026-12-07 / 2026-12-08).
- **Risk / not:** Revision testi uçtan uca değil, bağımsız; QA ve Reviewer çıktıları fixture'dan alındı.
- **Limitation (rapor için):** Uçtan uca canlı Revision koşusu bu kapsamda yapılmadı.

## 2026-12-08 – Mobil input taşmasının giderilmesi

- **Sorun:** Daylight örneğinde input alanı bazı font ortamlarında mobilde taşıyordu.
- **Yapılan:** before/after örneklerinin CSS'ine taşmayı önleyen kural eklendi; tasarım ve test beklentileri korundu.
- **Dosyalar:** `examples/developer/todo/after/style.css`, `examples/developer/todo/before/style.css`, `tests/test_developer_revision_flow.py`
- **Commit / PR:** 93ddd59 / #30
- **Test:** Tarayıcı testleri 29/29, flow testleri 11/11, taşma kontrolleri 72/72 passed (PR açıklaması).
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-07 – JSON kaçışı ve retry hata teşhisi

- **Sorun:** LLM, JSON içindeki kod metinlerinde tırnakları kaçırmıyordu; retry hata mesajları teşhis için yetersizdi.
- **Yapılan:** Prompt'a JSON kaçış kuralları eklendi; retry'da ilk hatanın ayrıntısı korunarak raporlanıyor.
- **Dosyalar:** `agents/developer.py`, `prompts/developer.txt`, `tests/test_developer.py`
- **Commit / PR:** 9bdfb61 / #23
- **Test:** Yerel oturum kaydı: test_developer + revision_flow 91 passed; entegrasyon (seçili) 4 passed.
- **Risk / not:** Kaçış sorunu prompt ile tamamen çözülemedi; kalıcı çözüm JSON mode ve dosya bazlı üretim oldu.
- **Limitation (rapor için):** -

## 2026-12-07 – Geçersiz LLM çıktısı için tek retry

- **Sorun:** Geçersiz JSON veya eksik dosya içeren yanıtta Developer doğrudan hata veriyordu.
- **Yapılan:** Hata açıklamasıyla birlikte tek seferlik onarım denemesi eklendi; güvenlik kontrolleri ve Revision döngüsü korundu.
- **Dosyalar:** `agents/developer.py`, `tests/test_developer.py`
- **Commit / PR:** ab3fada / #22
- **Test:** 10 yeni regresyon testi; 112 hedefli test passed (PR açıklaması).
- **Risk / not:** Retry ek bir LLM çağrısı ve süre maliyeti getirir.
- **Limitation (rapor için):** -

## 2026-12-07 – JSON ayrıştırma sıkılaştırması, task ID ve tek dosyalı mimari

- **Sorun:** JSON çözücü çift anahtar, NaN/Infinity ve aşırı büyük sayıları kabul ediyordu. Task ID'leri ve tek dosyalı mimari desteği hatalıydı.
- **Yapılan:**
  - Developer ve Revision'da sıkı JSON çözümü: çift anahtar, `NaN`/`Infinity`, taşan sayılar ve aşırı iç içe yapı reddediliyor.
  - Task ID'leri düzeltildi; tek dosyalı mimari desteklendi.
- **Dosyalar:** `agents/developer.py`, `agents/revision.py`, `examples/developer/todo/*`, `prompts/developer.txt`, `tests/fixtures/developer/architecture.json`, `tests/test_developer.py`, `tests/test_developer_example_browser.py`, `tests/test_developer_revision_flow.py`, `tests/test_revision.py`
- **Commit / PR:** fbb7089 / #21
- **Test:** Yerel oturum kaydı: hedefli birim testleri 135 passed, flow 11 passed, tarayıcı testleri 29 passed. Tarayıcı testlerinde ilk koşuda 1 zamanlama hatası oldu; tekrarlarda geçti.
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-07 – Daylight kabul testi uyumluluğu ve tarayıcı testi taşınabilirliği

- **Sorun:** Daylight örneklerinde `todo-text` test ID'si eksikti; dosya tabanlı tarayıcı testleri farklı ortamlarda kırılıyordu.
- **Yapılan:** Eksik test ID eklendi; tarayıcı testleri yerel HTTP sunucusuna taşındı.
- **Dosyalar:** `examples/developer/todo/*`, `prompts/developer.txt`, `tests/fixtures/developer/architecture.json`, `tests/test_developer_example_browser.py`, `tests/test_developer_revision_flow.py`
- **Commit / PR:** 7802168 / #20
- **Test:** Daylight tarayıcı testleri 26/26, Todo kabul testleri 7/7 passed. Tam suite PR #13 öncesi 506 passed, 1 skipped; sonrası 510 passed, 2 failed, 2 skipped (PR açıklaması).
- **Risk / not:** PR #13 sonrası görülen 2 hatanın kaynağı burada belirtilmemiş: ?
- **Limitation (rapor için):** -

## 2026-12-04 – Daylight örneği ve Developer/Revision prompt tasarımı

- **Sorun:** Developer/Revision örnek çıktıları ve prompt'ları tasarım açısından zayıftı.
- **Yapılan:**
  - Todo örneğinin before/after sürümleri Daylight temasıyla yenilendi.
  - Developer ve Revision prompt'larına tasarım kuralları eklendi.
  - Playwright tabanlı tarayıcı testleri (`test_developer_example_browser.py`) ve kapsamlı flow testleri eklendi.
- **Dosyalar:** `examples/developer/todo/*`, `prompts/developer.txt`, `prompts/revision.txt`, `tests/test_developer.py`, `tests/test_developer_example_browser.py`, `tests/test_developer_revision_flow.py`, `tests/test_revision.py`
- **Commit / PR:** 0e92f75 / #12
- **Test:** ? (PR açıklamasında test sonucu yok)
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-04 – Test paketi import çakışmasının giderilmesi

- **Sorun:** `tests` paketi import çakışması test toplama hatasına yol açıyordu.
- **Yapılan:** Boş `tests/__init__.py` eklendi; üretim kodu ve mevcut testler değişmedi.
- **Dosyalar:** `tests/__init__.py`
- **Commit / PR:** 3d30165 / #11
- **Test:** Tam suite: 401 passed, 2 skipped, 0 failed (PR açıklaması).
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-03 – Developer ve Revision entegrasyon testleri

- **Sorun:** Architect → Developer → Revision zinciri ve Runner raporu → Revision akışı entegrasyon düzeyinde test edilmiyordu.
- **Yapılan:**
  - İki entegrasyon testi eklendi.
  - `TestDeveloperIntegration` etkinleştirildi.
- **Dosyalar:** `tests/test_integration.py`
- **Commit / PR:** 0e052ab / #6
- **Test:** Developer ve Revision testleri 131 passed; yeni entegrasyon testleri 2 passed; ortak entegrasyon testleri 6 passed (PR açıklaması).
- **Risk / not:** Testler mock LLM ile çalışır.
- **Limitation (rapor için):** -

## 2026-12-02 – pytest yardımcı fonksiyon toplama hatası

- **Sorun:** pytest, test dosyasındaki yardımcı fonksiyonu test olarak topluyordu.
- **Yapılan:** Yardımcı fonksiyon yeniden adlandırıldı.
- **Dosyalar:** `tests/test_developer_revision_flow.py`
- **Commit / PR:** a7f2246 / - (PR'sız, doğrudan main geçmişinde)
- **Test:** ?
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-01 – Developer ve Revision ajanlarının ilk sürümü

- **Sorun:** Projede gereksinim ve mimariden kod üreten ve test/review raporuna göre kodu düzelten ajanlar yoktu.
- **Yapılan:**
  - `agents/developer.py`: LLM'den `{"files": [...]}` JSON çıktısı, dosya yolu güvenliği ve çıktı doğrulaması.
  - `agents/revision.py`: test ve review raporlarına göre kod düzeltme.
  - Prompt'lar, Todo before/after örneği, test fixture'ları ve birim/flow testleri eklendi.
- **Dosyalar:** `agents/developer.py`, `agents/revision.py`, `prompts/developer.txt`, `prompts/revision.txt`, `examples/developer/todo/*`, `tests/fixtures/developer/*`, `tests/test_developer.py`, `tests/test_developer_revision_flow.py`, `tests/test_revision.py`
- **Commit / PR:** ef3a04d / - (PR'sız, doğrudan main geçmişinde)
- **Test:** ?
- **Risk / not:** Revision Agent daha sonra Zeynep Seray Uğur tarafından devralındı (`agents/revision.py` commit'leri 32ba473 ve c3b3840). Sonraki Revision değişiklikleri bu worklog'un kapsamı dışında.
- **Limitation (rapor için):** -
