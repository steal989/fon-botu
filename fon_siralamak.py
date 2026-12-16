#!/usr/bin/env python3
"""Günlük para piyasası fonu sıralama botu.

Veri: fonfiyat.com.tr / TEFAS (herkese açık, günlük güncellenir, anahtar gerekmez).

Kullanım:
    python fon_siralama.py --demo     # sahte veriyle test
    python fon_siralama.py            # gerçek veriyle sırala
    python fon_siralama.py --top 15   # ilk 15'i göster
Telegram için TELEGRAM_TOKEN ve TELEGRAM_CHAT_ID ortam değişkenleri.
"""
import argparse, json, os, sys, urllib.parse, urllib.request

URL = "https://fonfiyat.com.tr/v1/funds.json"
MIN_AUM = 50_000_000      # minimum fon büyüklüğü (TL)
MIN_INVESTORS = 100       # minimum yatırımcı sayısı
MAX_BAD_DAY = -0.10       # son gün getirisi bunun altındaysa (yüzde) elenir
# Sadece Vakıfbank'tan alabildiğin fonlarla sınırlamak istersen kodları yaz:
ALLOWED_CODES: set = set()


def fetch():
    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0 (fon-siralama-botu)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def num(v):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def analyze(funds):
    out = []
    for f in funds:
        if "para piyasas" not in (f.get("kategori") or "").lower().replace("ı", "i").replace("İ", "i") \
                and "PARA PİYASASI" not in (f.get("ad") or "").upper():
            continue
        if f.get("islem") is False:
            continue
        if ALLOWED_CODES and f.get("kod") not in ALLOWED_CODES:
            continue
        d, m1, m3, m6 = (num(f.get(k)) for k in ("gunluk", "getiri_1a", "getiri_3a", "getiri_6a"))
        aum, inv = num(f.get("buyukluk")) or 0, num(f.get("yatirimci")) or 0
        if None in (m1, m3, m6) or aum < MIN_AUM or inv < MIN_INVESTORS:
            continue
        if d is not None and d < MAX_BAD_DAY:
            continue
        # Aylık eşdeğer getiriler
        a1, a3, a6 = m1, m3 / 3, m6 / 6
        # Tutarlılık: son ay, 3 ay ve 6 ay ortalaması birbirine yakınsa fon istikrarlı
        instab = max(a1, a3, a6) - min(a1, a3, a6)
        trend = a1 - a6            # yakın dönem hızlanıyor mu yavaşlıyor mu
        gider = num(f.get("toplam_gider")) or 0
        score = 0.5 * a1 + 0.3 * a3 + 0.2 * a6 - 0.5 * instab - 0.01 * gider
        out.append(dict(code=f["kod"], name=f.get("ad", ""), d=d, m1=m1, m3=m3, m6=m6,
                        yb=num(f.get("getiri_yb")), y1=num(f.get("getiri_1y")),
                        aum=aum, inv=inv, instab=instab, trend=trend, score=score,
                        date=f.get("tarih", "")))
    return sorted(out, key=lambda x: x["score"], reverse=True)


def p(v):
    return "  -  " if v is None else f"{v:5.2f}%"


def report(ranked, top):
    if not ranked:
        return "Kriterlere uyan para piyasası fonu bulunamadı."
    date = ranked[0]["date"]
    L = [f"{date} Günün Para Piyasası Fonu Sıralaması", "=" * 40]
    for i, x in enumerate(ranked[:top], 1):
        tag = "  << EN İYİSİ - AL" if i == 1 else ("  << Güçlü aday" if i <= 3 else "")
        L.append(f"{i}. {x['code']} {x['name'][:38]}{tag}")
        L.append(f"   Gün {p(x['d'])} | 1A {p(x['m1'])} | 3A {p(x['m3'])} | 6A {p(x['m6'])} | 1Y {p(x['y1'])}")
        L.append(f"   Büyüklük {x['aum']/1e9:.2f} milyar TL | {int(x['inv'])} yatırımcı | "
                 f"{'ivmeli' if x['trend'] > 0.05 else ('yavaşlıyor' if x['trend'] < -0.15 else 'stabil')}")
    if len(ranked) > 3:
        w = ranked[-1]
        L += ["-" * 40, f"EN ZAYIFI: {w['code']} {w['name'][:38]} (1A {p(w['m1'])})"]
    L.append(f"Toplam {len(ranked)} fon değerlendirildi.")
    L.append("Not: Yatırım tavsiyesi değildir; geçmiş getiri geleceği garanti etmez.")
    return "\n".join(L)


def telegram(text):
    tok, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        return
    for i in range(0, len(text), 4000):
        data = urllib.parse.urlencode({"chat_id": chat, "text": text[i:i + 4000]}).encode()
        urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data=data, timeout=30)


def demo():
    import random
    random.seed(3)
    res = []
    for n in range(12):
        base = random.uniform(2.4, 3.3)
        res.append(dict(kod=f"DM{n:02d}", ad=f"DEMO PARA PİYASASI FONU {n}", tip="YAT", tarih="2026-12-16",
                        gunluk=random.uniform(0.05, 0.14), getiri_1a=base, getiri_3a=base * 3 + random.uniform(-1, 1),
                        getiri_6a=base * 6 + random.uniform(-2, 2), getiri_1y=base * 12, getiri_yb=base * 11.5,
                        buyukluk=random.uniform(1e8, 5e9), yatirimci=random.randint(500, 9000),
                        kategori="Para Piyasası Şemsiye Fonu", islem=True, toplam_gider=3.5))
    res.append(dict(kod="HSS", ad="DEMO HİSSE FONU", kategori="Hisse Senedi Fonu", islem=True))
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--top", type=int, default=10)
    a = ap.parse_args()
    try:
        data = demo() if a.demo else fetch()
        text = report(analyze(data), a.top)
    except Exception as e:  # hata olursa da telefona haber ver
        text = f"Fon botu hata verdi: {type(e).__name__}: {e}"
        print(text); telegram(text); sys.exit(1)
    print(text); telegram(text)


if __name__ == "__main__":
    main()
