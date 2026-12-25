# Tuval 2.2.0

Bu sürüm programı sadeleştiriyor ve çökme kurtarmasını sağlamlaştırıyor. Eski sürümler programın içinden güncellenir; ayarlar ve belgeler kalır.

**Düzeltmeler**
- Çökmeden kurtarılan belgede işaret eklemek ya da sayfa silmek hata veriyordu; düzeltildi.
- Bir işaret geri alınıp yerine başkası konduğunda kurtarma yedeği eski halde kalabiliyordu; düzeltildi.
- Parolalı belgelerin kurtarma yedeği güvenlik nedeniyle alınmaz; program artık bunu söyler.

**Daha sade menü**
- ☰ menüsünde günlük işler doğrudan görünür, kalanı "Tüm komutlar" altındadır. Eski düzen: Ayarlar → Görünüm → "Bütün menüleri doğrudan göster".

**Özellikler sayfası (Ayarlar → Özellikler)**
- Seyrek kullanılan özellikler tek tek açılıp kapatılır. Varsayılan olarak kapalı gelenler: otomasyon, form alanı oluşturma, Bates numaralandırma, erişilebilirlik denetimi ve proje dosyası (JSON).
- Kapalı bir özellik arama kutusunda (Ctrl+K) "Özelliği aç" olarak çıkar. Kayıtlı otomasyon akışınız varsa otomasyon açık kalır. Form doldurmak her zaman açıktır.

**Korumayı kaldır (Belge → Güvenlik ve gizlilik)**
- Açabildiğiniz bir PDF'in parolasız ve kısıtlamasız kopyasını kaydeder; özgün dosya korumalı kalır. Parola kırmaz: açma parolasını bilmediğiniz belge açılmaz.

**Bilinenler**
- Kurucu imzalı değil; Windows uyarırsa **Daha fazla bilgi → Yine de çalıştır**.
- Taranmış belgelerde kişisel veri bulucu OCR'a dayanır ve rakam atlayabilir; sonucu gözle kontrol edin.
