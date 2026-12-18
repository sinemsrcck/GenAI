# Zehra – İş Günlüğü

Yeni kayıtlar en üstte. Kaynak: git geçmişi ve oturum notları. "?" = bilgi yok, doğrulanacak.

## PR review / merge
Benim kodum değil; sadece birleştirdiğim PR'lar.
- Başkalarının PR'ları: #12 (sinem/developer-agent), #43 (elifnaz), #52 (ceren/feature-qa-scope-fix), #55 (ceren/update-manager-features-docs), #57 (elifnaz), #67 (elifnaz).
- Kendi dallarımın PR'ları: #1, #2, #3, #4, #5, #9, #10, #15, #16, #42, #45, #46, #51, #53, #63, #69 (aşağıdaki kayıtlarda).
- Dallara `main` birleştirme (güncelleme) commit'leri: 40e1d0f, 2f6bc12, b5dca51, 3bbb34b.
- Her PR için şema uyumu kontrolünün ayrıntısı git'te görünmüyor: ?

## 2026-12-18 – Manager: sabit veri, ekran formatı, alan başına boş-alan kriteri
- **Sorun:** Quizora koşusunda soru/şık listesi `description`'a taşınmadı, "%" formatı belirsizdi ve zorunlu alanlar tek kritere birleştirildi.
- **Yapılan:**
  - `prompts/manager.txt`: yeni "Fixed data:" kuralı; "Counts" kuralına ekran formatı cümlesi; "Required fields" kuralına alan başına ayrı boş-alan kriteri cümlesi.
  - `tests/test_manager.py`'a prompt testi.
  - Sinem'in incelemesiyle: format kuralına "kullanıcı farklı format isterse" istisnası.
- **Dosyalar:** `prompts/manager.txt`, `tests/test_manager.py`
- **Commit / PR:** 2db7c60 + bu düzeltme / #79 (merge edilmedi)
- **Test:** `python -m pytest tests/test_manager.py -q` → 84 passed (inceleme düzeltmesinden sonra).
- **Risk / not:** Şema değişikliği yok. Kriter sayısı artabilir ("12 to 20 criteria" ile gerilim).
- **Limitation (rapor için):** Gerçek LLM ile henüz doğrulanmadı.

## 2026-12-18 – Başarısız/durdurulmuş koşuların dosyalarını kaydetme
- **Sorun:** Başarısız veya durdurulmuş koşuların dosyaları kaydedilmiyordu (Elifnaz'ın görevi, onun onayıyla ben yaptım).
- **Yapılan:**
  - `app.py`'de başarı yolu `_export_application`'a taşındı.
  - Başarısız/durdurulmuş koşularda dosyalar `application/` altına yazılıyor ve ayrı partial ZIP indirilebiliyor.
- **Dosyalar:** `app.py`, `tests/test_streamlit_ui.py`
- **Commit / PR:** aac083c / #75 (merge edildi, 5e65aff)
- **Test:** `test_streamlit_ui` 19 passed; `main` ile birlikte full suite 940 passed, 2 skipped.
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-18 – LLM varsayılan timeout 120
- **Sorun:** Varsayılan LLM timeout'u 30 sn idi (Ceren'in görevi, onun yerine ben yaptım).
- **Yapılan:**
  - `core/llm.py` ve `.env.example`'da 30 → 120.
  - Retry etkisi `.env.example` ve `docs/orchestration.md`'de açıklandı; yeni test.
  - Retry/fallback akışı incelendi, değişiklik gerekmedi.
- **Dosyalar:** `core/llm.py`, `.env.example`, `docs/orchestration.md`, `tests/test_llm.py`
- **Commit / PR:** 960085f / #72 (merge edildi, f631ab5)
- **Test:** `test_llm` + `test_orchestrator` 143 passed; full suite 888 passed, 2 skipped.
- **Risk / not:** Daha uzun timeout, retry'larla birlikte bekleme süresini uzatabilir.
- **Limitation (rapor için):** -

## 2026-12-18 – Architect: tekrarlanan öğe metni + isteğe bağlı gösterilen kontroller
- **Sorun:** Tekrarlanan öğelerden (cevap seçeneği, sekme) belirli birini seçmek için QA'nın ayırt edici bir ipucu yoktu; sekme/modal açan kontroller için test id kuralı yoktu.
- **Yapılan:**
  - Kural 6'nın sonuna: bir öğeyi gösterdiği metinle seçmek gerekiyorsa her öğenin kendine özgü görünür metni olur.
  - Yeni kural 15: sekme/modal/ekranı açan, kapatan, değiştiren her kontrole test id; içindeki öğeyi kullanan kriter, onu gösteren kontrolün id'sini de `design.criteria_coverage`'a yazar. Kapsayıcıya id istenmez (kural 8 ile uyumlu).
  - `tests/test_architect.py`'a iki prompt testi (boşluk normalize edilerek aranıyor).
  - Sinem'in incelemesiyle: sabit sekme/rol butonları ayrı test id, kural 7'ye metinle seçme yeteneği, kural 15'e kapatma/iptal kontrolü.
