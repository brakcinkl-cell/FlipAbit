"""Yetkili görünümü: yetkili şifresi + ürün giriş maliyetleri (KDV dahil).

Kullanıcı isteği 2026-12-01: yetkililer aynı uygulamada ürünlerin giriş
fiyatını görsün, müşteriler görmesin.

İKİ GİZLİ DEĞER de credentials/ altındaki dosyalardan okunur (git'e girmez -
bu depo HERKESE AÇIK, koda yazılmamalılar):
- credentials/yetkili_sifre.txt     : yetkili şifresi (dosyayı değiştirmek
  şifreyi değiştirir, açık yetkili oturumları düşer; sunucu yeniden
  başlatmaya gerek yok). Dosya yoksa/boşsa yetkili girişi kapalıdır.
- credentials/maliyet_sheet_url.txt : maliyet tablosunun CSV adresi
  (sütunlar: "Stok Kodu" = barkod, "Giris Maliyeti" = KDV dahil giriş fiyatı).

Maliyetler BİLEREK core/catalog_source.Product'a eklenmedi - katalog nesneleri
Wix senkronu ve müşteri sayfalarıyla ortak, maliyet oraya hiç karışmasın.
"""
import csv
import io
import logging
import threading
import time
from pathlib import Path

import requests

logger = logging.getLogger(__name__)

_KIMLIK_KLASORU = Path(__file__).resolve().parent.parent / "credentials"
SIFRE_DOSYASI = _KIMLIK_KLASORU / "yetkili_sifre.txt"
URL_DOSYASI = _KIMLIK_KLASORU / "maliyet_sheet_url.txt"

_STOK_KODU = "Stok Kodu"
_MALIYET = "Giris Maliyeti"

_TTL_SANIYE = 180
_HATA_SONRASI_BEKLEME_SANIYE = 60

_onbellek: dict[str, float] = {}
_sonraki_okuma = 0.0
_kilit = threading.Lock()


def _dosya_oku(yol: Path) -> str | None:
    try:
        return yol.read_text(encoding="utf-8-sig").strip() or None
    except OSError:
        return None


def yetkili_sifresi() -> str | None:
    return _dosya_oku(SIFRE_DOSYASI)


def _sayi(metin: str) -> float | None:
    """'195.80' (şu anki biçim) ya da Türkçe '1.195,80'."""
    metin = (metin or "").strip()
    if "," in metin:
        metin = metin.replace(".", "").replace(",", ".")
    try:
        deger = float(metin)
    except ValueError:
        return None
    return round(deger, 2) if 0 < deger < float("inf") else None


def _indir() -> dict[str, float]:
    url = _dosya_oku(URL_DOSYASI)
    if not url:
        raise RuntimeError(f"{URL_DOSYASI.name} yok ya da boş")
    yanit = requests.get(url, timeout=20)
    yanit.raise_for_status()
    yanit.encoding = "utf-8"
    okuyucu = csv.DictReader(io.StringIO(yanit.text))
    basliklar = okuyucu.fieldnames or []
    # Paylaşım kapatılırsa Google 200 ile bir giriş sayfası döner.
    if _STOK_KODU not in basliklar or _MALIYET not in basliklar:
        raise RuntimeError("maliyet tablosunda beklenen sütunlar yok (paylaşım ayarı değişmiş olabilir)")
    sonuc = {}
    for satir in okuyucu:
        kod = (satir.get(_STOK_KODU) or "").strip()
        deger = _sayi(satir.get(_MALIYET))
        if kod and deger is not None:
            sonuc[kod] = deger
    if not sonuc:
        raise RuntimeError("maliyet tablosu boş geldi")
    return sonuc


def maliyetler() -> dict[str, float]:
    """barkod -> giriş fiyatı. Okuma başarısız olursa son başarılı veri
    kullanılmaya devam eder; hiç veri yoksa boş sözlük (fiyat '—' görünür,
    sipariş verilemez - satış fiyatına ASLA düşülmez)."""
    global _onbellek, _sonraki_okuma
    with _kilit:
        if time.time() < _sonraki_okuma:
            return _onbellek
        try:
            _onbellek = _indir()
            _sonraki_okuma = time.time() + _TTL_SANIYE
        except Exception as hata:
            # URL log'a düşmesin diye hata metni yerine yalnız türü/kısa mesajı.
            ayrinti = str(hata) if isinstance(hata, RuntimeError) else type(hata).__name__
            logger.warning("maliyet: tablo okunamadı (%s), eldeki veri: %d satır", ayrinti, len(_onbellek))
            _sonraki_okuma = time.time() + _HATA_SONRASI_BEKLEME_SANIYE
        return _onbellek


def giris_fiyati(barkod: str) -> float | None:
    return maliyetler().get((barkod or "").strip())
