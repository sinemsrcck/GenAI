# AI asistanları için proje kuralları (DevCrew AI)

Bu dosya, bu repoda çalışan her AI asistanı (Claude, Codex, Cursor, Copilot, Gemini vb.) içindir.

## Worklog kuralı (zorunlu)

Bu repoda kod, prompt, test veya doküman değiştiren **her işin sonunda**, kullanıcı ayrıca istemese bile:

1. Kullanıcının dosyası olan `docs/worklog/<isim>.md` dosyasını aç. İsim, kullanıcının git kullanıcı adından veya sohbetten bellidir (zeynep, zehra, irem, sinem, ceren, elifnaz). Emin değilsen sor.
2. Dosyanın **en üstüne** yeni bir kayıt ekle. Eski kayıtları silme, değiştirme.
3. Şu formatı kullan, Türkçe ve kısa yaz:

```
## <YYYY-AA-GG> – <işin kısa adı>
- **Sorun:** Neyi çözdü?
- **Yapılan:** Ne değişti, 1-3 madde.
- **Dosyalar:** değişen dosyalar
- **Commit / PR:** <hash> / #<PR no> (yoksa "henüz commit edilmedi")
- **Test:** Çalışan testler ve sonuçları. Çalıştırılmadıysa "çalıştırılmadı" yaz.
- **Risk / not:** Bilinen yan etkiler, yarım kalan kısımlar.
- **Limitation (rapor için):** Yetişmeyen ya da bilerek ertelenen iş, tek cümle. Yoksa "-".
```

4. Sadece gerçekten gördüğün bilgileri yaz. Test sonucu, PR numarası ya da tarih uydurma; bilmediğin yere "?" koy.
5. API anahtarı, `.env` içeriği veya kişisel bilgi yazma.
6. Worklog yazarken sadece worklog dosyasını değiştir (asıl işin dosyaları zaten değişmiş olur).
7. Aynı kişinin birden fazla açık PR'ı varsa kayıtları tek PR'da topla; iki PR aynı dosyanın en üstünü değiştirirse conflict çıkar.
8. Kaydı kullanıcıya göster ve worklog'un güncellendiğini söyle. Commit ve push'u kullanıcı yapar.

Bu kuralı yalnızca kullanıcı açıkça "bu iş için worklog yazma" derse atla.
