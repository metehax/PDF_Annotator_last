# Yayın adımları (GitHub)

1. `src/appinfo.py` → `VERSION` değerini artır (ör. `1.0.1`). `UPDATE_URL` bir kez ayarlanır:
   `https://api.github.com/repos/<sahip>/<depo>/releases/latest` (herkese açık depo; özel depoda kimlik doğrulamasız çalışmaz)
   ya da `https://github.com/<sahip>/<depo>/releases/latest/download/latest.json`.
2. `build.bat` → `dist\PDF-Annotator-Setup-<sürüm>.exe` (+ SHA-256 yazdırır).
3. `python tools\make_release.py --notes docs\surum_notlari_<sürüm>.md` → `dist\latest.json` ve `.sha256`.
4. GitHub'da **yeni Release** aç: etiket `v<sürüm>`; kurucuyu, `latest.json`'u ve `.sha256` dosyasını yükle; notları açıklamaya yaz.
5. Çalışan sürümler Release'i (açılışta ya da Yardım → Güncellemeleri denetle) bulur, notları gösterir, SHA-256'yı doğrulayıp kurar.

Güvenlik: yalnızca HTTPS; SHA-256 eşleşmezse indirilen dosya silinir. Kurucu imzalı değilse SmartScreen uyarısı çıkar (README).

## Kurumsal paket

1. `build.bat kurumsal` → `dist_kurumsal\PDF-Annotator-Kurumsal-<sürüm>.zip` ve `.sha256`. Betik, pakette QR aktarımı ve tünel
   modüllerinin olmadığını, güncelleme adresinin boş olduğunu ve `KURUMSAL.txt`'yi denetler; biri tutmazsa ZIP üretmez.
2. ZIP yalnız kurumsal (özel) depoda `v<sürüm>` etiketiyle yayınlanır. Genel kurucu oraya, kurumsal ZIP buraya yüklenmez.
