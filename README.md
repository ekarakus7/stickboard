# Masa Panosu

Windows masaüstünde duran günlük / haftalık / aylık post-it panosu.

## Kurulum (Windows 10/11)

Python kurmanıza gerek yok.

1. [Son sürümden](../../releases/latest) `MasaPanosu-Windows.zip` dosyasını indirin.
2. Zip'e sağ tıklayıp **Tümünü ayıkla** deyin.
3. Çıkan klasörde `kur.bat` dosyasına çift tıklayın.

Program imzalı olmadığı için Windows "Windows kişisel bilgisayarınızı korudu"
diyebilir: **Ek bilgi → Yine de çalıştır**.

Kurulunca Windows açılışında kendiliğinden başlar (menüden kapatılabilir).
Güncellemek için yeni zip'i indirip `kur.bat` dosyasını tekrar çalıştırın.

## Notlar nerede?

Yalnızca kendi bilgisayarınızda: `%APPDATA%\MasaPanosu\notlar.json`.
Program internete hiçbir şey göndermez.

## Kaynaktan çalıştırma

    pip install -r requirements.txt
    pythonw masa_panosu.pyw