- **Dosyalar:** `prompts/architect.txt`, `tests/test_architect.py`
- **Commit / PR:** 84cced8 + bu yeni commit / #70 (merge edilmedi)
- **Test:** `python -m pytest tests/test_architect.py -q` → 47 geçti, 12 subtest geçti (inceleme düzeltmelerinden sonra). Başka test çalıştırılmadı.
- **Risk / not:** Şema değişikliği yok. Prompt değişikliği; Architect çıktısına etkisi gerçek LLM ile ölçülmedi.
- **Limitation (rapor için):** Gerçek LLM ile denenmedi.

## 2026-12-18 – Manager zorunlu alanlar kuralı: merge edildi (#69)
- **Sorun:** Aşağıdaki 17 Aralık "9f" kaydındaki işin son durumu: o kayıt "commit edilmedi" diyordu, artık main'de.
- **Yapılan:**
  - Manager `prompts/manager.txt`'e "Required fields" kuralı ve `tests/test_manager.py`'a prompt testi (ayrıntı aşağıdaki 9f kaydında).
  - Aynı commit `docs/worklog/zehra.md` dosyasını da ekledi.
- **Dosyalar:** `prompts/manager.txt`, `tests/test_manager.py`, `docs/worklog/zehra.md`
- **Commit / PR:** 86992a3 / #69 (merge: 67ce23d)
- **Test:** `python -m pytest tests/test_manager.py -q` → 83 geçti (18 Ara, bu oturumda çalıştırıldı).
- **Risk / not:** Gerçek LLM doğrulama koşusu henüz yapılmadı; canlı koşuda doğrulanacak (16.00–18.00 arası Sinem'in son canlı koşusu, StudySpace + Library).
- **Limitation (rapor için):** Gerçek LLM doğrulaması henüz yapılmadı, canlı koşuda doğrulanacak; kriter sayısındaki artışın etkisi o zamana kadar bilinmiyor.

## 2026-12-17 – Manager zorunlu alanlar kuralı (9f)
- **Sorun:** İstek "başlık, ders adı, tarih zorunlu" dese de Manager yalnızca boş başlık kriteri üretiyordu.
- **Yapılan:**
  - `prompts/manager.txt`'e "Required fields" kuralı: her zorunlu metin/tarih alanı için, ekleme ve düzenleme formunda ayrı boş-girdi kriteri; sabit seçenekli select için gerekmez.
  - `tests/test_manager.py`'a prompt testi.
- **Dosyalar:** `prompts/manager.txt`, `tests/test_manager.py` (Ceren'in dosyaları, onayıyla)
- **Commit / PR:** #69 ile merge edildi, 86992a3 / 67ce23d
- **Test:** ilgili testler 218 geçti, 2 atlandı (oturum notuna göre); bu oturumda yeniden çalıştırılmadı.
- **Risk / not:** Kriter sayısı artabilir ("12 to 20 criteria" ile gerilim). Gerçek LLM doğrulama koşusu yapılmadan main'e alınmamalı. Şema değişikliği yok.
- **Limitation (rapor için):** Gerçek LLM ile doğrulanmadı.

## 2026-12-17 – Manager görsel tercihleri requirements'a taşıma
- **Sorun:** Kullanıcının renk/stil istekleri requirements'a girmediği için Developer CSS aşaması boş tercih alıyordu.
- **Yapılan:**
  - `prompts/manager.txt`'e "Visual preferences" kuralı (kullanıcının sözleriyle `description`'a, kabul kriterine çevrilmez).
  - Prompt testi ve `docs/contracts.md`'ye iki satır.
- **Dosyalar:** `prompts/manager.txt`, `tests/test_manager.py`, `docs/contracts.md`
- **Commit / PR:** 4605dbf / #63
- **Test:** ilgili testler 217 geçti, 2 atlandı (oturum notuna göre).
- **Risk / not:** Şema değişikliği yok.
- **Limitation (rapor için):** Gerçek LLM ile denenmedi.

## 2026-12-15 – contracts.md: assert_any_text / assert_no_text
- **Sorun:** Yeni QA adım türleri sözleşmede yoktu.
- **Yapılan:**
  - `assert_any_text` ve `assert_no_text` belgelendi, ek açıklama satırları eklendi.
- **Dosyalar:** `docs/contracts.md`
- **Commit / PR:** 5b987af, 6ec8c80 / #53
- **Test:** yalnızca doküman; çalıştırılmadı.
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-14 – Manager `features` üretiyor (9b)
- **Sorun:** Manager çok özellikli istekler için `features` alanını doldurmuyordu (dolu `features` reddediliyordu).
- **Yapılan:**
  - `agents/manager.py`'daki reddi kaldırdım; prompt'a özellik planı kuralları ve örnekler.
  - `TestEndToEnd`'e özellik bazlı mock uçtan uca test; `docs/contracts.md` güncellendi.
- **Dosyalar:** `agents/manager.py`, `prompts/manager.txt`, `docs/contracts.md`, `tests/test_manager.py`, `tests/test_integration.py`
- **Commit / PR:** cd96d40 / #53
- **Test:** ilgili testler 285 geçti, 2 atlandı (oturum notuna göre).
- **Risk / not:** Varsayılan 300 sn bütçe yetmeyebilir; Zeynep'in deneyi bitmeden main'e alınmaması notu vardı: birleşme sırası ?
- **Limitation (rapor için):** Gerçek LLM ile denenmedi.

## 2026-12-13 – Manager ve Architect prompt sıkılaştırma
- **Sorun:** Gereksinim kaybı, sayfa yapısının view switch'e dönüşmesi, rol ve gezinme kriterlerinin eksikliği.
- **Yapılan:**
  - Manager: alanlar, tek kesin sonuç, her formda geçersiz girdi, istenen yapı aynen korunur vb. kurallar.
  - Architect: script `purpose`'unda sayfa adları, CSS `depends_on`; gezinme test id'leri `criteria_coverage`'da.
- **Dosyalar:** `prompts/manager.txt`, `prompts/architect.txt`, `docs/contracts.md`, `tests/test_manager.py`, `tests/test_architect.py`
- **Commit / PR:** 2a9630f / #51
- **Test:** 736 geçti, 2 atlandı (oturum notuna göre).
- **Risk / not:** Açık: bazı kriterlerde birim karışıklığı ve "or" kullanımı, rol kriterinde `criteria_coverage` boş kalabiliyor.
- **Limitation (rapor için):** Developer/QA ile uçtan uca koşu 503 ve zaman aşımı yüzünden tamamlanamadı.

## 2026-12-13 – Manager gereksinim kapsama kuralları + tek yeniden deneme
- **Sorun:** Manager istekteki gereksinimleri sessizce düşürüyordu.
- **Yapılan:**
  - Prompt'a kapsama kuralları ve kütüphane örneği.
  - Doğrulama hatasında tek yeniden deneme.
- **Dosyalar:** `agents/manager.py`, `prompts/manager.txt`, `docs/contracts.md`, `tests/test_manager.py` (Ceren'in dosyaları, onayıyla)
- **Commit / PR:** 4bda799 / #46
- **Test:** ?
- **Risk / not:** -
- **Limitation (rapor için):** Gerçek LLM ile denenmedi.

## 2026-12-13 – Architect çok sayfa planı + kriter kapsama
- **Sorun:** Architect çok sayfalı uygulamaları ve kabul kriteri kapsamasını planlayamıyordu.
- **Yapılan:**
  - En fazla 10 dosya, çok sayfada `pages` zorunlu, `design.criteria_coverage`, `depends_on`.
  - Doğrulama hatasında tek yeniden deneme; yeni örnekler (catalog).
- **Dosyalar:** `agents/architect.py`, `prompts/architect.txt`, `docs/contracts.md`, `examples/architect/*`, `tests/test_architect.py`
- **Commit / PR:** d6cb0c5 / #45
- **Test:** 673 geçti, 2 atlandı (oturum notuna göre).
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-13 – Şemaya opsiyonel çok sayfa/özellik alanları
- **Sorun:** Şema çok sayfalı ve özellik bazlı üretimi taşıyamıyordu.
- **Yapılan:**
  - `requirements.features`, `PlannedFile.depends_on`, `architecture.pages`, `TestError.paths` (hepsi opsiyonel).
  - `paths`/`goto` için güvenli yol kontrolü; `docs/contracts.md` ve testler.
- **Dosyalar:** `core/schemas.py`, `docs/contracts.md`, `tests/test_schemas.py`
- **Commit / PR:** d30d684 / #42
- **Test:** 659 geçti, 2 atlandı (oturum notuna göre).
- **Risk / not:** Şema değişikliği (opsiyonel alanlar, geriye uyumlu); ekibe duyuru yapıldı mı: ?
- **Limitation (rapor için):** -

## 2026-12-07 – test_integration.py güncellemesi
- **Sorun:** ?
- **Yapılan:**
  - `tests/test_integration.py`'de 35 satır eklendi, 3 silindi; içeriği commit mesajından anlaşılmıyor: ?
- **Dosyalar:** `tests/test_integration.py`
- **Commit / PR:** 3c335b7 / ? (main'de, PR numarası git'ten çıkmıyor)
- **Test:** ?
- **Risk / not:** ?
- **Limitation (rapor için):** ?

## 2026-12-05 – test_schemas.py Python 3.9 uyumu
- **Sorun:** Python 3.9'da `tests/test_schemas.py` import edilemiyordu (İrem bildirdi).
- **Yapılan:**
  - `from __future__ import annotations` eklendi.
- **Dosyalar:** `tests/test_schemas.py`
- **Commit / PR:** bcc3913 / #16
- **Test:** ?
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-05 – requirements.txt: playwright + pytest
- **Sorun:** Runner ve tarayıcı testleri için bağımlılıklar listede yoktu.
- **Yapılan:**
  - `requirements.txt`'e iki satır eklendi.
- **Dosyalar:** `requirements.txt`
- **Commit / PR:** b78ce0f / #15
- **Test:** çalıştırılmadı (?)
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-04 – Uçtan uca testler (mock + gerçek LLM)
- **Sorun:** Tüm boru hattını doğrulayan test yoktu.
- **Yapılan:**
  - `TestEndToEnd`: sahte LLM rol cümlesine göre yönlendirilir; `DEVCREW_E2E_REAL=1` ile gerçek LLM testi.
  - `run_project` gelene kadar atlanacak şekilde yazıldı.
- **Dosyalar:** `tests/test_integration.py`
- **Commit / PR:** b76f60c / #10
- **Test:** ?
- **Risk / not:** Prompt rol cümlesi değişirse `ROUTES` güncellenmeli.
- **Limitation (rapor için):** -

## 2026-12-04 – Ortak yol güvenliği ve required_test_ids sözleşmesi
- **Sorun:** Her ajan kendi yol kontrolünü yazıyordu; Manager→Architect test id aktarımı sözleşmede yoktu.
- **Yapılan:**
  - `check_safe_path` (mutlak yol, `..`, `:`, Windows ayrılmış adları vb.) ortaklaştırıldı.
  - `requirements.required_test_ids` ve Architect'te bunların aynen korunması.
- **Dosyalar:** `core/schemas.py`, `agents/architect.py`, `prompts/architect.txt`, `docs/contracts.md`, `tests/test_architect.py`, `tests/test_schemas.py`
- **Commit / PR:** 9cc9226 / #9
- **Test:** ?
- **Risk / not:** Şema değişikliği.
- **Limitation (rapor için):** -

## 2026-12-03 – Architect prompt sıkılaştırma
- **Sorun:** Tekrarlanan test id'leri ve QA'nın kontrol edemeyeceği öğeler.
- **Yapılan:**
  - Prompt'a ilgili kurallar (10 satır) ve test.
- **Dosyalar:** `prompts/architect.txt`, `tests/test_architect.py`
- **Commit / PR:** 544962f / #5
- **Test:** ?
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-03 – test_integration.py iskeleti
- **Sorun:** Modül sahipleri için ortak entegrasyon test iskeleti yoktu.
- **Yapılan:**
  - Her modül sahibi için bir `TestCase` sınıfı; yazılmamış modüller atlanır.
- **Dosyalar:** `tests/test_integration.py`
- **Commit / PR:** 1c875f3 / #3 ve #4 (aynı commit iki PR'da göründü)
- **Test:** ?
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-03 – Architect ajanı + data-testid sözleşmesi
- **Sorun:** Mimari katmanı ve test id sözleşmesi yoktu.
- **Yapılan:**
  - `agents/architect.py`, `prompts/architect.txt`, örnek çıktı (todo).
  - `tests/test_architect.py` (130 satır).
- **Dosyalar:** `agents/architect.py`, `prompts/architect.txt`, `examples/architect/todo_architecture.json`, `tests/test_architect.py`
- **Commit / PR:** 331f352 / #2
- **Test:** ?
- **Risk / not:** -
- **Limitation (rapor için):** -

## 2026-12-03 – Ortak Pydantic şemaları ve contracts.md
- **Sorun:** Ajanlar arası veri için tek kaynak yoktu.
- **Yapılan:**
  - `core/schemas.py` (Pydantic v2, `extra="forbid"`, `validate_output`, `SCHEMAS`).
  - `docs/contracts.md` ve `tests/test_schemas.py`; `requirements.txt` satırı.
- **Dosyalar:** `core/schemas.py`, `docs/contracts.md`, `tests/test_schemas.py`, `requirements.txt`
- **Commit / PR:** 4029067 / #1
- **Test:** ?
- **Risk / not:** -
- **Limitation (rapor için):** -
