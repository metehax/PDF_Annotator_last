# Tuval

**PDF ve resimlerinizi tek bir tuval üzerinde düzenleyin.** Windows için, Türkçe, belgeler bilgisayarınızda kalır.

*(Eski adı: PDF Annotator. 1.x kullanıyorsanız program 2.0'a kendini günceller; belgeleriniz ve ayarlarınız kalır.)*

![Tuval: açık belgeler kart olarak, gruplar ve hazır akış](docs/tuval.png)

## Neler yapar?

| | |
|---|---|
| **Tuval** | Açık belgeler kart olur: taşıyın, gruplayın, yan yana açın, birleştirin. Klasörü sürükleyin, klasör kartı olarak dursun. |
| **Düzenleme** | Yazı ekleme ve var olan yazıyı değiştirme, çizim, vurgulama, damga, imza, yapışkan not, sayfa ekleme/silme/taşıma |
| **Gizleme** | Karartma ve bulanıklaştırma: altındaki yazı kaydederken kalıcı silinir. Aynı yer başka PDF'lere de uygulanabilir. TC kimlik no, IBAN, telefon gibi kişisel verileri bulur. |
| **Hazır akışlar** | Klasörü tuvale koyun, adımları kabloyla bağlayın, çalıştırın: döndür, damgala, numarala, sıkıştır, birleştir, klasöre kaydet. Özgün dosyalar değişmez. |
| **Karşılaştırma** | İki sürüm arasında ne değişmiş: eklenen, silinen, değişen yazılar ve görüntüler; PDF ya da HTML rapor |
| **Fotoğraflar** | Görsel Masası: çok sayıda fotoğrafı eleme, puanlama, tek tek döndürme, PDF'e çevirme |
| **Tarama ve OCR** | Fotoğraftan düzgün belge, taranmış sayfada yazı arama ve kopyalama (Türkçe ve İngilizce) |
| **Dönüştürme** | Word'e, Excel'e, resme; sıkıştırma, parola, filigran, sayfa numarası, form, dijital imza |
| **Telefon** | QR okutun, telefondaki fotoğraf ya da PDF aynı ağ üzerinden bilgisayara gelsin |

Aradığınız şeyin yerini bilmiyorsanız **Ctrl+K**'ya basıp yazın: "karart", "birleştir", "word"…

![Düzenleyici: karartma aracı](docs/duzenleyici.png)

## Kurulum

1. [**Son sürümü**](https://github.com/metehax/PDF_Annotator_last/releases/latest) açın, **Assets** altından `PDF-Annotator-Setup-<sürüm>.exe` dosyasını indirin.
2. Çift tıklayın. Program henüz imzalı olmadığı için Windows "bilinmeyen yayıncı" uyarısı verebilir: **Daha fazla bilgi → Yine de çalıştır**.
3. Başlat menüsünden **Tuval**'i açın.

Yönetici izni ve Python gerekmez. Kaldırmak için: Ayarlar → Uygulamalar → Tuval.
İndirdiğiniz dosyayı denetlemek isterseniz yanındaki `.sha256` dosyasındaki değerle karşılaştırın.

## İlk adımlar

1. Bir ya da birkaç dosyayı pencereye sürükleyin.
2. Karta çift tıklayın, belge düzenleyicide açılır. Alttaki altı düğme bütün araçları tutar.
3. **Ctrl+S** özgün dosyanın üzerine, **Ctrl+Shift+S** yeni dosyaya kaydeder. **Ctrl+Z** her şeyi geri alır.

## Bilmeniz gerekenler

- **Karartma kalıcıdır.** Kaydettikten sonra altındaki yazı geri getirilemez; özgün dosyanın bir kopyasını saklayın.
- **Taranmış belgelerde** kişisel veri bulucu OCR'ın okuduğuna dayanır ve rakam atlayabilir. Sonucu gözle kontrol edin.
- **İnternet:** Program yalnız yeni sürüm olup olmadığına bakmak için GitHub'a bağlanır (Ayarlar → Güncelleme'den kapatılır). Belgeleriniz gönderilmez.
- Yalnız Windows 10/11 (64 bit) desteklenir.

## Bireysel ve kurumsal sürüm

Bu depodaki sürüm bireysel kullanım içindir. Kurum içinde sunucudan çalıştırılan ayrı bir paket de derlenebilir:

| | Bireysel | Kurumsal |
|---|---|---|
| Kurulum | Kurucu (.exe) | Klasör / ZIP, kurulum yok |
| Otomatik güncelleme | Var | Yok; sorumlu kişi günceller |
| QR ile telefondan aktarma | Var | Yok |
| Diğer bütün özellikler | Var | Var |

## Geliştiriciler

```powershell
kur.bat          # sanal ortam, gereksinimler, OCR dil dosyaları
calistir.bat     # programı açar
```

Kod yapısı ve kararlar: [docs/GELISTIRICI.md](docs/GELISTIRICI.md) · Paketleme ve yayın: [docs/YAYIN.md](docs/YAYIN.md) · Sürüm notları: [docs/](docs/)

Testler: `pip install -r requirements-dev.txt`, sonra `python -m pytest`.

## Lisans

Tuval'in kaynak kodu [MIT](LICENSE) lisanslıdır. Hazır paketler PyMuPDF içerdiği için AGPL-3.0 koşullarıyla dağıtılır.
Ayrıntı ve kullanılan bileşenler: [docs/lisanslar/UCUNCU_TARAF.md](docs/lisanslar/UCUNCU_TARAF.md)
