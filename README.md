# Panom — pano geçmişi ve hazır metinler

Kopyaladığınız her şeyi (metin, Excel tablosu, resim, dosya) saklar; **Ctrl+Shift+V** ile aranabilir
geçmişten seçip o an çalıştığınız programa yapıştırır. Hazır metinler kısayolla gelir: `;imza` yazınca imzanız yazılır.
Tamamen bilgisayarda çalışır; hiçbir veri dışarı gönderilmez.

## Kurulum
`Panom.exe`'ye çift tıklayın. Panom kendini `%LOCALAPPDATA%\Programs\Panom` klasörüne kurar, masaüstüne ve
Başlat menüsüne kısayol koyar, Windows **Ayarlar → Uygulamalar** listesine eklenir. Yönetici izni gerekmez.
Yeni sürümün exe'sini açmak güncelleme yapar (eski sürüm kapatılır, verileriniz korunur).
Kaldırmak: Ayarlar → Uygulamalar → Panom → Kaldır, ya da Panom penceresi → Ayarlar → Kaldır.

## Kullanım
- **Ctrl+Shift+V** → hızlı seçim penceresi. Yazarak arayın (Türkçe karakter fark etmez).
  - `Enter` yapıştır · `Shift+Enter` düz metin olarak · `Ctrl+1…9` hızlı seçim
  - `Tab` sekme değiştir (Geçmiş / Hazır metinler / Sabitlenenler / Resimler)
  - `Ctrl+P` sabitle (sabitlenenler hiç silinmez) · `Ctrl+Del` sil · `Esc` kapat
- **Hazır metin kısayolları**: Herhangi bir programda `;tsk`, `;imza` gibi kısayolu yazın, metin gelir.
  Değişkenler: `{tarih}` `{saat}` `{gün}` `{ay}` `{yıl}` `{pano}`
- **Panom penceresi**: saatin yanındaki simgeye tıklayın. Geçmişte arama, tablo/resim önizleme,
  hazır metin düzenleme, dışa/içe aktarma (iş arkadaşınızla paylaşmak için) ve ayarlar.
- Kapatmak: simgeye sağ tık → **Çıkış**. (Pencereyi kapatmak Panom'u kapatmaz.)

## Diğer özellikler
- **Ekran görüntüleri aranabilir:** Resimdeki yazı Windows'un yerel yazı tanımasıyla okunur ve aranır; resme pencere
  başlığından ya da içindeki yazıdan ad verilir. Ctrl+Shift+V'de `Ctrl+T` resimdeki yazıyı yapıştırır.
- **Filtreler:** Tarih (bugün, dün, bu hafta, bu ay, geçen ay, son 3 ay, 3 aydan eski) ve program (Excel, Chrome…).
- **Dönüştür ve kopyala:** BÜYÜK/küçük harf (Türkçe kurallarıyla), boşluk temizleme, satırları birleştirme,
  tekrarları silme, sıralama, SQL `IN ('a','b')` listesi, virgülle ayırma.
- **Hazır metinlerde sorulan alanlar:** `Sayın {sor:Müşteri adı}` → kullanırken sorulur, yazdığınız yerleşir.

- **Otomatik yedek:** Hazır metinler her gün `%LOCALAPPDATA%\Panom\yedekler` klasörüne yedeklenir (son 14 gün).
  Geri yüklemek: Hazır metinler → İçe aktar → yedek dosyasını seçin. Ayarlar'da "Şimdi yedekle" düğmesi var.
  Pano geçmişi gizlilik nedeniyle yedeklenmez.

- **Konuşur gibi arama:** `geçen hafta excelden fatura`, `3 gün önce chrome`, `kasım ayında teklif`; yazım hatası düzeltilir.
- **Akıllı eylemler (Alt+1…9):** tutarı yazıyla, KDV, IBAN/VKN doğrulama, vade ve iş günü, SQL biçimlendirme.
- **Toplu metin:** Excel tablosunun her satırı için şablondan ayrı metin.

## Gizlilik
- Şifre, kart numarası, TC kimlik no gibi görünen kopyalar varsayılan olarak **diske hiç yazılmaz**,
  yalnızca bellekte 1 dakika tutulur (Ayarlar'dan "hiç kaydetme" seçilebilir).
- Şifre yöneticilerinden (KeePass, 1Password, Bitwarden…) gelen kopyalar kaydedilmez.
- Kısayol genişletme için yalnızca son yazılan ~48 karakter bellekte tutulur; tuş kaydı saklanmaz.
- Veriler: `%LOCALAPPDATA%\Panom\pano.db`

## Geliştirme
- Çalıştırma: `Panom.bat` (Python 3.10+; ek paket gerekmez, yalnızca standart kütüphane)
- Exe: `build.bat` → `Arkadasa gonder\Panom.exe`
- Simge: `python araclar/ikon_uret.py`
