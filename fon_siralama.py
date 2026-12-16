#!/usr/bin/env python3
"""Günlük para piyasası fonu sıralama botu (TEFAS verisi).

Kullanım:
    python fon_siralama.py              # TEFAS'tan veri çekip sıralar
    python fon_siralama.py --demo       # sahte veriyle test
    python fon_siralama.py --top 10     # ilk 10'u göster
Opsiyonel Telegram: TELEGRAM_TOKEN ve TELEGRAM_CHAT_ID ortam değişkenlerini ayarla.
"""
import argparse, datetime as dt, json, math, os, random, statistics, sys
import urllib.parse, urllib.request

API = "https://www.tefas.gov.tr/api/DB/BindHistoryInfo"
PERIODS = {"1G": 1, "1H": 7, "1A": 30, "3A": 90, "6A": 180, "1Y": 365}
MAX_VOL = 0.0035   # günlük getiri std sapması üst sınırı (düşük risk filtresi, ~risk 1-2)
MIN_AUM = 50_000_000  # minimum fon büyüklüğü (TL)
# Sadece Vakıfbank'tan alınabilen fonlarla sınırlamak istersen kodları buraya yaz:
ALLOWED_CODES: set = set()


def fetch(start: dt.date, end: dt.date):
    body = urllib.parse.urlencode({
        "fontip": "YAT", "sfontur": "", "fonkod": "", "fongrup": "",
        "bastarih": start.strftime("%d.%m.%Y"), "bittarih": end.strftime("%d.%m.%Y"),
        "fonturkod": "", "fonunvantip": "", "kurucukod": "",
    }).encode()
    req = urllib.request.Request(API, data=body, headers={
        "User-Agent": "Mozilla/5.0", "Referer": "https://www.tefas.gov.tr/TarihselVeriler.aspx",
        "X-Requested-With": "XMLHttpRequest"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)["data"]


def to_date(v):
    if isinstance(v, (int, float)) or str(v).isdigit():
        return dt.datetime.utcfromtimestamp(int(v) / 1000).date()
    return dt.datetime.strptime(str(v)[:10], "%d.%m.%Y").date() if "." in str(v) else dt.date.fromisoformat(str(v)[:10])


def build_series(rows):
    funds = {}
    for r in rows:
        title = r["FONUNVAN"].upper().replace("İ", "I")
        if "PARA PIYASASI" not in title:
            continue
        f = funds.setdefault(r["FONKODU"], {"name": r["FONUNVAN"], "px": {}, "aum": 0})
        d = to_date(r["TARIH"])
        f["px"][d] = float(r["FIYAT"])
        f["aum"] = float(r.get("PORTFOYBUYUKLUGU") or f["aum"])
    return funds


def analyze(funds, today):
    out = []
    for code, f in funds.items():
        if ALLOWED_CODES and code not in ALLOWED_CODES:
            continue
        days = sorted(f["px"])
        if len(days) < 30:
            continue
        px = [f["px"][d] for d in days]
        rets = [px[i] / px[i - 1] - 1 for i in range(1, len(px))]
        last = days[-1]
        per = {}
        for k, n in PERIODS.items():
            target = last - dt.timedelta(days=n)
            base = [d for d in days if d <= target]
            per[k] = (px[-1] / f["px"][base[-1]] - 1) if base else None
        recent = rets[-90:]
        vol = statistics.pstdev(recent)
        worst = min(recent)
        peak, mdd = px[0], 0.0
        for p in px[-90:]:
            peak = max(peak, p); mdd = min(mdd, p / peak - 1)
        ann30 = ((1 + per["1A"]) ** (365 / 30) - 1) if per["1A"] is not None else None
        out.append(dict(code=code, name=f["name"], aum=f["aum"], per=per, vol=vol,
                        worst=worst, mdd=mdd, ann30=ann30, last=last))
    return out


def rank(items):
    ok = [x for x in items if x["vol"] <= MAX_VOL and x["aum"] >= MIN_AUM
          and x["per"]["1A"] is not None and x["per"]["3A"] is not None]
    for x in ok:
        # Getiri ağırlıklı (1A %50, 3A %30, 1H %20) - risk cezası (oynaklık + en kötü gün)
        ret = 0.5 * x["per"]["1A"] + 0.3 * (x["per"]["3A"] / 3) + 0.2 * ((x["per"]["1H"] or 0) * 4)
        x["score"] = ret / (x["vol"] + 1e-6) * 0.0001 + ret * 100 - abs(x["worst"]) * 50
    return sorted(ok, key=lambda x: x["score"], reverse=True)


def pct(v):
    return "  -  " if v is None else f"{v*100:5.2f}%"


def report(ranked, top):
    today = dt.date.today().strftime("%d.%m.%Y")
    L = [f"{today} Günün Para Piyasası Fonu Sıralaması", "=" * 60]
    for i, x in enumerate(ranked[:top], 1):
        tag = "EN İYİSİ - AL" if i == 1 else ("Güçlü aday" if i <= 3 else "")
        L.append(f"{i:>2}. {x['code']}  {x['name'][:45]}  {tag}")
        L.append("    " + " | ".join(f"{k}:{pct(x['per'][k])}" for k in PERIODS)
                 + f" | 30g yıllık:{pct(x['ann30'])} | oynaklık:{x['vol']*100:.3f}%")
    if len(ranked) > 3:
        w = ranked[-1]
        L += ["-" * 60, f"EN ZAYIFI: {w['code']} {w['name'][:45]} (1A {pct(w['per']['1A'])})."]
    L.append("Not: Yatırım tavsiyesi değildir; geçmiş getiri geleceği garanti etmez.")
    return "\n".join(L)


def telegram(text):
    tok, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        return
    data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data=data, timeout=30)


def demo_rows():
    random.seed(1)
    rows, end = [], dt.date.today()
    for n in range(12):
        px = 1.0; mu = random.uniform(0.0010, 0.0016); sd = random.uniform(0.0001, 0.0050)
        for i in range(400, -1, -1):
            px *= 1 + random.gauss(mu, sd)
            rows.append({"TARIH": (end - dt.timedelta(days=i)).strftime("%d.%m.%Y"), "FONKODU": f"DM{n:02d}",
                         "FONUNVAN": f"DEMO PARA PİYASASI FONU {n}", "FIYAT": px, "PORTFOYBUYUKLUGU": 2e9})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true"); ap.add_argument("--top", type=int, default=10)
    a = ap.parse_args()
    today = dt.date.today()
    rows = demo_rows() if a.demo else fetch(today - dt.timedelta(days=400), today)
    text = report(rank(analyze(build_series(rows), today)), a.top)
    print(text); telegram(text)


if __name__ == "__main__":
    main()
