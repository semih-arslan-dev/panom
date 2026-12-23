# -*- coding: utf-8 -*-
"""
Panom - pano gecmisi ve hazir metinler (Kopyala-Yapistir asistani).

- Kopyalanan her seyi saklar: metin, tablo (Excel), resim, dosya yolu.
- Ctrl+Shift+V ile aranabilir gecmisten secip o anki programa yapistirir.
- Hazir metinler kisayolla gelir: ';imza' yazinca imza yazilir. {tarih}, {saat} gibi degiskenler.
- Hassas kopyalar (sifre, kart no, TC kimlik) diske yazilmaz, 1 dakika sonra silinir (ayarlanabilir).
- Sifre yoneticilerinin "gecmise alma" isaretine uyar (KeePass, 1Password, Bitwarden...).
Hicbir sey internete gonderilmez. Veriler: %LOCALAPPDATA%\\Panom\\pano.db
Yalnizca Python standart kutuphanesi kullanilir.
"""
import os
import re
import sys
import json
import time
import zlib
import queue
import struct
import base64
import hashlib
import sqlite3
import secrets
import threading
import subprocess
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import ctypes
from ctypes import wintypes as W

APP_NAME = "Panom"
VERSION = "2.0"
APP_DIR = os.environ.get("PANOM_DIR") or os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Panom")
DB_PATH = os.path.join(APP_DIR, "pano.db")
SET_PATH = os.path.join(APP_DIR, "ayarlar.json")
PORT_FILE = os.path.join(APP_DIR, "calisiyor.json")
BACKUP_DIR = os.path.join(APP_DIR, "yedekler")
KEEP_BACKUPS = 14   # saklanan gunluk hazir metin yedegi
BASE_DIR = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
HTML_PATH = os.path.join(BASE_DIR, "panel.html")
ICO_PATH = os.path.join(BASE_DIR, "panom.ico")
TOKEN = secrets.token_hex(16)
NO_WINDOW = 0x08000000
MB = 1024 * 1024

# ---------------------------------------------------------------- renkler (hizli pencere)
BG = "#f4f7f7"
CARD = "#ffffff"
LINE = "#dbe5e4"
ACCENT = "#0d9488"
SEL = "#ccfbf1"
TEXT = "#16302d"
MUTED = "#5f7471"
FAINT = "#9fb1ae"
FONT = "Segoe UI"
THEMES = {  # secim penceresi Windows'un acik/koyu gorunumune uyar
    "acik": dict(BG="#f4f7f7", CARD="#ffffff", LINE="#dbe5e4", ACCENT="#0d9488", SEL="#ccfbf1", TEXT="#16302d",
                 MUTED="#5f7471", FAINT="#9fb1ae"),
    "koyu": dict(BG="#0f1f1d", CARD="#16302c", LINE="#25443f", ACCENT="#14b8a6", SEL="#1f4a43", TEXT="#e6f4f1",
                 MUTED="#a3bdb8", FAINT="#6f8a85"),
}
_theme = None


def apply_theme():
    """Windows temasini okur; degistiyse renkleri gunceller ve True dondurur."""
    global _theme
    name = "acik"
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            if winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0:
                name = "koyu"
    except OSError:
        pass
    if name == _theme:
        return False
    _theme = name
    globals().update(THEMES[name])
    return True


_TR = str.maketrans({"ç": "c", "Ç": "c", "ğ": "g", "Ğ": "g", "ı": "i", "I": "i", "İ": "i",
                     "ö": "o", "Ö": "o", "ş": "s", "Ş": "s", "ü": "u", "Ü": "u",
                     "â": "a", "Â": "a", "î": "i", "Î": "i", "û": "u", "Û": "u", "\u0307": ""})


def norm(s: str) -> str:
    """Turkce karakter ve buyuk/kucuk harf farkini yok sayar: 'İMZA Şablon' -> 'imza sablon'."""
    return (s or "").translate(_TR).lower()


def like_escape(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
GUNLER = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]

APP_NAMES = {"chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox", "excel.exe": "Excel",
             "winword.exe": "Word", "outlook.exe": "Outlook", "olk.exe": "Outlook", "powerpnt.exe": "PowerPoint",
             "explorer.exe": "Dosya Gezgini", "notepad.exe": "Not Defteri", "teams.exe": "Teams", "ms-teams.exe": "Teams",
             "whatsapp.exe": "WhatsApp", "code.exe": "VS Code", "ssms.exe": "SQL Server", "acrobat.exe": "Acrobat",
             "acrord32.exe": "Acrobat", "snippingtool.exe": "Ekran Alıntısı", "screenclippinghost.exe": "Ekran Alıntısı",
             "mstsc.exe": "Uzak Masaüstü", "slack.exe": "Slack", "telegram.exe": "Telegram", "anydesk.exe": "AnyDesk",
             "onenote.exe": "OneNote", "claude.exe": "Claude", "windowsterminal.exe": "Terminal", "cmd.exe": "Komut İstemi",
             "powershell.exe": "PowerShell", "mspaint.exe": "Paint", "opera.exe": "Opera", "brave.exe": "Brave"}

DEFAULT_EXCLUDE = ["keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe", "lastpass.exe",
                   "enpass.exe", "dashlane.exe", "roboform.exe", "nordpass.exe"]

DEFAULTS = {
    "hotkey": "ctrl+shift+v",
    "expand": True,          # ;imza gibi kisayollari yazarken genislet
    "sens_mode": "1dk",      # hassas kopyalar: "hic" (hic kaydetme) | "1dk" (bellekte tut, 1 dk sonra sil) | "sakla"
    "sens_card": True,
    "sens_pass": True,
    "sens_tc": True,
    "max_items": 2000,
    "max_days": 90,
    "save_images": True,
    "paused": False,
    "exclude": DEFAULT_EXCLUDE,
    "startup_asked": False,
}

HOTKEYS = {"ctrl+shift+v": "Ctrl+Shift+V", "ctrl+alt+v": "Ctrl+Alt+V", "ctrl+shift+space": "Ctrl+Shift+Boşluk",
           "ctrl+shift+insert": "Ctrl+Shift+Insert", "alt+v": "Alt+V", "ctrl+alt+h": "Ctrl+Alt+H"}


def app_name(src):
    return APP_NAMES.get((src or "").lower(), os.path.splitext(src or "")[0] if src else "")


def rel_time(ts):
    if not ts:
        return ""
    d = time.time() - ts
    if d < 45:
        return "az önce"
    if d < 3600:
        return f"{int(d // 60) or 1} dk önce"
    t = datetime.fromtimestamp(ts)
    now = datetime.now()
    if t.date() == now.date():
        return f"{int(d // 3600)} sa önce" if d < 4 * 3600 else t.strftime("bugün %H:%M")
    if (now.date() - t.date()).days == 1:
        return t.strftime("dün %H:%M")
    if t.year == now.year:
        return f"{t.day} {AYLAR[t.month - 1]} {t:%H:%M}"
    return t.strftime("%d.%m.%Y")


_olay_lock = threading.Lock()


def olay(msg):
    """Pano olaylarinin kisa gunlugu (icerik YAZILMAZ; yalnizca saat, program, sonuc). En fazla ~200 KB."""
    path = os.path.join(APP_DIR, "olaylar.log")
    try:
        with _olay_lock:
            if os.path.exists(path) and os.path.getsize(path) > 200_000:
                with open(path, encoding="utf-8", errors="replace") as f:
                    keep = f.readlines()[-800:]
                with open(path, "w", encoding="utf-8") as f:
                    f.writelines(keep)
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%d.%m %H:%M:%S}  {msg}\n")
    except OSError:
        pass


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SET_PATH, encoding="utf-8") as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    return s


def save_settings(s):
    os.makedirs(APP_DIR, exist_ok=True)
    tmp = SET_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, SET_PATH)


# ---------------------------------------------------------------- hassas veri
def tc_ok(s):
    d = [int(c) for c in s]
    if len(d) != 11 or d[0] == 0 or len(set(d)) == 1:
        return False
    return (sum(d[0:9:2]) * 7 - sum(d[1:8:2])) % 10 == d[9] and sum(d[:10]) % 10 == d[10]


def luhn_ok(s):
    d = [int(c) for c in s][::-1]
    if len(set(d)) == 1:
        return False
    return sum(x if i % 2 == 0 else (x * 2 - 9 if x * 2 > 9 else x * 2) for i, x in enumerate(d)) % 10 == 0


_NOT_PASS = re.compile(r"^(https?://|www\.|ftp://|[a-z]:[\\/]|\\\\|/)|^[0-9a-f]{8}-[0-9a-f]{4}-|^[0-9a-f]{32,}$", re.I)


def looks_password(t):
    if not 8 <= len(t) <= 64 or re.search(r"\s", t) or _NOT_PASS.search(t):
        return False
    if re.fullmatch(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", t):  # e-posta
        return False
    if re.fullmatch(r"[\w-]+(\.[\w-]+)*\.[a-z]{2,5}", t, re.I):  # alan adi / dosya adi
        return False
    low = any(c.islower() for c in t)
    up = any(c.isupper() for c in t)
    dig = any(c.isdigit() for c in t)
    sym = any(not c.isalnum() and c != "_" for c in t)  # SABIT_ADI_2 gibi adlar sifre sayilmasin
    if low + up + dig + sym < 3:
        return False
    if not sym and re.fullmatch(r"[a-z]+([A-Z][a-z]+)+\d*|[A-Z][a-z]+([A-Z][a-z]+)+\d*", t):
        return False  # kodSatiriAdi gibi tanimlayicilar
    return True


def sensitive_kind(text, st):
    """Kopyalanan metin sifre / kart no / TC kimlik gibi gorunuyorsa turunu dondurur."""
    t = (text or "").strip()
    if not t or len(t) > 80 or "\n" in t:
        return None
    digits = re.sub(r"[\s-]", "", t)
    if digits.isdigit():
        if st.get("sens_card") and 13 <= len(digits) <= 19 and luhn_ok(digits):
            return "Kart numarası"
        if st.get("sens_tc") and len(digits) == 11 and tc_ok(digits):
            return "TC kimlik no"
        return None
    if st.get("sens_pass") and looks_password(t):
        return "Şifre"
    return None


def mask_text(t):
    t = (t or "").strip()
    return "•" * min(len(t), 12) if len(t) <= 4 else t[:2] + "•" * min(len(t) - 4, 10) + t[-2:]


# ---------------------------------------------------------------- akilli icerik tanima ve eylemler
TR_BANKS = {"00010": "Ziraat Bankası", "00012": "Halkbank", "00015": "VakıfBank", "00032": "TEB", "00046": "Akbank",
            "00059": "Şekerbank", "00062": "Garanti BBVA", "00064": "İş Bankası", "00067": "Yapı Kredi",
            "00092": "Citibank", "00099": "ING", "00103": "Fibabanka", "00111": "QNB", "00123": "HSBC",
            "00124": "Alternatif Bank", "00125": "Burgan Bank", "00134": "DenizBank", "00135": "Anadolubank",
            "00143": "Aktif Bank", "00146": "Odeabank", "00203": "Albaraka Türk", "00205": "Kuveyt Türk",
            "00206": "Türkiye Finans", "00209": "Ziraat Katılım", "00210": "Vakıf Katılım", "00211": "Emlak Katılım"}
_BIR = ["", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"]
_ON = ["", "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan"]
_BUYUK = ["", "bin", "milyon", "milyar", "trilyon", "katrilyon"]
TR_HOLIDAYS = {(1, 1), (4, 23), (5, 1), (5, 19), (7, 15), (8, 30), (10, 29)}  # sabit resmi tatiller (dini bayramlar haric)


def tr_upper(s):
    return (s or "").replace("i", "İ").replace("ı", "I").upper()


def tr_lower(s):
    return (s or "").replace("I", "ı").replace("İ", "i").lower()


def sayi_yazi(n):
    """123456 -> 'yüz yirmi üç bin dört yüz elli altı'"""
    n = int(n)
    if n == 0:
        return "sıfır"
    parts, i = [], 0
    while n > 0 and i < len(_BUYUK):
        g = n % 1000
        if g:
            h, t, o = g // 100, (g // 10) % 10, g % 10
            w = []
            if h:
                w.append(("" if h == 1 else _BIR[h] + " ") + "yüz")
            if t:
                w.append(_ON[t])
            if o and not (i == 1 and g == 1):
                w.append(_BIR[o])
            if i:
                w.append(_BUYUK[i])
            parts.insert(0, " ".join(w))
        n //= 1000
        i += 1
    return " ".join(parts)


def para_yazi(amount, cur="Türk Lirası"):
    lira = int(amount)
    kurus = int(round((amount - lira) * 100))
    if kurus == 100:
        lira, kurus = lira + 1, 0
    s = f"{sayi_yazi(lira)} {cur}"
    return s + (f" {sayi_yazi(kurus)} kuruş" if kurus else "")


def para_fatura(amount):
    """Fatura/cek usulu: '#OnİkiBinDörtYüzElliTL#'"""
    lira = int(amount)
    kurus = int(round((amount - lira) * 100))
    cap = lambda s: "".join(tr_upper(w[0]) + w[1:] for w in s.split())
    s = cap(sayi_yazi(lira)) + "TL" + (cap(sayi_yazi(kurus)) + "Kr" if kurus else "")
    return f"#{s}#"


def fmt_tl(x, cur=" TL"):
    s = f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s + cur


_AMT_RE = re.compile(r"^\s*(?:₺|TL|TRY)?\s*(-?(?:\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:,\d{1,2})?|"
                     r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+\.\d{1,2}))\s*(?:₺|TL|TRY)?\s*$", re.I)


def parse_amount(s):
    m = _AMT_RE.match(s or "")
    if not m:
        return None
    v = m.group(1)
    if re.fullmatch(r"-?\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?", v):   # 1,234.56 (ingilizce)
        v = v.replace(",", "")
    elif re.fullmatch(r"-?\d+\.\d{1,2}", v):                     # 12.5 / 12.50 (nokta ondalik)
        pass
    else:                                                          # 12.450,00 (turkce)
        v = v.replace(".", "").replace(",", ".")
    try:
        return float(v)
    except ValueError:
        return None


def iban_valid(s):
    s = re.sub(r"\s", "", s).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", s) or (s.startswith("TR") and len(s) != 26):
        return False
    return int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1


def vkn_ok(s):
    if not re.fullmatch(r"\d{10}", s):
        return False
    d = [int(c) for c in s]
    tot = 0
    for i in range(9):
        tmp = (d[i] + 9 - i) % 10
        v = (tmp * 2 ** (9 - i)) % 9
        if tmp != 0 and v == 0:
            v = 9
        tot += v
    return (10 - tot % 10) % 10 == d[9]


# Dini bayramlar (ilk gun, gun sayisi); arife yarim gunleri is gunu sayilir
TR_RELIGIOUS = [((2026, 3, 20), 3), ((2026, 5, 27), 4), ((2027, 3, 9), 3), ((2027, 5, 16), 4),
                ((2028, 2, 26), 3), ((2028, 5, 5), 4)]


def is_holiday(d):
    from datetime import date
    return (d.month, d.day) in TR_HOLIDAYS or any(0 <= (d - date(*s)).days < n for s, n in TR_RELIGIOUS)


def add_workdays(d, n):
    from datetime import timedelta
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5 and not is_holiday(d):
            n -= 1
    return d


_DATE_RE = re.compile(r"^\s*(?:(\d{1,2})[./-](\d{1,2})[./-](\d{4})|(\d{4})-(\d{2})-(\d{2}))\s*$")
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,4})?\b")
_PHONE_RE = re.compile(r"(?<![\d+])(?:\+?90[\s-]?|0)?\(?([2-5]\d{2})\)?[\s-]?(\d{3})[\s-]?(\d{2})[\s-]?(\d{2})(?!\d)")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL_RE = re.compile(r"https?://[^\s<>\"']+")
_SQL_RE = re.compile(r"^\s*(select|update|insert|delete|with|create|alter|exec)\b", re.I)
_SQL_KW = set("""select from where and or order by group having inner left right full cross outer join on union all
insert into values update set delete as case when then else end top distinct is null not in like between with exists
nolock asc desc create alter table view exec declare begin commit rollback over partition except intersect limit
offset fetch next rows only""".split())
_SQL_TOK = re.compile(r"""\s+|--[^\n]*|/\*.*?\*/|N?'(?:[^']|'')*'|"[^"]*"|\[[^\]]*\]|[@#$]*\w+|.""", re.S)


def _sql_tokens(q):
    """[(metin, onunde_bosluk_var_mi)]; tirnak icleri ve aciklamalar tek parca kalir."""
    out, sp = [], False
    for t in _SQL_TOK.findall(q):
        if t.isspace():
            sp = True
        else:
            out.append((t, sp))
            sp = False
    return out


def sql_format(q):
    """SQL'i satirlara boler. Yalnizca bosluklar ve anahtar kelimelerin harf boyutu degisir; tirnak ici, [ad] ve
    aciklamalar aynen kalir (sorgunun anlami degismez)."""
    toks = _sql_tokens(q.strip())
    low = [t.lower() for t, _ in toks]
    out, depth, between, nl = "", 0, False, False

    def nxt(i, *w):
        return low[i:i + len(w)] == list(w)
    for i, (t, sp) in enumerate(toks):
        lw, brk = low[i], None
        prev_dot = i > 0 and toks[i - 1][0] == "."
        if lw in _SQL_KW and not prev_dot and not (i + 1 < len(toks) and toks[i + 1][0] == "."):
            joinish = lw in ("inner", "left", "right", "full", "cross") and any(nxt(i + 1, *w) for w in (("join",), ("outer", "join")))
            if lw in ("from", "where", "having", "union", "values", "except", "intersect") or joinish \
                    or nxt(i, "order", "by") or nxt(i, "group", "by") \
                    or (lw == "join" and low[i - 1] not in ("inner", "left", "right", "full", "cross", "outer")) \
                    or (lw == "select" and i > 0 and low[i - 1] in ("union", "all", "except", "intersect")) \
                    or (lw == "set" and "update" in low[:i]):
                brk = "\n" + "    " * depth
            elif lw == "between":
                between = True
            elif lw == "and" and between:
                between = False
            elif lw in ("and", "or"):
                brk = "\n" + "    " * depth + "   "
            t = t.upper()
        if t == ")":
            depth = max(0, depth - 1)
        if nl:
            brk = brk or "\n" + "    " * depth
        if i == 0:
            out += t
        elif brk:
            out = out.rstrip(" ") + brk + t
        else:
            out += (" " if sp else "") + t
        if t == "(":
            depth += 1
        nl = t.startswith("--")
    return out


def sql_oneline(q):
    parts = []
    for t, sp in _sql_tokens(q.strip()):
        if t.startswith("--"):  # satir aciklamasi tek satirda gerisini de aciklama yapardi
            t = "/* " + t[2:].strip().replace("*/", "") + " */"
        elif not t.startswith(("'", "N'", '"', "[")):
            t = " ".join(t.split())
        parts.append((" " if sp and parts else "") + t)
    return "".join(parts)


def clean_url(u):
    p = urllib.parse.urlsplit(u)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
         if not re.match(r"(utm_|fbclid|gclid|mc_|igshid|si$|ref$|_hs)", k, re.I)]
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, urllib.parse.urlencode(q), p.fragment))


def smart_actions(text):
    """Metinde tanidigi seyler ve her biri icin tek tik eylemler.
    [{"title","info","ok", "actions":[{"label","copy"}|{"label","open"}]}]"""
    t = (text or "").strip()
    if not t or len(t) > 20000:
        return []
    out, seen = [], set()
    short = len(t) <= 80 and "\n" not in t
    # tutar (metnin tamami bir tutarsa)
    amt = parse_amount(t) if short and not re.fullmatch(r"\d{10,11}", t.strip()) else None
    if amt is not None and abs(amt) < 1e15:
        a = abs(amt)
        out.append({"title": "Tutar", "info": fmt_tl(amt), "ok": True, "actions": [
            {"label": "Yazıyla", "copy": para_yazi(a)},
            {"label": "Fatura/çek usulü", "copy": para_fatura(a)},
            {"label": "YALNIZ (büyük harf)", "copy": "YALNIZ: " + tr_upper(para_yazi(a))},
            {"label": "Biçimli", "copy": fmt_tl(amt)},
            {"label": "+%20 KDV", "copy": fmt_tl(amt * 1.20)},
            {"label": "KDV hariç (%20)", "copy": fmt_tl(amt / 1.20)},
            {"label": "%20 KDV tutarı", "copy": fmt_tl(amt * 0.20)},
            {"label": "+%10 KDV", "copy": fmt_tl(amt * 1.10)}]})
    # tarih (metnin tamami bir tarihse)
    m = _DATE_RE.match(t) if short else None
    if m:
        try:
            from datetime import date, timedelta
            if m.group(1):
                dt = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            else:
                dt = date(int(m.group(4)), int(m.group(5)), int(m.group(6)))
            diff = (dt - date.today()).days
            rel = "bugün" if diff == 0 else f"{diff} gün sonra" if diff > 0 else f"{-diff} gün önce"
            f = lambda x: x.strftime("%d.%m.%Y")
            nxt = date(dt.year + (dt.month == 12), dt.month % 12 + 1, 1)
            out.append({"title": "Tarih", "info": f"{GUNLER[dt.weekday()]} · {rel}", "ok": True, "actions": [
                {"label": "+30 gün", "copy": f(dt + timedelta(30))}, {"label": "+60 gün", "copy": f(dt + timedelta(60))},
                {"label": "+90 gün", "copy": f(dt + timedelta(90))},
                {"label": "+30 iş günü", "copy": f(add_workdays(dt, 30))},
                {"label": "Ay sonu", "copy": f(nxt - timedelta(1))},
                {"label": "Uzun yazım", "copy": f"{dt.day} {AYLAR[dt.month - 1]} {dt.year} {GUNLER[dt.weekday()]}"},
                {"label": "ISO (SQL)", "copy": dt.isoformat()}]})
        except ValueError:
            pass
    # IBAN
    up = t.upper()
    tr_ib = re.findall(r"\bTR ?\d{2}(?: ?\d){22}(?!\d)", up)
    for raw in tr_ib + _IBAN_RE.findall(re.sub(r"\bTR ?\d{2}(?: ?\d){22}(?!\d)", " ", up)):
        ib = re.sub(r"\s", "", raw)
        if ib in seen or len(ib) < 15:
            continue
        seen.add(ib)
        ok = iban_valid(ib)
        bank = TR_BANKS.get(ib[4:9], "") if ib.startswith("TR") else ""
        out.append({"title": "IBAN", "info": " · ".join(x for x in (bank, "geçerli ✓" if ok else "GEÇERSİZ ✗") if x),
                    "ok": ok, "actions": [{"label": "Boşluksuz", "copy": ib},
                                          {"label": "4'lü gruplu", "copy": " ".join(ib[i:i + 4] for i in range(0, len(ib), 4))}]})
    # VKN / TC
    for num in re.findall(r"(?<!\d)\d{10,11}(?!\d)", t)[:5]:
        if num in seen:
            continue
        seen.add(num)
        if len(num) == 10 and (vkn_ok(num) or short):
            out.append({"title": "Vergi kimlik no", "info": "geçerli ✓" if vkn_ok(num) else "GEÇERSİZ ✗",
                        "ok": vkn_ok(num), "actions": [{"label": "Kopyala", "copy": num}]})
        elif len(num) == 11 and (tc_ok(num) or short) and not num.startswith("0"):
            out.append({"title": "TC kimlik no", "info": "geçerli ✓" if tc_ok(num) else "GEÇERSİZ ✗",
                        "ok": tc_ok(num), "actions": [{"label": "Kopyala", "copy": num}]})
    # telefon
    for g in _PHONE_RE.findall(t)[:3]:
        num = "".join(g)
        if num in seen:
            continue
        seen.add(num)
        nice = f"+90 {g[0]} {g[1]} {g[2]} {g[3]}"
        acts = [{"label": "+90 biçimi", "copy": nice}, {"label": "0'lı biçim", "copy": f"0{g[0]} {g[1]} {g[2]} {g[3]}"},
                {"label": "Yalnız rakam", "copy": "0" + num}]
        if g[0].startswith("5"):
            acts.insert(0, {"label": "WhatsApp'ta aç", "open": f"https://wa.me/90{num}"})
        out.append({"title": "Cep telefonu" if g[0].startswith("5") else "Telefon", "info": nice, "ok": True,
                    "actions": acts})
    # e-posta
    for e in list(dict.fromkeys(_EMAIL_RE.findall(t)))[:3]:
        out.append({"title": "E-posta", "info": e, "ok": True, "actions": [
            {"label": "E-posta yaz", "open": "mailto:" + e}, {"label": "Alan adı", "copy": e.split("@")[1]}]})
    # baglanti
    for u in list(dict.fromkeys(_URL_RE.findall(t)))[:3]:
        u = u.rstrip(".,);")
        acts = [{"label": "Tarayıcıda aç", "open": u}]
        cu = clean_url(u)
        if cu != u:
            acts.append({"label": "İzleme kodlarını temizle", "copy": cu})
        out.append({"title": "Bağlantı", "info": urllib.parse.urlsplit(u).netloc, "ok": True, "actions": acts})
    # SQL
    if _SQL_RE.match(t):
        out.append({"title": "SQL sorgusu", "info": f"{len(t)} karakter", "ok": True, "actions": [
            {"label": "Biçimlendir", "copy": sql_format(t)}, {"label": "Tek satır", "copy": sql_oneline(t)}]})
    return out[:8]


# ---------------------------------------------------------------- toplu metin (sablon birlestirme)
def col_letter(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def parse_tsv(text):
    """Excel'den gelen metni satir/sutunlara ayirir; tirnakli cok satirli hucreler tek hucre kalir."""
    import csv
    import io
    text = (text or "").replace("\r\n", "\n").strip("\n")
    try:
        return [r for r in csv.reader(io.StringIO(text), delimiter="\t")]
    except csv.Error:
        return [ln.split("\t") for ln in text.split("\n")]


def _merge_filter(v, flt):
    flt = norm(flt)
    if flt in ("para", "tl"):
        a = parse_amount(v)
        return fmt_tl(a) if a is not None else v
    if flt in ("yazi", "yaziyla"):
        a = parse_amount(v)
        return para_yazi(abs(a)) if a is not None else v
    if flt in ("buyuk", "buyukharf"):
        return tr_upper(v)
    if flt in ("kucuk", "kucukharf"):
        return tr_lower(v)
    if flt in ("baslik", "basharf"):
        return " ".join(tr_upper(w[:1]) + tr_lower(w[1:]) for w in v.split())
    if flt == "ilk":
        return v.split()[0] if v.split() else v
    return v


_PH_RE = re.compile(r"\{([^{}|:]+?)(?:\|([^{}]+))?\}")
_BUILTIN = {"tarih", "saat", "gün", "gun", "ay", "yıl", "yil", "pano"}


def merge_rows(table_text, header=True, template="", answers=None):
    rows = [r for r in parse_tsv(table_text) if any(c.strip() for c in r)]
    if not rows:
        return {"cols": [], "rows": [], "missing": []}
    width = max(len(r) for r in rows)
    if header:
        cols = [(rows[0][i].strip() if i < len(rows[0]) and rows[0][i].strip() else col_letter(i)) for i in range(width)]
        data = rows[1:]
    else:
        cols = [col_letter(i) for i in range(width)]
        data = rows
    keys = {norm(c): i for i, c in enumerate(cols)}
    missing = sorted({m.group(1).strip() for m in _PH_RE.finditer(template or "")
                      if norm(m.group(1).strip()) not in keys and m.group(1).strip() not in _BUILTIN})
    out = []
    for r in data[:2000]:
        def sub(m):
            i = keys.get(norm(m.group(1).strip()))
            if i is None:
                return m.group(0)
            v = r[i].strip() if i < len(r) else ""
            return _merge_filter(v, m.group(2) or "") if m.group(2) else v
        out.append(expand_vars(_PH_RE.sub(sub, template or ""), "", answers))
    return {"cols": cols, "rows": out, "missing": missing, "data": data[:2000]}


# ---------------------------------------------------------------- resim (DIB) islemleri
def dib_info(dib):
    if not dib or len(dib) < 40:
        return None
    hsz, w, h, _planes, bpp, comp = struct.unpack_from("<IiiHHI", dib, 0)
    clr_used = struct.unpack_from("<I", dib, 32)[0]
    off = hsz
    if hsz == 40 and comp == 3:
        off += 12
    elif hsz == 40 and comp == 6:
        off += 16
    if bpp <= 8:
        off += 4 * (clr_used or (1 << bpp))
    return w, abs(h), h < 0, bpp, comp, off, hsz


def dib_to_bmp(dib):
    info = dib_info(dib)
    if not info:
        return None
    return b"BM" + struct.pack("<IHHI", 14 + len(dib), 0, 0, 14 + info[5]) + dib


def png_bytes(w, h, rows):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + r for r in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def dib_thumb(dib, maxw=400, maxh=280):
    """Panodaki resmin kucuk PNG onizlemesi (Pillow gerekmez). (png, genislik, yukseklik)"""
    info = dib_info(dib)
    if not info:
        return None, 0, 0
    w, h, td, bpp, comp, off, hsz = info
    if w <= 0 or h <= 0 or bpp not in (8, 24, 32) or comp not in (0, 3):
        return None, w, h
    stride = ((w * bpp + 31) // 32) * 4
    if off + stride * h > len(dib):
        return None, w, h
    sc = max(w / maxw, h / maxh, 1.0)
    tw, th = max(1, int(w / sc)), max(1, int(h / sc))
    bp = bpp // 8
    pal = dib[hsz:off] if bpp == 8 else None
    alpha = False
    if bpp == 32:
        step = max(1, (len(dib) - off) // 4 // 3000)
        al = {dib[i] for i in range(off + 3, len(dib), 4 * step)}
        alpha = al != {0} and al != {255}
    rows = []
    for ty in range(th):
        sy = int(ty * sc)
        base = off + (sy if td else h - 1 - sy) * stride
        row = bytearray(tw * 3)
        for tx in range(tw):
            p = base + int(tx * sc) * bp
            if pal is not None:
                i = dib[p] * 4
                b, g, r = pal[i], pal[i + 1], pal[i + 2]
            else:
                b, g, r = dib[p], dib[p + 1], dib[p + 2]
                if alpha:
                    a = dib[p + 3]
                    b, g, r = (min(255, c + 255 - a) for c in (b, g, r))
            row[tx * 3] = r
            row[tx * 3 + 1] = g
            row[tx * 3 + 2] = b
        rows.append(bytes(row))
    return png_bytes(tw, th, rows), w, h


# ---------------------------------------------------------------- Win32 (ctypes)
u32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
s32 = ctypes.WinDLL("shell32", use_last_error=True)
LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, WPARAM, LPARAM)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", W.UINT), ("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE),
                ("hbrBackground", W.HANDLE), ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR),
                ("hIconSm", W.HICON)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", W.DWORD), ("scanCode", W.DWORD), ("flags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD), ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class _INPUTU(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", W.DWORD), ("u", _INPUTU)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("hWnd", W.HWND), ("uID", W.UINT), ("uFlags", W.UINT),
                ("uCallbackMessage", W.UINT), ("hIcon", W.HICON), ("szTip", W.WCHAR * 128), ("dwState", W.DWORD),
                ("dwStateMask", W.DWORD), ("szInfo", W.WCHAR * 256), ("uVersion", W.UINT),
                ("szInfoTitle", W.WCHAR * 64), ("dwInfoFlags", W.DWORD), ("guidItem", ctypes.c_byte * 16),
                ("hBalloonIcon", W.HICON)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("flags", W.DWORD), ("hwndActive", W.HWND), ("hwndFocus", W.HWND),
                ("hwndCapture", W.HWND), ("hwndMenuOwner", W.HWND), ("hwndMoveSize", W.HWND),
                ("hwndCaret", W.HWND), ("rcCaret", W.RECT)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]


def _sig(fn, res, *args):
    fn.restype = res
    fn.argtypes = list(args)


_sig(u32.DefWindowProcW, LRESULT, W.HWND, W.UINT, WPARAM, LPARAM)
_sig(u32.RegisterClassExW, W.ATOM, ctypes.POINTER(WNDCLASSEXW))
_sig(u32.CreateWindowExW, W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
     ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID)
_sig(u32.GetMessageW, W.BOOL, ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT)
_sig(u32.TranslateMessage, W.BOOL, ctypes.POINTER(W.MSG))
_sig(u32.DispatchMessageW, LRESULT, ctypes.POINTER(W.MSG))
_sig(u32.PostMessageW, W.BOOL, W.HWND, W.UINT, WPARAM, LPARAM)
_sig(u32.PostThreadMessageW, W.BOOL, W.DWORD, W.UINT, WPARAM, LPARAM)
_sig(u32.RegisterHotKey, W.BOOL, W.HWND, ctypes.c_int, W.UINT, W.UINT)
_sig(u32.UnregisterHotKey, W.BOOL, W.HWND, ctypes.c_int)
_sig(u32.AddClipboardFormatListener, W.BOOL, W.HWND)
_sig(u32.OpenClipboard, W.BOOL, W.HWND)
_sig(u32.CloseClipboard, W.BOOL)
_sig(u32.EmptyClipboard, W.BOOL)
_sig(u32.GetClipboardData, W.HANDLE, W.UINT)
_sig(u32.SetClipboardData, W.HANDLE, W.UINT, W.HANDLE)
_sig(u32.EnumClipboardFormats, W.UINT, W.UINT)
_sig(u32.RegisterClipboardFormatW, W.UINT, W.LPCWSTR)
_sig(u32.GetClipboardFormatNameW, ctypes.c_int, W.UINT, W.LPWSTR, ctypes.c_int)
_sig(u32.GetClipboardSequenceNumber, W.DWORD)
_sig(u32.GetClipboardOwner, W.HWND)
_sig(k32.GlobalAlloc, W.HGLOBAL, W.UINT, ctypes.c_size_t)
_sig(k32.GlobalLock, W.LPVOID, W.HGLOBAL)
_sig(k32.GlobalUnlock, W.BOOL, W.HGLOBAL)
_sig(k32.GlobalSize, ctypes.c_size_t, W.HGLOBAL)
_sig(k32.GlobalFree, W.HGLOBAL, W.HGLOBAL)
_sig(s32.DragQueryFileW, W.UINT, W.HANDLE, W.UINT, W.LPWSTR, W.UINT)
_sig(u32.GetForegroundWindow, W.HWND)
_sig(u32.SetForegroundWindow, W.BOOL, W.HWND)
_sig(u32.BringWindowToTop, W.BOOL, W.HWND)
_sig(u32.GetWindowThreadProcessId, W.DWORD, W.HWND, ctypes.POINTER(W.DWORD))
_sig(u32.AttachThreadInput, W.BOOL, W.DWORD, W.DWORD, W.BOOL)
_sig(k32.GetCurrentThreadId, W.DWORD)
_sig(u32.IsWindow, W.BOOL, W.HWND)
_sig(u32.IsIconic, W.BOOL, W.HWND)
_sig(u32.ShowWindow, W.BOOL, W.HWND, ctypes.c_int)
_sig(u32.SendInput, W.UINT, W.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
_sig(u32.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
_sig(u32.GetKeyState, ctypes.c_short, ctypes.c_int)
_sig(u32.SetWindowsHookExW, W.HHOOK, ctypes.c_int, HOOKPROC, W.HINSTANCE, W.DWORD)
_sig(u32.CallNextHookEx, LRESULT, W.HHOOK, ctypes.c_int, WPARAM, LPARAM)
_sig(u32.UnhookWindowsHookEx, W.BOOL, W.HHOOK)
_sig(u32.ToUnicodeEx, ctypes.c_int, W.UINT, W.UINT, ctypes.POINTER(ctypes.c_ubyte), W.LPWSTR, ctypes.c_int, W.UINT,
     W.HKL)
_sig(u32.GetKeyboardLayout, W.HKL, W.DWORD)
_sig(k32.GetModuleHandleW, W.HMODULE, W.LPCWSTR)
_sig(s32.Shell_NotifyIconW, W.BOOL, W.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
_sig(u32.LoadImageW, W.HANDLE, W.HINSTANCE, W.LPCWSTR, W.UINT, ctypes.c_int, ctypes.c_int, W.UINT)
_sig(u32.CreatePopupMenu, W.HMENU)
_sig(u32.AppendMenuW, W.BOOL, W.HMENU, W.UINT, ctypes.c_size_t, W.LPCWSTR)
_sig(u32.TrackPopupMenu, ctypes.c_int, W.HMENU, W.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HWND, W.LPVOID)
_sig(u32.DestroyMenu, W.BOOL, W.HMENU)
_sig(u32.GetCursorPos, W.BOOL, ctypes.POINTER(W.POINT))
_sig(u32.RegisterWindowMessageW, W.UINT, W.LPCWSTR)
_sig(u32.GetGUIThreadInfo, W.BOOL, W.DWORD, ctypes.POINTER(GUITHREADINFO))
_sig(u32.ClientToScreen, W.BOOL, W.HWND, ctypes.POINTER(W.POINT))
_sig(u32.MonitorFromPoint, W.HMONITOR, W.POINT, W.DWORD)
_sig(u32.GetMonitorInfoW, W.BOOL, W.HMONITOR, ctypes.POINTER(MONITORINFO))
_sig(k32.OpenProcess, W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
_sig(k32.QueryFullProcessImageNameW, W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD))
_sig(k32.CloseHandle, W.BOOL, W.HANDLE)
_sig(k32.CreateMutexW, W.HANDLE, W.LPVOID, W.BOOL, W.LPCWSTR)
_sig(u32.SetTimer, ctypes.c_size_t, W.HWND, ctypes.c_size_t, W.UINT, W.LPVOID)
_sig(u32.KillTimer, W.BOOL, W.HWND, ctypes.c_size_t)
_sig(u32.IsWindowVisible, W.BOOL, W.HWND)
_sig(u32.GetWindowTextLengthW, ctypes.c_int, W.HWND)
_sig(u32.GetWindowTextW, ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
_sig(u32.AllowSetForegroundWindow, W.BOOL, W.DWORD)

CF_DIB, CF_UNICODETEXT, CF_HDROP = 8, 13, 15
WM_HOTKEY, WM_CLIPBOARDUPDATE, WM_APP, WM_QUIT, WM_NULL = 0x0312, 0x031D, 0x8000, 0x0012, 0
WM_TRAY, WM_CMD, WM_TIMER = WM_APP + 1, WM_APP + 2, 0x0113
KEEP_FORMATS = ("HTML Format", "Rich Text Format")
PRIVATE_FORMATS = {"ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore"}
_fmt_ids = {}


def fmt_id(name):
    if name not in _fmt_ids:
        _fmt_ids[name] = u32.RegisterClipboardFormatW(name)
    return _fmt_ids[name]


def fmt_name(f):
    buf = ctypes.create_unicode_buffer(256)
    n = u32.GetClipboardFormatNameW(f, buf, 256)
    return buf.value if n else ""


def open_clip(hwnd, tries=25):
    for _ in range(tries):
        if u32.OpenClipboard(hwnd):
            return True
        time.sleep(0.015)
    return False


def _get_bytes(f, cap=None):
    h = u32.GetClipboardData(f)
    if not h:
        return None
    p = k32.GlobalLock(h)
    if not p:
        return None
    try:
        n = k32.GlobalSize(h)
        if cap and n > cap:
            return None
        return ctypes.string_at(p, n)
    finally:
        k32.GlobalUnlock(h)


def _get_files():
    h = u32.GetClipboardData(CF_HDROP)
    if not h:
        return []
    out = []
    for i in range(s32.DragQueryFileW(h, 0xFFFFFFFF, None, 0)):
        ln = s32.DragQueryFileW(h, i, None, 0)
        buf = ctypes.create_unicode_buffer(ln + 1)
        s32.DragQueryFileW(h, i, buf, ln + 1)
        out.append(buf.value)
    return out


# Bu programlar kopyayi "istenince hazirlar" (gecikmeli hazirlama). HTML/RTF hallerini istemek Excel'i
# buyuk araliklarda saniyelerce kilitler; bunlardan yalnizca duz metin alinir.
LAZY_SOURCES = {"excel.exe", "winword.exe", "powerpnt.exe", "outlook.exe", "onenote.exe", "msaccess.exe",
                "et.exe", "wps.exe", "scalc.exe", "soffice.bin"}


def read_clipboard(hwnd, for_history=True, light=False):
    """Panodaki icerigi okur. for_history=False: geri yuklemek icin her seyi alir (anlik yedek).
    light=True: yalnizca hazir/ucuz bicimler (duz metin, dosya); HTML/RTF istenmez."""
    if not open_clip(hwnd):
        return None
    try:
        fmts, f = [], 0
        while True:
            f = u32.EnumClipboardFormats(f)
            if not f:
                break
            fmts.append(f)
        names = {f: fmt_name(f) for f in fmts if f >= 0xC000}
        clip = {"text": None, "files": [], "dib": None, "fmts": {}, "private": False}
        if PRIVATE_FORMATS & set(names.values()):
            clip["private"] = True
        for f, n in names.items():
            if n == "CanIncludeInClipboardHistory":
                b = _get_bytes(f)
                if b and len(b) >= 4 and struct.unpack_from("<I", b)[0] == 0:
                    clip["private"] = True
        if for_history and clip["private"]:
            return clip
        if CF_HDROP in fmts:
            clip["files"] = _get_files()
        if CF_UNICODETEXT in fmts:
            b = _get_bytes(CF_UNICODETEXT, cap=40 * MB)
            if b is not None:
                s = b.decode("utf-16-le", "ignore")
                i = s.find("\0")
                clip["text"] = s[:i] if i >= 0 else s
        for f, n in names.items():
            if n in KEEP_FORMATS and not light:
                b = _get_bytes(f, cap=4 * MB)
                if b:
                    clip["fmts"][n] = b
        # Excel hucreleri kopyalaninca hucrelerin resmi de gelir: metin varsa resmi alma.
        if CF_DIB in fmts and not (light and CF_UNICODETEXT in fmts) and (
                not for_history or (not (clip["text"] or "").strip() and not clip["files"])):
            clip["dib"] = _get_bytes(CF_DIB, cap=80 * MB)
        return clip
    finally:
        u32.CloseClipboard()


def _put(f, data):
    h = k32.GlobalAlloc(0x0002, max(1, len(data)))
    if not h:
        return
    p = k32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    k32.GlobalUnlock(h)
    if not u32.SetClipboardData(f, h):
        k32.GlobalFree(h)


def write_clipboard(hwnd, clip, plain=False):
    """Panoya yazar; yazildiktan sonraki pano sira numarasini dondurur."""
    if not open_clip(hwnd, 40):
        return None
    try:
        u32.EmptyClipboard()
        files = clip.get("files") or []
        text = clip.get("text")
        if files and not text and plain:
            text = "\n".join(files)
        if text is not None:
            t = text.replace("\r\n", "\n").replace("\n", "\r\n")
            _put(CF_UNICODETEXT, (t + "\0").encode("utf-16-le"))
        if not plain:
            for n, b in (clip.get("fmts") or {}).items():
                _put(fmt_id(n), b)
            if clip.get("dib"):
                _put(CF_DIB, clip["dib"])
            if files:
                data = struct.pack("<IiiII", 20, 0, 0, 0, 1) + ("\0".join(files) + "\0\0").encode("utf-16-le")
                _put(CF_HDROP, data)
                _put(fmt_id("Preferred DropEffect"), struct.pack("<I", 1))
    finally:
        u32.CloseClipboard()
    return u32.GetClipboardSequenceNumber()


def process_name(hwnd):
    if not hwnd:
        return ""
    pid = W.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(600)
        n = W.DWORD(600)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return os.path.basename(buf.value).lower()
    finally:
        k32.CloseHandle(h)
    return ""


def spawn_self(args, **kw):
    """Panom'un yeni, bagimsiz bir kopyasini baslatir. Tek dosyalik exe'de yeni kopya kendi gecici klasorunu
    acmali; yoksa bu surecin klasorunu kullanir ve bu surec kapaninca klasor silinip yeni kopya bozulur."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEIPASS"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return subprocess.Popen(args, env=env, close_fds=True, **kw)


# ---- klavye
MAGIC = 0x50414E4F  # Panom'un kendi gonderdigi tuslarin isareti ("PANO")


def _ki(vk=0, up=False, scan=0, flags=0):
    return INPUT(type=1, u=_INPUTU(ki=KEYBDINPUT(vk, scan, flags | (0x2 if up else 0), 0, MAGIC)))


def send_inputs(items):
    if items:
        arr = (INPUT * len(items))(*items)
        u32.SendInput(len(items), arr, ctypes.sizeof(INPUT))


MODIFIER_VKS = (0x10, 0x11, 0x12, 0x5B, 0x5C)


def release_modifiers():
    """Kullanici Shift/Ctrl/Alt'i hala basili tutuyorsa (orn. Shift+Enter) birakmasini bekler, olmazsa birakir."""
    end = time.time() + 0.6
    while time.time() < end:
        if not any(u32.GetAsyncKeyState(v) & 0x8000 for v in MODIFIER_VKS):
            return
        time.sleep(0.02)
    send_inputs([_ki(v, True) for v in MODIFIER_VKS if u32.GetAsyncKeyState(v) & 0x8000])


def send_ctrl_v():
    send_inputs([_ki(0x11), _ki(0x56), _ki(0x56, True), _ki(0x11, True)])


def send_backspaces(n):
    send_inputs([k for _ in range(n) for k in (_ki(0x08), _ki(0x08, True))])


def send_unicode(text):
    items = []
    for ch in text.replace("\r\n", "\n"):
        if ch == "\n":
            items += [_ki(0x0D), _ki(0x0D, True)]
            continue
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):
            u = units[i] | units[i + 1] << 8
            items += [_ki(0, False, u, 0x4), _ki(0, True, u, 0x4)]
    send_inputs(items)


def force_foreground(hwnd):
    if not hwnd or not u32.IsWindow(hwnd):
        return
    fg = u32.GetForegroundWindow()
    if fg == hwnd:
        return
    cur = k32.GetCurrentThreadId()
    ftid = u32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = bool(ftid and ftid != cur and u32.AttachThreadInput(cur, ftid, True))
    try:
        if u32.IsIconic(hwnd):
            u32.ShowWindow(hwnd, 9)
        u32.SetForegroundWindow(hwnd)
        u32.BringWindowToTop(hwnd)
    finally:
        if attached:
            u32.AttachThreadInput(cur, ftid, False)


def parse_hotkey(s):
    mods, vk = 0x4000, 0  # MOD_NOREPEAT
    for part in (s or "").lower().split("+"):
        if part == "ctrl":
            mods |= 2
        elif part == "shift":
            mods |= 4
        elif part == "alt":
            mods |= 1
        elif part == "win":
            mods |= 8
        elif part == "space":
            vk = 0x20
        elif part == "insert":
            vk = 0x2D
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
    return mods, vk


def anchor_point(prev):
    """Acilir pencerenin konumu: yazi imlecinin alti (bulunamazsa fare)."""
    try:
        tid = u32.GetWindowThreadProcessId(prev, None) if prev else 0
        gi = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        if tid and u32.GetGUIThreadInfo(tid, ctypes.byref(gi)) and gi.hwndCaret and (gi.rcCaret.bottom or gi.rcCaret.left):
            pt = W.POINT(gi.rcCaret.left, gi.rcCaret.bottom)
            u32.ClientToScreen(gi.hwndCaret, ctypes.byref(pt))
            return pt.x, pt.y + 6
    except Exception:
        pass
    pt = W.POINT()
    u32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y + 12


def work_area(x, y):
    mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    u32.GetMonitorInfoW(u32.MonitorFromPoint(W.POINT(x, y), 2), ctypes.byref(mi))
    r = mi.rcWork
    return r.left, r.top, r.right, r.bottom


# ---------------------------------------------------------------- degiskenler
ASK_RE = re.compile(r"\{sor:([^{}]{1,40})\}")


def ask_labels(body):
    """Hazir metindeki {sor:Musteri adi} alanlari (sirali, tekrarsiz)."""
    out = []
    for m in ASK_RE.findall(body or ""):
        m = m.strip()
        if m and m not in out:
            out.append(m)
    return out


def expand_vars(body, clip_text="", answers=None):
    answers = answers or {}
    body = ASK_RE.sub(lambda m: answers.get(m.group(1).strip(), ""), body or "")
    now = datetime.now()
    rep = {"tarih": now.strftime("%d.%m.%Y"), "saat": now.strftime("%H:%M"), "gün": GUNLER[now.weekday()],
           "gun": GUNLER[now.weekday()], "ay": AYLAR[now.month - 1], "yıl": str(now.year), "yil": str(now.year),
           "pano": clip_text or ""}
    return re.sub(r"\{(tarih|saat|gün|gun|ay|yıl|yil|pano)\}", lambda m: rep[m.group(1)], body or "")


def ocr_name(text):
    """Resimdeki yazidan kisa bir ad: harf iceren ilk anlamli satir (menu/sayi kalabaligi degil)."""
    for ln in (text or "").splitlines():
        ln = " ".join(ln.split())
        letters = sum(c.isalpha() for c in ln)
        if letters >= 8 and len(ln.split()) >= 2 and letters / max(1, len(ln)) > 0.5:
            return ln[:70]
    ln = " ".join((text or "").split())
    return ln[:70] if sum(c.isalpha() for c in ln) >= 4 else ""


# ---------------------------------------------------------------- yazi tanima (Windows'un yerlesik OCR'i)
_OCR_PS = r'''[Console]::InputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$asTaskOp = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) {
    $t = $asTaskOp.MakeGenericMethod($type).Invoke($null, @($op))
    if (-not $t.Wait(60000)) { throw 'timeout' }
    $t.Result
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) { [Console]::Out.WriteLine('{"error":"no-engine"}'); exit 1 }
[Console]::Out.WriteLine('{"ready":true}')
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    try {
        $f = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($line)) ([Windows.Storage.StorageFile])
        $s = Await ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        try {
            $d = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bmp = Await ($d.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)) ([Windows.Graphics.Imaging.SoftwareBitmap])
            $res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
            $obj = @{ t = (($res.Lines | ForEach-Object { $_.Text }) -join "`n") }
        } finally { $s.Dispose() }
    } catch { $obj = @{ t = ''; e = $_.Exception.Message } }
    [Console]::Out.WriteLine(($obj | ConvertTo-Json -Compress))
    [Console]::Out.Flush()
}
'''


class OcrWorker(threading.Thread):
    """Ekran goruntulerini sirayla okur. Dusuk oncelikli tek bir PowerShell sureci kullanir; resim gecici olarak
    veri klasorune yazilir ve okunur okunmaz silinir. Hicbir sey internete gitmez."""

    def __init__(self, store):
        super().__init__(daemon=True, name="ocr")
        self.store = store
        self.q = queue.Queue()
        self.proc = None
        self.failed = False

    def add(self, iid):
        self.q.put(iid)

    def _start(self):
        script = os.path.join(APP_DIR, "ocr.ps1")
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(_OCR_PS)
        self.proc = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     encoding="utf-8", creationflags=NO_WINDOW | 0x00004000)  # dusuk oncelik
        if '"ready"' not in (self.proc.stdout.readline() or ""):
            self.close()
            self.failed = True

    def close(self):
        if self.proc:
            try:
                self.proc.kill()
            except OSError:
                pass
            self.proc = None

    def ocr_file(self, path):
        for _ in range(2):
            try:
                if not self.proc or self.proc.poll() is not None:
                    self._start()
                    if self.failed:
                        return None
                self.proc.stdin.write(path + "\n")
                self.proc.stdin.flush()
                line = self.proc.stdout.readline()
                if not line:
                    raise OSError("ocr kapandi")
                return json.loads(line).get("t") or ""
            except (OSError, ValueError):
                self.close()
        return None

    def run(self):
        for iid in self.store.ocr_pending():  # onceden kaydedilmis resimler
            self.q.put(iid)
        tmp = os.path.abspath(os.path.join(APP_DIR, "ocr_gecici.bmp"))  # Windows OCR ters bolulu yol ister
        while True:
            iid = self.q.get()
            if self.failed:
                continue
            try:
                dib = self.store.image_dib(iid)
                bmp = dib_to_bmp(dib) if dib else None
                if not bmp:
                    self.store.set_ocr(iid, "")
                    continue
                with open(tmp, "wb") as f:
                    f.write(bmp)
                text = self.ocr_file(tmp)
                if text is not None:
                    self.store.set_ocr(iid, text)
            except Exception:
                import traceback
                traceback.print_exc()
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            if self.q.empty():
                self.close()  # is yokken PowerShell surecini bellekte tutma


# ---------------------------------------------------------------- veritabani saglamligi
def db_ok(path):
    if not os.path.exists(path):
        return True
    try:
        c = sqlite3.connect(path)
        try:
            r = c.execute("PRAGMA quick_check").fetchone()
            return bool(r) and r[0] == "ok"
        finally:
            c.close()
    except sqlite3.DatabaseError:
        return False


def check_and_salvage(path):
    """Veritabani bozuksa: okunabilen tum kayitlari yeni bir veritabanina tasir, bozuk dosyayi saklar.
    Donus: None (saglam) ya da {"items": n, "snippets": n, "lost": n, "bad_file": yol}."""
    if db_ok(path):
        return None
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    bad = f"{path}.bozuk_{ts}"
    for ext in ("", "-wal", "-shm"):  # wal/shm de tasinmali; yoksa yeni dosya eskisinin wal'ini okur
        if os.path.exists(path + ext):
            os.replace(path + ext, bad + ext)
    src = sqlite3.connect(bad)
    dst = sqlite3.connect(path)
    res = {"items": 0, "snippets": 0, "fmts": 0, "lost": 0, "bad_file": bad}
    try:
        dst.executescript(SCHEMA_SQL)
        for table, key in (("items", "id"), ("snippets", "id"), ("fmts", "rowid")):
            try:
                cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
            except sqlite3.DatabaseError:
                continue
            have = {r[1] for r in dst.execute(f"PRAGMA table_info({table})")}
            for c in cols:
                if c not in have:
                    dst.execute(f"ALTER TABLE {table} ADD COLUMN {c}")
            try:
                ids = [r[0] for r in src.execute(f"SELECT {key} FROM {table}")]
            except sqlite3.DatabaseError:
                ids = range(1, 200001)
            sql = f"INSERT OR IGNORE INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})"
            for i in ids:
                try:
                    r = src.execute(f"SELECT {','.join(cols)} FROM {table} WHERE {key}=?", (i,)).fetchone()
                except sqlite3.DatabaseError:
                    r = []  # satirin tamami okunamadi: sutunlari tek tek dene (genelde bozuk olan buyuk resim verisidir)
                    for c in cols:
                        try:
                            v = src.execute(f"SELECT {c} FROM {table} WHERE {key}=?", (i,)).fetchone()
                            r.append(v[0] if v else None)
                        except sqlite3.DatabaseError:
                            r.append(None)
                    r = tuple(r)
                    d = dict(zip(cols, r))
                    usable = (table == "items" and (d.get("text") or d.get("files"))) or \
                             (table == "snippets" and d.get("body"))
                    if not usable:
                        res["lost"] += 1
                        continue
                    if table == "items" and d.get("kind") == "image":
                        res["lost"] += 1
                        continue
                if r:
                    dst.execute(sql, r)
                    res[table] += 1
        dst.commit()
        # Ikinci kaynak: ana dosya tek basina (WAL olmadan) son bakimdaki saglam kopyadir; eksikleri oradan tamamla
        import shutil
        base = bad + ".anadosya"
        shutil.copy2(bad, base)
        if db_ok(base):
            b = sqlite3.connect(base)
            try:
                added = set()
                for table in ("items", "snippets"):
                    cols = [r[1] for r in b.execute(f"PRAGMA table_info({table})")]
                    have = {r[1] for r in dst.execute(f"PRAGMA table_info({table})")}
                    cols = [c for c in cols if c in have]
                    sql = f"INSERT OR IGNORE INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})"
                    for r in b.execute(f"SELECT {','.join(cols)} FROM {table}").fetchall():
                        if dst.execute(sql, r).rowcount:
                            res[table] += 1
                            if table == "items":
                                added.add(r[cols.index("id")])
                for r in b.execute("SELECT item, name, data FROM fmts").fetchall():
                    if r[0] in added:
                        dst.execute("INSERT INTO fmts(item,name,data) VALUES(?,?,?)", r)
                dst.commit()
                res["from_base"] = len(added)
            finally:
                b.close()
        try:
            os.remove(base)
        except OSError:
            pass
    finally:
        src.close()
        dst.close()
    olay(f"VERITABANI BOZUKTU: {res['items']} kayit, {res['snippets']} hazir metin kurtarildi, {res['lost']} kayit "
         f"okunamadi. Bozuk dosya: {os.path.basename(bad)}")
    return res


def backup_db(con, keep=3):
    """Gunde bir tutarli yedek (sqlite yedekleme API'si); son `keep` gun saklanir."""
    d = os.path.join(APP_DIR, "yedekler")
    os.makedirs(d, exist_ok=True)
    target = os.path.join(d, f"pano_{datetime.now():%Y%m%d}.db")
    if not os.path.exists(target):
        tmp = target + ".tmp"
        b = sqlite3.connect(tmp)
        try:
            con.backup(b)
        finally:
            b.close()
        if db_ok(tmp):
            os.replace(tmp, target)
        else:
            os.remove(tmp)
    olds = sorted(f for f in os.listdir(d) if f.startswith("pano_") and f.endswith(".db"))
    for f in olds[:-keep]:
        try:
            os.remove(os.path.join(d, f))
        except OSError:
            pass


SCHEMA_SQL = """
        CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, kind TEXT, text TEXT, ntext TEXT, files TEXT,
            dib BLOB, thumb BLOB, w INT DEFAULT 0, h INT DEFAULT 0, hash TEXT UNIQUE, src TEXT, created REAL,
            used REAL, cnt INT DEFAULT 1, pinned INT DEFAULT 0, sens TEXT, size INT DEFAULT 0, info TEXT);
        CREATE INDEX IF NOT EXISTS items_used ON items(used);
        CREATE TABLE IF NOT EXISTS fmts(item INTEGER, name TEXT, data BLOB);
        CREATE INDEX IF NOT EXISTS fmts_item ON fmts(item);
        CREATE TABLE IF NOT EXISTS snippets(id INTEGER PRIMARY KEY, trig TEXT, name TEXT, body TEXT, cat TEXT,
            used INT DEFAULT 0, created REAL, updated REAL);
"""


# ---------------------------------------------------------------- dogal dilde arama
_APPS_N = "excel|word|chrome|edge|outlook|teams|whatsapp|firefox|powerpoint|acrobat|telegram|slack|claude"
_STOP_RE = re.compile(r"\b(kopyaladi(?:gim|klarim)|kopyalanan|aldigim|yaptigim|tarihinde|ayinda|icinde gecen)\b")


def _month_start(y, m):
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return datetime(y, m, 1)


def parse_query(q, now=None):
    """'gecen hafta excelden fatura' -> (['excel','fatura'], baslangic, bitis, 'Geçen hafta')."""
    from datetime import timedelta
    now = now or datetime.now()
    d0 = datetime(now.year, now.month, now.day)
    wk = d0 - timedelta(days=d0.weekday())
    s = " " + " ".join(norm(q).split()) + " "
    since = until = None
    label = ""

    def take(rx):
        nonlocal s
        m = re.search(r"(?<= )" + rx + r"(?= )", s)
        if m:
            s = s[:m.start()] + s[m.end():]
        return m
    m = take(r"son (\d{1,3}) (gun|hafta|ay)(?:da|de|dur)?")
    if m:
        n = int(m.group(1))
        since = _month_start(now.year, now.month - n).replace(day=1) if m.group(2) == "ay" else \
            d0 - timedelta(days=n * (7 if m.group(2) == "hafta" else 1))
        label = f"Son {n} {'gün' if m.group(2) == 'gun' else m.group(2)}"
    if not label:
        m = take(r"(\d{1,3}) (gun|hafta|ay) once(?:ki)?")
        if m:
            n = int(m.group(1))
            if m.group(2) == "gun":
                since, until = d0 - timedelta(days=n), d0 - timedelta(days=n - 1)
            elif m.group(2) == "hafta":
                since, until = wk - timedelta(days=7 * n), wk - timedelta(days=7 * (n - 1))
            else:
                since, until = _month_start(now.year, now.month - n), _month_start(now.year, now.month - n + 1)
            label = f"{n} {'gün' if m.group(2) == 'gun' else m.group(2)} önce"
    if not label:
        for rx, lb, a, b in (
                (r"bugun(?:ku)?", "Bugün", d0, None), (r"dun(?:ku)?", "Dün", d0 - timedelta(days=1), d0),
                (r"bu hafta(?:ki)?", "Bu hafta", wk, None),
                (r"gecen hafta(?:ki)?", "Geçen hafta", wk - timedelta(days=7), wk),
                (r"bu ay(?:ki)?", "Bu ay", _month_start(now.year, now.month), None),
                (r"gecen ay(?:ki)?", "Geçen ay", _month_start(now.year, now.month - 1), _month_start(now.year, now.month)),
                (r"bu yil(?:ki)?", "Bu yıl", datetime(now.year, 1, 1), None),
                (r"gecen yil(?:ki)?", "Geçen yıl", datetime(now.year - 1, 1, 1), datetime(now.year, 1, 1))):
            if take(rx):
                since, until, label = a, b, lb
                break
    if not label:
        for i, ay in enumerate(AYLAR, 1):
            if take(norm(ay) + r"(?: ayi(?:nda)?|(?:'?[dt]a|'?[dt]e))"):  # yalniz 'kasim ayinda', "kasim'da": 'ekim' tek basina kelimedir
                y = now.year if i <= now.month else now.year - 1
                since, until, label = _month_start(y, i), _month_start(y, i + 1), f"{ay} {y}"
                break
    s = re.sub(rf"(?<= )({_APPS_N})(?:'?(?:den|dan|ten|tan))(?= )", r"\1", s)
    if label or s.split() != norm(q).split():
        s = _STOP_RE.sub(" ", s)
    return s.split(), since and since.timestamp(), until and until.timestamp(), label


# ---------------------------------------------------------------- veritabani
class Store:
    COLS = ("id, kind, substr(text,1,600), files, w, h, src, created, used, cnt, pinned, sens, size, "
            "thumb IS NOT NULL, info, name, wtitle")

    def __init__(self):
        os.makedirs(APP_DIR, exist_ok=True)
        self.lock = threading.RLock()
        self.recovered = check_and_salvage(DB_PATH)
        self.con = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
        c = self.con
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA secure_delete=ON")   # silinen kayitlarin izi diskte kalmasin
        c.execute("PRAGMA synchronous=FULL")  # elektrik kesintisi/zorla kapatmada en guvenli yazma
        c.executescript("""
        CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, kind TEXT, text TEXT, ntext TEXT, files TEXT,
            dib BLOB, thumb BLOB, w INT DEFAULT 0, h INT DEFAULT 0, hash TEXT UNIQUE, src TEXT, created REAL,
            used REAL, cnt INT DEFAULT 1, pinned INT DEFAULT 0, sens TEXT, size INT DEFAULT 0, info TEXT);
        CREATE INDEX IF NOT EXISTS items_used ON items(used);
        CREATE TABLE IF NOT EXISTS fmts(item INTEGER, name TEXT, data BLOB);
        CREATE INDEX IF NOT EXISTS fmts_item ON fmts(item);
        CREATE TABLE IF NOT EXISTS snippets(id INTEGER PRIMARY KEY, trig TEXT, name TEXT, body TEXT, cat TEXT,
            used INT DEFAULT 0, created REAL, updated REAL);
        """)
        have = {r[1] for r in c.execute("PRAGMA table_info(items)")}
        for col in ("ocr TEXT", "name TEXT", "wtitle TEXT"):  # eski veritabanlarina yeni sutunlar
            if col.split()[0] not in have:
                c.execute("ALTER TABLE items ADD COLUMN " + col)
        self.mem = {}       # hassas ogeler: yalnizca bellekte, diske yazilmaz
        self.mem_next = -1
        self.ver = 1
        self.snip_ver = 1

    # ---- gecmis
    def add(self, clip, src, st):
        text = clip.get("text")
        files = clip.get("files") or []
        dib = clip.get("dib")
        if text is not None:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        if files:
            kind = "files"
        elif text and text.strip():
            kind = "table" if ("\t" in text and "\n" in text.strip()) else "text"
        elif dib and st.get("save_images", True):
            kind = "image"
        else:
            return None
        now = time.time()
        if kind == "text":
            sk = sensitive_kind(text, st)
            if sk and clip.get("startup"):
                return None
            if sk:
                mode = st.get("sens_mode", "1dk")
                if mode == "hic":
                    return None
                if mode == "1dk":
                    with self.lock:
                        for k in [k for k, v in self.mem.items() if v["text"] == text]:
                            del self.mem[k]
                        mid = self.mem_next
                        self.mem_next -= 1
                        self.mem[mid] = {"id": mid, "kind": "text", "text": text, "files": [], "w": 0, "h": 0,
                                         "src": src, "created": now, "used": now, "cnt": 1, "pinned": 0, "sens": sk,
                                         "size": len(text), "thumb": False, "info": "", "expires": now + 60}
                        self.ver += 1
                    return mid
            else:
                sk = None
        else:
            sk = None
        hsh = hashlib.sha1()
        hsh.update(kind.encode())
        hsh.update((text or "").encode("utf-8", "ignore"))
        hsh.update("\0".join(files).encode("utf-8", "ignore"))
        if kind == "image":
            hsh.update(dib)
        h = hsh.hexdigest()
        with self.lock:
            r = self.con.execute("SELECT id FROM items WHERE hash=?", (h,)).fetchone()
            if r and clip.get("startup"):  # Panom acilirken panoda duran, zaten kayitli icerik
                return r[0]
            if r:
                self.con.execute("UPDATE items SET used=?, cnt=cnt+1, src=? WHERE id=?", (now, src, r[0]))
                self.ver += 1
                return r[0]
        thumb, w, hh, info = None, 0, 0, ""
        dibz = None
        if kind == "image":
            thumb, w, hh = dib_thumb(dib)
            dibz = zlib.compress(dib, 3)
            info = f"{w} × {hh} piksel"
            text = None
        elif kind == "table":
            lines = text.strip("\n").split("\n")
            info = f"{len(lines)} satır × {max(len(x.split(chr(9))) for x in lines)} sütun"
        elif kind == "text":
            n = text.count("\n") + 1
            info = f"{n} satır, {len(text)} karakter" if n > 1 else f"{len(text)} karakter"
        else:
            info = f"{len(files)} öğe"
        fmts = clip.get("fmts") or {}
        size = len((text or "").encode("utf-8", "ignore")) + len(dibz or b"") + len(thumb or b"") + sum(
            len(b) for b in fmts.values())
        ntext = norm((text or "")[:100000] if kind != "files" else "\n".join(files))
        if kind == "image":
            ntext = "resim ekran goruntusu"
        wtitle = (clip.get("wtitle") or "").strip() or None
        ntext += " " + norm(app_name(src)) + " " + norm(wtitle or "")
        with self.lock:
            cur = self.con.execute(
                "INSERT OR IGNORE INTO items(kind,text,ntext,files,dib,thumb,w,h,hash,src,created,used,sens,size,info,"
                "wtitle,name) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (kind, text, ntext, json.dumps(files, ensure_ascii=False) if files else None, dibz, thumb, w, hh, h,
                 src, now, now, sk, size, info, wtitle, wtitle if kind == "image" else None))
            iid = cur.lastrowid
            for n, b in fmts.items():
                self.con.execute("INSERT INTO fmts(item,name,data) VALUES(?,?,?)", (iid, n, zlib.compress(b, 3)))
            self.ver += 1
        return iid

    def _row(self, r):
        d = {"id": r[0], "kind": r[1], "text": r[2] or "", "files": json.loads(r[3]) if r[3] else [], "w": r[4],
             "h": r[5], "src": r[6] or "", "created": r[7], "used": r[8], "cnt": r[9], "pinned": r[10],
             "sens": r[11] or "", "size": r[12], "thumb": bool(r[13]), "info": r[14] or "", "name": r[15] or "",
             "wtitle": r[16] or ""}
        return d

    def _pub(self, d):
        """Arayuze gidecek hali: hassas metin maskelenir."""
        o = {k: v for k, v in d.items() if k not in ("expires",)}
        o["app"] = app_name(d["src"])
        o["when"] = rel_time(d["used"])
        if d.get("sens"):
            o["text"] = mask_text(d["text"])
            if d.get("expires"):
                o["left"] = max(0, int(d["expires"] - time.time()))
        return o

    def search(self, q="", mode="all", limit=60, offset=0, since=None, until=None, app=None):
        """Once 'gecen hafta excel fatura' gibi dogal ifadeyi dener; sonuc yoksa kelimeleri aynen arar;
        yine yoksa yazim hatasina en yakin kelimelerle arar."""
        words = norm(q).split()
        w2, a, b, label = parse_query(q) if words else ([], None, None, "")
        r = self._search(w2, mode, limit, offset, max(filter(None, (since, a)), default=None),
                         min(filter(None, (until, b)), default=None), app)
        if label:
            r["interp"] = label
        if r["total"] or not words:
            return r
        if w2 != words or label:
            r2 = self._search(words, mode, limit, offset, since, until, app)
            if r2["total"]:
                return r2
        fz = self._closest(w2)
        if fz and fz != w2:
            r2 = self._search(fz, mode, limit, offset, max(filter(None, (since, a)), default=None),
                              min(filter(None, (until, b)), default=None), app)
            if r2["total"]:
                r2["fuzzy"] = " ".join(fz)
                if label:
                    r2["interp"] = label
                return r2
        return r

    def _closest(self, words):
        """Her kelime icin gecmiste gecen en yakin yazim ('fautra' -> 'fatura')."""
        import difflib
        if not hasattr(self, "_vocab") or self._vocab[0] != self.ver:
            with self.lock:
                rows = self.con.execute("SELECT substr(ntext,1,3000) FROM items ORDER BY used DESC LIMIT 1500").fetchall()
            v = set()
            for (t,) in rows:
                v.update(re.findall(r"[a-z]{4,24}", t or ""))
            self._vocab = (self.ver, v)
        out = []
        for w in words:
            near = [x for x in self._vocab[1] if abs(len(x) - len(w)) <= 2 and x[0] == w[0]] if len(w) >= 4 else []
            if any(w in x for x in near):
                out.append(w)
                continue
            m = difflib.get_close_matches(w, near, 1, 0.74)
            out.append(m[0] if m else w)
        return out

    def _search(self, words, mode, limit, offset, since, until, app):
        where, args = [], []
        if since:
            where.append("used>=?")
            args.append(float(since))
        if until:
            where.append("used<?")
            args.append(float(until))
        if app:
            where.append("src=?")
            args.append(app)
        if mode == "pinned":
            where.append("pinned=1")
        elif mode in ("text", "table", "image", "files"):
            where.append("kind=?")
            args.append(mode)
        for w in words:
            where.append("ntext LIKE ? ESCAPE '\\'")
            args.append(f"%{like_escape(w)}%")
        sql_w = (" WHERE " + " AND ".join(where)) if where else ""
        with self.lock:
            mem = []
            if mode in ("all", "text") and offset == 0 and not (until or app):
                for v in sorted(self.mem.values(), key=lambda x: -x["used"]):
                    nt = norm(v["text"])
                    if all(w in nt for w in words):
                        mem.append(self._pub(v))
            total = self.con.execute("SELECT COUNT(*) FROM items" + sql_w, args).fetchone()[0]
            rows = self.con.execute(f"SELECT {self.COLS} FROM items{sql_w} ORDER BY used DESC LIMIT ? OFFSET ?",
                                    args + [limit, offset]).fetchall()
        return {"rows": mem + [self._pub(self._row(r)) for r in rows], "total": total + len(mem)}

    def ocr_pending(self, limit=500):
        with self.lock:
            return [r[0] for r in self.con.execute(
                "SELECT id FROM items WHERE kind='image' AND ocr IS NULL ORDER BY used DESC LIMIT ?", (limit,))]

    def image_dib(self, iid):
        with self.lock:
            r = self.con.execute("SELECT dib FROM items WHERE id=?", (iid,)).fetchone()
        return zlib.decompress(r[0]) if r and r[0] else None

    def set_ocr(self, iid, text):
        """Resimdeki yaziyi kaydeder: aramaya eklenir, resme ad verilir (pencere basligi yoksa)."""
        text = (text or "").strip()
        with self.lock:
            r = self.con.execute("SELECT wtitle, src FROM items WHERE id=?", (iid,)).fetchone()
            if not r:
                return
            name = r[0] or ocr_name(text)
            ntext = " ".join(["resim ekran goruntusu", norm(app_name(r[1])), norm(r[0] or ""), norm(text[:50000])])
            self.con.execute("UPDATE items SET ocr=?, name=?, ntext=? WHERE id=?", (text, name or None, ntext, iid))
            self.ver += 1

    def apps(self):
        with self.lock:
            rows = self.con.execute("SELECT src, COUNT(*) FROM items WHERE src<>'' GROUP BY src "
                                    "ORDER BY COUNT(*) DESC LIMIT 40").fetchall()
        return [{"src": r[0], "name": app_name(r[0]), "n": r[1]} for r in rows]

    def latest_text(self):
        with self.lock:
            r = self.con.execute("SELECT text FROM items WHERE kind IN ('text','table') AND sens IS NULL "
                                 "ORDER BY used DESC LIMIT 1").fetchone()
        return r[0] if r else ""

    def detail(self, iid):
        with self.lock:
            if iid < 0:
                v = self.mem.get(iid)
                return self._pub(v) if v else None
            r = self.con.execute(f"SELECT {self.COLS}, text FROM items WHERE id=?", (iid,)).fetchone()
        if not r:
            return None
        d = self._row(r)
        d["text"] = r[-1] or ""
        o = self._pub(d)
        if d["kind"] == "image":
            with self.lock:
                q = self.con.execute("SELECT ocr FROM items WHERE id=?", (iid,)).fetchone()
            o["ocr"] = (q[0] or "") if q else ""
        if d["kind"] == "table":
            o["table"] = [r[:30] for r in parse_tsv(d["text"])[:200]]
        if d["kind"] in ("text", "table", "image") and not d.get("sens"):
            try:
                o["smart"] = smart_actions(d["text"] if d["kind"] != "image" else o.get("ocr", ""))
            except Exception:
                o["smart"] = []
        if len(o["text"]) > 200000:
            o["text"] = o["text"][:200000] + "\n…"
        return o

    def get_clip(self, iid):
        with self.lock:
            if iid < 0:
                v = self.mem.get(iid)
                return {"text": v["text"]} if v else None
            r = self.con.execute("SELECT kind, text, files, dib FROM items WHERE id=?", (iid,)).fetchone()
            if not r:
                return None
            fm = self.con.execute("SELECT name, data FROM fmts WHERE item=?", (iid,)).fetchall()
        return {"kind": r[0], "text": r[1], "files": json.loads(r[2]) if r[2] else [],
                "dib": zlib.decompress(r[3]) if r[3] else None, "fmts": {n: zlib.decompress(b) for n, b in fm}}

    def thumb(self, iid):
        with self.lock:
            r = self.con.execute("SELECT thumb FROM items WHERE id=?", (iid,)).fetchone()
        return r[0] if r else None

    def image_bmp(self, iid):
        with self.lock:
            r = self.con.execute("SELECT dib FROM items WHERE id=?", (iid,)).fetchone()
        return dib_to_bmp(zlib.decompress(r[0])) if r and r[0] else None

    def touch(self, iid):
        with self.lock:
            if iid < 0:
                if iid in self.mem:
                    self.mem[iid]["used"] = time.time()
            else:
                self.con.execute("UPDATE items SET used=?, cnt=cnt+1 WHERE id=?", (time.time(), iid))
            self.ver += 1

    def pin(self, iid, on):
        with self.lock:
            if iid > 0:
                self.con.execute("UPDATE items SET pinned=? WHERE id=?", (1 if on else 0, iid))
                self.ver += 1

    def delete(self, iid):
        with self.lock:
            if iid < 0:
                self.mem.pop(iid, None)
            else:
                self.con.execute("DELETE FROM items WHERE id=?", (iid,))
                self.con.execute("DELETE FROM fmts WHERE item=?", (iid,))
            self.ver += 1

    def clear(self):
        with self.lock:
            self.mem.clear()
            n = self.con.execute("DELETE FROM items WHERE pinned=0").rowcount
            self.con.execute("DELETE FROM fmts WHERE item NOT IN (SELECT id FROM items)")
            self.ver += 1
        try:
            with self.lock:
                self.con.execute("VACUUM")
        except sqlite3.Error:
            pass
        for f in os.listdir(BACKUP_DIR) if os.path.isdir(BACKUP_DIR) else []:
            if f.startswith("pano_"):  # "temizle" dendiyse silinenler gunluk yedekte de kalmasin
                try:
                    os.remove(os.path.join(BACKUP_DIR, f))
                except OSError:
                    pass
        return n

    def cleanup(self, st):
        now = time.time()
        with self.lock:
            gone = [k for k, v in self.mem.items() if v["expires"] < now]
            for k in gone:
                del self.mem[k]
            n = len(gone)
            days = int(st.get("max_days") or 0)
            if days > 0:
                n += self.con.execute("DELETE FROM items WHERE pinned=0 AND used<?", (now - days * 86400,)).rowcount
            mx = int(st.get("max_items") or 0)
            if mx > 0:
                n += self.con.execute("DELETE FROM items WHERE id IN (SELECT id FROM items WHERE pinned=0 "
                                      "ORDER BY used DESC LIMIT -1 OFFSET ?)", (mx,)).rowcount
            if n:
                self.con.execute("DELETE FROM fmts WHERE item NOT IN (SELECT id FROM items)")
                self.ver += 1

    def maintain(self):
        """Saatlik bakim: WAL'i ana dosyaya isle (buyumesin), gunluk yedek al."""
        with self.lock:
            try:
                self.con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                backup_db(self.con)
            except (sqlite3.Error, OSError) as ex:
                olay(f"bakim hatasi: {ex!r}")

    def close(self):
        """Bekleyenleri ana dosyaya isler. Kilit takiliysa (bekci bu yuzden yeniden baslatiyor olabilir) beklemez."""
        if not self.lock.acquire(timeout=3):
            return
        try:
            self.con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
            self.con.close()
        except sqlite3.Error:
            pass
        finally:
            self.lock.release()

    def stats(self):
        with self.lock:
            c, s = self.con.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM items").fetchone()
            p = self.con.execute("SELECT COUNT(*) FROM items WHERE pinned=1").fetchone()[0]
            n = self.con.execute("SELECT COUNT(*) FROM snippets").fetchone()[0]
        return {"count": c + len(self.mem), "bytes": s, "pinned": p, "snippets": n}

    # ---- hazir metinler
    def snippets(self, q=""):
        with self.lock:
            rows = self.con.execute("SELECT id, trig, name, body, cat, used FROM snippets "
                                    "ORDER BY cat COLLATE NOCASE, name COLLATE NOCASE").fetchall()
        out = [{"id": r[0], "trig": r[1] or "", "name": r[2] or "", "body": r[3] or "", "cat": r[4] or "",
                "used": r[5]} for r in rows]
        words = norm(q).split()
        if words:
            out = [s for s in out if all(w in norm(s["trig"] + " " + s["name"] + " " + s["cat"] + " " + s["body"])
                                         for w in words)]
        return out

    def snippet_save(self, d):
        trig = (d.get("trig") or "").strip()
        name = (d.get("name") or "").strip()
        body = d.get("body") or ""
        cat = (d.get("cat") or "").strip()
        sid = int(d.get("id") or 0)
        if trig and (len(trig) < 2 or re.search(r"\s", trig)):
            raise ValueError("Kısayol en az 2 karakter olmalı ve boşluk içermemeli (örnek: ;imza).")
        if not body.strip():
            raise ValueError("Metin boş olamaz.")
        if not name:
            name = trig or body.strip().split("\n")[0][:40]
        now = time.time()
        with self.lock:
            if trig:
                r = self.con.execute("SELECT id FROM snippets WHERE lower(trig)=lower(?) AND id<>?", (trig, sid)).fetchone()
                if r:
                    raise ValueError(f"“{trig}” kısayolu başka bir hazır metinde kullanılıyor.")
            if sid:
                self.con.execute("UPDATE snippets SET trig=?, name=?, body=?, cat=?, updated=? WHERE id=?",
                                 (trig, name, body, cat, now, sid))
            else:
                sid = self.con.execute("INSERT INTO snippets(trig,name,body,cat,created,updated) VALUES(?,?,?,?,?,?)",
                                       (trig, name, body, cat, now, now)).lastrowid
            self.snip_ver += 1
        return sid

    def snippet_delete(self, sid):
        with self.lock:
            self.con.execute("DELETE FROM snippets WHERE id=?", (sid,))
            self.snip_ver += 1

    def snippet_get(self, sid=None, trig=None):
        with self.lock:
            if sid is not None:
                r = self.con.execute("SELECT id, trig, name, body FROM snippets WHERE id=?", (sid,)).fetchone()
            else:
                r = self.con.execute("SELECT id, trig, name, body FROM snippets WHERE lower(trig)=lower(?)",
                                     (trig,)).fetchone()
            if r:
                self.con.execute("UPDATE snippets SET used=used+1 WHERE id=?", (r[0],))
        return {"id": r[0], "trig": r[1], "name": r[2], "body": r[3]} if r else None

    def triggers(self):
        with self.lock:
            return [r[0] for r in self.con.execute("SELECT trig FROM snippets WHERE trig<>''").fetchall()]

    def seed_snippets(self):
        with self.lock:
            if self.con.execute("SELECT COUNT(*) FROM snippets").fetchone()[0]:
                return
        examples = [
            (";imza", "E-posta imzası", "İyi çalışmalar,\n\nAd Soyad\nÜnvan | Şirket\nTel: 0 (5xx) xxx xx xx", "Genel"),
            (";tsk", "Teşekkür", "Teşekkür ederim, iyi çalışmalar.", "Genel"),
            (";tarih", "Bugünün tarihi", "{tarih}", "Genel"),
            (";iban", "IBAN (doldurun)", "TR00 0000 0000 0000 0000 0000 00\nAlıcı: Ad Soyad", "Banka"),
            (";gorusme", "Görüşme özeti şablonu",
             "Merhaba,\n\n{tarih} tarihli görüşmemizin özeti aşağıdadır:\n\n- \n- \n\nSaygılarımla,", "E-posta"),
        ]
        for t, n, b, c in examples:
            self.snippet_save({"trig": t, "name": n, "body": b, "cat": c})


# ---------------------------------------------------------------- Windows ile birlikte baslat
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def startup_cmd():
    if getattr(sys, "frozen", False):
        exe = PROG_EXE if os.path.isfile(PROG_EXE) else sys.executable  # kurulu kopya varsa hep onu baslat
        return f'"{exe}" --arka'
    exe = sys.executable
    pw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return f'"{pw if os.path.isfile(pw) else exe}" "{os.path.abspath(__file__)}" --arka'


def startup_enabled():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_startup(on):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, startup_cmd())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass


# ---------------------------------------------------------------- gizli pencere: pano, kisayol, simge
class WinHost(threading.Thread):
    """Pano dinleyicisi, genel kisayol tusu ve bildirim alani simgesi. Panoya yazma da bu is parcaciginda yapilir
    (boylece kendi yazdigimiz icerik gecmise tekrar eklenmez)."""

    def __init__(self, app):
        super().__init__(daemon=True, name="pano")
        self.app = app
        self.hwnd = None
        self.ready = threading.Event()
        self.cmds = queue.Queue()
        self.own_seqs = set()
        self.last_seq = None
        self.pending_seq = None
        self.fails = 0          # ayni kopya icin arka arkaya okunamama sayisi
        self.seen_at = 0
        self.hotkey_ok = False
        self.icon = None
        self.taskbar_msg = u32.RegisterWindowMessageW("TaskbarCreated")  # gezgin yeniden baslayinca simgeyi geri koy

    def run(self):
        hinst = k32.GetModuleHandleW(None)
        self._proc = WNDPROC(self.wndproc)
        wc = WNDCLASSEXW(cbSize=ctypes.sizeof(WNDCLASSEXW), lpfnWndProc=self._proc, hInstance=hinst,
                         lpszClassName="PanomGizliPencere")
        u32.RegisterClassExW(ctypes.byref(wc))
        self.hwnd = u32.CreateWindowExW(0, "PanomGizliPencere", "Panom", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not u32.AddClipboardFormatListener(self.hwnd):
            olay("UYARI: pano dinleyicisi kaydedilemedi; yoklamayla calisilacak")
        u32.SetTimer(self.hwnd, 8, 1500, None)
        self.register_hotkey()
        self.add_tray()
        self.ready.set()
        msg = W.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))

    def call(self, fn, timeout=8):
        """fn'i bu is parcaciginda calistirir ve sonucunu dondurur."""
        if threading.current_thread() is self:
            return fn()
        ev = threading.Event()
        box = {}

        def job():
            try:
                box["r"] = fn()
            except Exception as ex:
                box["e"] = ex
            ev.set()
        self.cmds.put(job)
        u32.PostMessageW(self.hwnd, WM_CMD, 0, 0)
        ev.wait(timeout)
        if "e" in box:
            raise box["e"]
        return box.get("r")

    def set_clip(self, clip, plain=False):
        def job():
            seq = write_clipboard(self.hwnd, clip, plain)
            if seq is not None:
                self.own_seqs.add(seq)
                if len(self.own_seqs) > 50:
                    self.own_seqs = set(sorted(self.own_seqs)[-20:])
            return seq
        return self.call(job)

    def snapshot(self):
        light = process_name(u32.GetClipboardOwner()) in LAZY_SOURCES
        return self.call(lambda: read_clipboard(self.hwnd, for_history=False, light=light))

    def register_hotkey(self):
        u32.UnregisterHotKey(self.hwnd, 1)
        mods, vk = parse_hotkey(self.app.st.get("hotkey"))
        self.hotkey_ok = bool(vk and u32.RegisterHotKey(self.hwnd, 1, mods, vk))
        return self.hotkey_ok

    def wndproc(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_CLIPBOARDUPDATE:
                # Programlar panoya bazen art arda birkac kez yazar; hemen okumak onlarin isini bozabilir.
                # Kisa bir sure bekleyip son hali bir kez oku.
                u32.SetTimer(hwnd, 7, 120, None)
                return 0
            if msg == WM_TIMER and wp == 7:
                u32.KillTimer(hwnd, 7)
                self.on_clipboard()
                return 0
            if msg == WM_TIMER and wp == 8:  # yedek yoklama: pano bildirimi kacmissa yine yakala
                seq = u32.GetClipboardSequenceNumber()
                if seq and seq != self.last_seq and seq not in self.own_seqs:  # 0: ekran kilitli, pano kapali
                    if self.pending_seq == seq:
                        if self.last_seq is not None and not self.fails:
                            olay(f"#{seq} bildirim gelmedi, yoklamayla yakalandi")
                        self.on_clipboard()
                    self.pending_seq = seq  # bir sonraki turda hala islenmemisse isle
                return 0
            if msg == WM_HOTKEY:
                prev = u32.GetForegroundWindow()
                self.app.ui(lambda: self.app.picker.toggle(prev))
                return 0
            if msg == WM_TRAY:
                ev = lp & 0xFFFF
                if ev in (0x0202, 0x0203):  # sol tik
                    self.app.open_panel()
                elif ev == 0x0205:          # sag tik
                    self.tray_menu()
                return 0
            if msg == WM_CMD:
                while True:
                    try:
                        job = self.cmds.get_nowait()
                    except queue.Empty:
                        break
                    job()
                return 0
            if msg == self.taskbar_msg:
                self.add_tray()
                return 0
        except Exception:
            import traceback
            traceback.print_exc()
        return u32.DefWindowProcW(hwnd, msg, wp, lp)

    def window_title(self):
        """Kopyalama anindaki on pencerenin basligi (ekran goruntusune ad olarak). Ekran alintisi araclari atlanir."""
        fg = u32.GetForegroundWindow()
        if not fg or process_name(fg) in ("screenclippinghost.exe", "snippingtool.exe", "explorer.exe") or \
                fg == self.hwnd:
            return ""
        buf = ctypes.create_unicode_buffer(300)
        u32.GetWindowTextW(fg, buf, 300)
        return "" if buf.value == APP_NAME else buf.value  # Panom'un kendi penceresi

    def on_clipboard(self):
        seq = u32.GetClipboardSequenceNumber()
        if not seq or seq in self.own_seqs or seq == self.last_seq:
            return
        first, before = self.last_seq is None, self.last_seq
        self.last_seq = seq
        self.seen_at = time.time()
        st = self.app.st
        if st.get("paused"):
            olay(f"#{seq} duraklatildi, kaydedilmedi")
            return
        src = process_name(u32.GetClipboardOwner()) or process_name(u32.GetForegroundWindow())
        if src and src.lower() in {x.lower() for x in st.get("exclude", [])}:
            olay(f"#{seq} {src}: haric tutulan program")
            return
        clip = None
        for _ in range(3):
            clip = read_clipboard(self.hwnd, light=src in LAZY_SOURCES)
            if clip is not None:
                clip["wtitle"] = self.window_title()
                break
            time.sleep(0.05)
        if not clip:
            self.fails += 1
            if self.fails < 40:  # pano mesgul: kopyayi kaybetme, yoklama (1,5 sn'de bir) yeniden denesin
                if self.fails == 1:
                    olay(f"#{seq} {src}: pano mesgul, yeniden denenecek")
                self.last_seq = before if before is not None else -1
                self.retry_first = first or getattr(self, "retry_first", False)
            else:
                olay(f"#{seq} {src}: pano 1 dakikadir okunamadi, vazgecildi")
                self.fails = 0
            return
        if self.fails:
            olay(f"#{seq} {src}: {self.fails + 1}. denemede okundu")
            self.fails = 0
        clip["startup"] = first or getattr(self, "retry_first", False)
        self.retry_first = False
        if clip["private"]:
            olay(f"#{seq} {src}: program 'gecmise alma' isareti koymus")
            return
        clip["seq"] = seq
        self.app.capture_q.put((clip, src))

    # ---- bildirim alani
    def _nid(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        return nid

    def add_tray(self):
        if not self.icon:
            self.icon = u32.LoadImageW(None, ICO_PATH, 1, 0, 0, 0x10 | 0x40)  # LR_LOADFROMFILE | LR_DEFAULTSIZE
        nid = self._nid()
        nid.uFlags = 0x1 | 0x2 | 0x4
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.icon
        nid.szTip = self.tip()
        s32.Shell_NotifyIconW(0, ctypes.byref(nid))

    def tip(self):
        hk = HOTKEYS.get(self.app.st.get("hotkey"), self.app.st.get("hotkey"))
        t = f"Panom — {hk} ile pano geçmişi"
        return t + " (duraklatıldı)" if self.app.st.get("paused") else t

    def update_tray(self):
        nid = self._nid()
        nid.uFlags = 0x4
        nid.szTip = self.tip()
        s32.Shell_NotifyIconW(1, ctypes.byref(nid))

    def balloon(self, title, text):
        nid = self._nid()
        nid.uFlags = 0x10
        nid.szInfoTitle = title[:63]
        nid.szInfo = text[:255]
        nid.dwInfoFlags = 0x4 if self.icon else 0x1  # NIIF_USER (kendi simgemiz)
        s32.Shell_NotifyIconW(1, ctypes.byref(nid))

    def remove_tray(self):
        nid = self._nid()
        s32.Shell_NotifyIconW(2, ctypes.byref(nid))

    def tray_menu(self):
        st = self.app.st
        hk = HOTKEYS.get(st.get("hotkey"), st.get("hotkey"))
        m = u32.CreatePopupMenu()
        u32.AppendMenuW(m, 0, 1, f"Pano geçmişi\t{hk}")
        u32.AppendMenuW(m, 0, 2, "Panom penceresini aç")
        u32.AppendMenuW(m, 0x800, 0, None)
        u32.AppendMenuW(m, 0x8 if st.get("paused") else 0, 3, "Kaydetmeyi duraklat")
        u32.AppendMenuW(m, 0x8 if st.get("expand") else 0, 4, "Kısayolları genişlet (;imza)")
        u32.AppendMenuW(m, 0x800, 0, None)
        u32.AppendMenuW(m, 0, 9, "Çıkış")
        pt = W.POINT()
        u32.GetCursorPos(ctypes.byref(pt))
        u32.SetForegroundWindow(self.hwnd)
        cmd = u32.TrackPopupMenu(m, 0x0100 | 0x0020, pt.x, pt.y, 0, self.hwnd, None)  # RETURNCMD | BOTTOMALIGN
        u32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        u32.DestroyMenu(m)
        if cmd == 1:
            self.app.ui(lambda: self.app.picker.toggle(None))
        elif cmd == 2:
            self.app.open_panel()
        elif cmd == 3:
            self.app.update_settings({"paused": not st.get("paused")})
        elif cmd == 4:
            self.app.update_settings({"expand": not st.get("expand")})
        elif cmd == 9:
            self.app.quit()


# ---------------------------------------------------------------- kisayol genisletme (;imza)
class Expander:
    """Yazilan son birkac karakteri (yalnizca bellekte, en fazla 48 karakter) izler; bir hazir metin
    kisayolu yazildiginda onu siler ve yerine metni yapistirir. Hicbir tus kaydi saklanmaz."""

    def __init__(self, app):
        self.app = app
        self.buf = ""
        self.fg = None
        self.trigs = []
        self.tid = None
        self.thread = None
        self.jobs = queue.Queue()
        threading.Thread(target=self.worker, daemon=True, name="genislet").start()

    def set_triggers(self, trigs):
        self.trigs = sorted({t.lower() for t in trigs if t}, key=len, reverse=True)

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self.run, daemon=True, name="klavye")
        self.thread.start()

    def restart(self):
        self.stop()
        if self.thread:
            self.thread.join(3)
        self.buf = ""
        self.start()

    def stop(self):
        if self.tid:
            u32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)

    def run(self):
        self.tid = k32.GetCurrentThreadId()
        self._proc = HOOKPROC(self.hook)
        hk = u32.SetWindowsHookExW(13, self._proc, k32.GetModuleHandleW(None), 0)  # WH_KEYBOARD_LL
        msg = W.MSG()
        try:
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if hk:
                u32.UnhookWindowsHookEx(hk)
            self.tid = None

    def hook(self, n, wp, lp):
        try:
            if n == 0 and wp in (0x100, 0x104) and self.trigs:
                k = ctypes.cast(lp, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if k.dwExtraInfo != MAGIC and self.on_key(k.vkCode, k.scanCode):  # kendi gonderdigimiz tuslari atla
                    return 1
        except Exception:
            self.buf = ""
        return u32.CallNextHookEx(None, n, wp, lp)

    def match(self, terminal):
        b = self.buf.lower()
        for t in self.trigs:
            if b.endswith(t):
                before = b[:-len(t)]
                if before and before[-1].isalnum() and t[0].isalnum():
                    continue  # kelimenin icinde gecen kisayol
                longer = any(o != t and o.startswith(t) for o in self.trigs)
                if terminal or not longer:
                    return t
        return None

    def on_key(self, vk, scan):
        fg = u32.GetForegroundWindow()
        if fg != self.fg:
            self.fg, self.buf = fg, ""
        if vk in (0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C, 0x14):
            return False
        ctrl = u32.GetAsyncKeyState(0x11) & 0x8000
        alt = u32.GetAsyncKeyState(0x12) & 0x8000
        if (ctrl or alt) and not (ctrl and alt):  # kisayol tusu (AltGr = Ctrl+Alt ise karakterdir)
            self.buf = ""
            return False
        if vk == 0x08:
            self.buf = self.buf[:-1]
            return False
        if vk in (0x20, 0x09, 0x0D):
            t = self.match(True)
            if t:
                self.buf = ""
                self.jobs.put(t)
                return True  # bosluk/Enter'i yut: kisayol silinip metin gelecek
            self.buf = " "
            return False
        ch = self.char(vk, scan, fg, ctrl, alt)
        if not ch:
            self.buf = ""
            return False
        self.buf = (self.buf + ch)[-48:]
        t = self.match(False)
        if t:
            self.buf = ""
            self.jobs.put(t)
        return False

    def char(self, vk, scan, fg, ctrl, alt):
        state = (ctypes.c_ubyte * 256)()
        if u32.GetAsyncKeyState(0x10) & 0x8000:
            state[0x10] = 0x80
        if ctrl:
            state[0x11] = 0x80
        if alt:
            state[0x12] = 0x80
        if u32.GetKeyState(0x14) & 1:
            state[0x14] = 1
        hkl = u32.GetKeyboardLayout(u32.GetWindowThreadProcessId(fg, None) if fg else 0)
        buf = ctypes.create_unicode_buffer(8)
        n = u32.ToUnicodeEx(vk, scan, state, buf, 8, 0x4, hkl)  # 0x4: klavye durumunu (olu tuslari) bozma
        return buf.value[:n] if n > 0 else ""

    def worker(self):
        while True:
            t = self.jobs.get()
            try:
                sn = self.app.store.snippet_get(trig=t)
                if not sn:
                    continue
                time.sleep(0.03)
                release_modifiers()
                send_backspaces(len(t))
                answers = {}
                labels = ask_labels(sn["body"])
                if labels:
                    prev = u32.GetForegroundWindow()
                    answers = self.app.ask_fields(sn["name"] or t, labels)
                    if answers is None:
                        continue  # vazgecildi
                    force_foreground(prev)
                    time.sleep(0.15)
                body = expand_vars(sn["body"], self.app.store.latest_text(), answers)
                self.app.type_text(body)
            except Exception:
                import traceback
                traceback.print_exc()


# ---------------------------------------------------------------- hizli secim penceresi (Ctrl+Shift+V)
import tkinter as tk


class Picker:
    ROWS = 9
    MODES = [("all", "Geçmiş"), ("snip", "Hazır metinler"), ("pinned", "Sabitlenenler"), ("image", "Resimler")]
    ICONS = {"text": "≡", "table": "▦", "image": "▣", "files": "❐", "snip": "⚡"}

    def __init__(self, app):
        self.app = app
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title(APP_NAME)
        try:
            self.root.iconbitmap(ICO_PATH)
        except tk.TclError:
            pass
        self.k = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        self.top = tk.Toplevel(self.root)
        self.top.withdraw()
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        self.top.configure(bg=ACCENT)
        self.visible = False
        self.prev = None
        self.mode = 0
        self.res = []
        self.sel = 0
        self.off = 0
        self.imgs = {}
        self.shown_at = 0
        self._q_job = None
        self.build()

    def px(self, v):
        return int(v * self.k)

    def build(self):
        o = tk.Frame(self.top, bg=BG)
        o.pack(fill="both", expand=True, padx=1, pady=1)
        hdr = tk.Frame(o, bg=BG)
        hdr.pack(fill="x", padx=self.px(12), pady=(self.px(10), self.px(4)))
        self.qv = tk.StringVar()
        self.entry = tk.Entry(hdr, textvariable=self.qv, font=(FONT, 12), relief="flat", bg=CARD, fg=TEXT,
                              insertbackground=TEXT, highlightthickness=1, highlightbackground=LINE,
                              highlightcolor=ACCENT)
        self.entry.pack(fill="x", ipady=self.px(5))
        self.qv.trace_add("write", lambda *a: self.schedule())
        tabs = tk.Frame(o, bg=BG)
        tabs.pack(fill="x", padx=self.px(12), pady=(self.px(2), self.px(6)))
        self.tabs = []
        for i, (_k, lbl) in enumerate(self.MODES):
            t = tk.Label(tabs, text=lbl, font=(FONT, 9), bg=BG, fg=MUTED, padx=self.px(9), pady=self.px(2),
                         cursor="hand2")
            t.pack(side="left", padx=(0, self.px(4)))
            t.bind("<Button-1>", lambda e, i=i: self.set_mode(i))
            self.tabs.append(t)
        self.count = tk.Label(tabs, text="", font=(FONT, 8), bg=BG, fg=FAINT)
        self.count.pack(side="right")

        body = tk.Frame(o, bg=BG)
        body.pack(fill="both", expand=True, padx=self.px(12))
        lst = tk.Frame(body, bg=CARD, width=self.px(410), highlightthickness=1, highlightbackground=LINE)
        lst.pack(side="left", fill="y")
        lst.pack_propagate(False)
        self.rows = []
        for i in range(self.ROWS):
            f = tk.Frame(lst, bg=CARD, height=self.px(44))
            f.pack(fill="x")
            f.pack_propagate(False)
            num = tk.Label(f, text=str(i + 1), font=(FONT, 8), fg=FAINT, bg=CARD, width=2)
            num.pack(side="left", padx=(self.px(4), 0))
            icf = tk.Frame(f, bg=CARD, width=self.px(46), height=self.px(38))
            icf.pack(side="left", padx=(0, self.px(6)))
            icf.pack_propagate(False)
            ic = tk.Label(icf, bg=CARD, fg=ACCENT, font=("Segoe UI Symbol", 13))
            ic.pack(expand=True)
            tx = tk.Frame(f, bg=CARD)
            tx.pack(side="left", fill="both", expand=True)
            t1 = tk.Label(tx, anchor="w", font=(FONT, 10), fg=TEXT, bg=CARD)
            t1.pack(fill="x", pady=(self.px(4), 0))
            t2 = tk.Label(tx, anchor="w", font=(FONT, 8), fg=MUTED, bg=CARD)
            t2.pack(fill="x")
            ws = (f, num, icf, ic, tx, t1, t2)
            for w in ws:
                w.bind("<Button-1>", lambda e, i=i: self.click(i))
                w.bind("<Double-Button-1>", lambda e, i=i: self.click(i, True))
                w.bind("<MouseWheel>", self.wheel)
            self.rows.append({"ws": ws, "num": num, "ic": ic, "t1": t1, "t2": t2})
        self.empty = tk.Label(lst, text="", font=(FONT, 10), fg=MUTED, bg=CARD, justify="center")
        lst.bind("<MouseWheel>", self.wheel)

        pv = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        pv.pack(side="left", fill="both", expand=True, padx=(self.px(8), 0))
        self.pinfo = tk.Label(pv, text="", font=(FONT, 8), fg=MUTED, bg=CARD, anchor="w", justify="left",
                              wraplength=self.px(360))
        self.pinfo.pack(side="bottom", fill="x", padx=self.px(10), pady=(0, self.px(6)))
        self.pimg = tk.Label(pv, bg=CARD)
        self.ptext = tk.Text(pv, wrap="word", font=(FONT, 10), relief="flat", bg=CARD, fg=TEXT,
                             padx=self.px(10), pady=self.px(8), cursor="arrow", highlightthickness=0,
                             tabs=(self.px(90),))
        self.ptext.pack(fill="both", expand=True)

        foot = tk.Frame(o, bg=BG)
        foot.pack(fill="x", padx=self.px(12), pady=(self.px(6), self.px(8)))
        tk.Label(foot, text="Enter yapıştır  ·  Shift+Enter düz metin  ·  Alt+1…9 akıllı eylem  ·  Tab sekme  ·  "
                            "Ctrl+P sabitle  ·  Ctrl+Del sil",
                 font=(FONT, 8), fg=MUTED, bg=BG).pack(side="left")
        lk = tk.Label(foot, text="Panom penceresi ↗", font=(FONT, 8, "underline"), fg=ACCENT, bg=BG, cursor="hand2")
        lk.pack(side="right")
        lk.bind("<Button-1>", lambda e: (self.hide(), self.app.open_panel()))

        e = self.entry
        e.bind("<Down>", lambda ev: self.move(1))
        e.bind("<Up>", lambda ev: self.move(-1))
        e.bind("<Next>", lambda ev: self.move(self.ROWS))
        e.bind("<Prior>", lambda ev: self.move(-self.ROWS))
        e.bind("<Return>", lambda ev: self.choose(False))
        e.bind("<Shift-Return>", lambda ev: self.choose(True))
        e.bind("<Escape>", lambda ev: self.hide())
        e.bind("<Tab>", lambda ev: self.set_mode((self.mode + 1) % len(self.MODES)) or "break")
        e.bind("<Shift-Tab>", lambda ev: self.set_mode((self.mode - 1) % len(self.MODES)) or "break")
        e.bind("<Control-p>", lambda ev: self.toggle_pin() or "break")
        e.bind("<Control-P>", lambda ev: self.toggle_pin() or "break")
        e.bind("<Control-Delete>", lambda ev: self.delete_sel() or "break")
        e.bind("<Control-t>", lambda ev: self.paste_ocr() or "break")
        for i in range(1, 10):
            e.bind(f"<Alt-Key-{i}>", lambda ev, i=i: self.do_action(i) or "break")
        e.bind("<Control-T>", lambda ev: self.paste_ocr() or "break")
        e.bind("<MouseWheel>", self.wheel)
        for i in range(1, 10):
            e.bind(f"<Control-Key-{i}>", lambda ev, i=i: self.quick(i) or "break")

    def ask(self, title, labels, box, ev):
        w = tk.Toplevel(self.root)
        w.title("Panom — " + title)
        w.attributes("-topmost", True)
        w.configure(bg=BG)
        w.resizable(False, False)
        tk.Label(w, text=title, font=(FONT, 11, "bold"), bg=BG, fg=TEXT).grid(row=0, column=0, columnspan=2, sticky="w",
                                                                           padx=14, pady=(12, 8))
        ents = {}
        for i, lb in enumerate(labels, 1):
            tk.Label(w, text=lb, font=(FONT, 10), bg=BG, fg=MUTED).grid(row=i, column=0, sticky="w", padx=(14, 8), pady=3)
            e = tk.Entry(w, font=(FONT, 10), width=34, relief="flat", highlightthickness=1, highlightbackground=LINE,
                         highlightcolor=ACCENT, bg=CARD, fg=TEXT, insertbackground=TEXT)
            e.grid(row=i, column=1, sticky="we", padx=(0, 14), pady=3, ipady=3)
            ents[lb] = e

        def done(ok):
            box["r"] = {k: e.get() for k, e in ents.items()} if ok else None
            w.destroy()
            ev.set()
        bf = tk.Frame(w, bg=BG)
        bf.grid(row=len(labels) + 1, column=0, columnspan=2, sticky="e", padx=14, pady=(10, 12))
        tk.Button(bf, text="İptal", command=lambda: done(False), relief="flat", bg=CARD, fg=TEXT, padx=12).pack(side="right")
        tk.Button(bf, text="Tamam", command=lambda: done(True), relief="flat", bg=ACCENT, fg="#fff",
                  padx=14).pack(side="right", padx=(0, 8))
        w.bind("<Return>", lambda e: done(True))
        w.bind("<Escape>", lambda e: done(False))
        w.protocol("WM_DELETE_WINDOW", lambda: done(False))
        w.update_idletasks()
        x, y = anchor_point(u32.GetForegroundWindow())
        l, t, r, b = work_area(x, y)
        w.geometry(f"+{max(l + 8, min(x, r - w.winfo_width() - 8))}+{max(t + 8, min(y, b - w.winfo_height() - 8))}")
        try:
            force_foreground(int(w.wm_frame(), 16))
        except (tk.TclError, ValueError):
            pass
        first = ents[labels[0]]
        first.focus_force()

    def smart_of(self, d):
        if d["kind"] not in ("text", "table", "image") or d.get("sens"):
            return []
        det = self.app.store.detail(d["id"]) or {}
        return [(x, a) for x in det.get("smart") or [] for a in x["actions"]][:9]

    def do_action(self, n):
        """Alt+1..9: secili ogenin akilli eylemlerinden n'incisini uygular (sonucu yapistirir ya da acar)."""
        if not self.res:
            return
        acts = self.smart_of(self.res[self.sel])
        if n > len(acts):
            return
        x, a = acts[n - 1]
        prev = self.prev
        self.hide()
        if a.get("open"):
            os.startfile(a["open"])
            return
        threading.Thread(target=self.app.paste_item, args=({"kind": "ocrtext", "text": a["copy"]}, prev, True),
                         daemon=True).start()

    def paste_ocr(self):
        """Secili resmin icindeki yaziyi yapistirir (Ctrl+T)."""
        if not self.res or self.res[self.sel]["kind"] != "image":
            return
        det = self.app.store.detail(self.res[self.sel]["id"]) or {}
        if not det.get("ocr"):
            return
        prev = self.prev
        self.hide()
        threading.Thread(target=self.app.paste_item, args=({"kind": "ocrtext", "text": det["ocr"]}, prev, True),
                         daemon=True).start()

    # ---- gosterme / gizleme
    def toggle(self, prev):
        if self.visible:
            self.hide()
        else:
            self.show(prev)

    def show(self, prev):
        self.prev = prev if prev and prev != self.wrapper() else None
        if apply_theme():  # Windows temasi degismis: pencereyi yeni renklerle kur
            for w in self.top.winfo_children():
                w.destroy()
            self.top.configure(bg=ACCENT)
            self.build()
        self.mode = 0
        self.qv.set("")
        self.refresh()
        w, h = self.px(820), self.px(560)
        x, y = anchor_point(self.prev)
        l, t, r, b = work_area(x, y)
        x = max(l + 8, min(x, r - w - 8))
        if y + h > b - 8:
            y = max(t + 8, y - h - 40)
        self.top.geometry(f"{w}x{h}+{x}+{y}")
        self.top.deiconify()
        self.top.lift()
        self.top.update_idletasks()
        force_foreground(self.wrapper())
        self.top.focus_force()
        self.entry.focus_force()
        self.visible = True
        self.shown_at = time.time()
        self.top.after(150, self.watch_focus)

    def wrapper(self):
        try:
            return int(self.top.wm_frame(), 16)
        except (tk.TclError, ValueError):
            return None

    def watch_focus(self):
        if not self.visible:
            return
        fg = u32.GetForegroundWindow()
        if fg and fg != self.wrapper() and time.time() - self.shown_at > 0.5:
            self.hide()
            return
        self.top.after(150, self.watch_focus)

    def hide(self):
        self.visible = False
        self.top.withdraw()

    # ---- liste
    def schedule(self):
        if self._q_job:
            self.top.after_cancel(self._q_job)
        self._q_job = self.top.after(60, self.refresh)

    def set_mode(self, i):
        self.mode = i
        self.refresh()

    def refresh(self):
        self._q_job = None
        q = self.qv.get()
        key = self.MODES[self.mode][0]
        st = self.app.store
        if key == "snip":
            res = [dict(s, kind="snip") for s in st.snippets(q)]
            total = len(res)
        else:
            r = st.search(q, key, limit=80)
            res, total = r["rows"], r["total"]
            if key == "all" and q.strip():
                res = [dict(s, kind="snip") for s in st.snippets(q)[:3]] + res
        self.res = res
        self.sel = 0
        self.off = 0
        for i, t in enumerate(self.tabs):
            on = i == self.mode
            t.configure(bg=ACCENT if on else BG, fg="#ffffff" if on else MUTED)
        note = ""
        if key != "snip":
            note = " · ".join(x for x in (r.get("interp"), r.get("fuzzy") and f"“{r['fuzzy']}” için") if x)
        self.count.configure(text="  ·  ".join(x for x in (note, f"{total} öğe" if total else "") if x))
        self.render()

    def title_of(self, d):
        if d["kind"] == "snip":
            return d["name"] or d["trig"]
        if d["kind"] == "image":
            return d.get("name") or "Resim"
        if d["kind"] == "files":
            fs = d["files"]
            return os.path.basename(fs[0].rstrip("\\")) + (f"  +{len(fs) - 1} öğe" if len(fs) > 1 else "")
        return " ".join(d["text"].split())[:150] or "(boş)"

    def meta_of(self, d):
        if d["kind"] == "snip":
            body = " ".join(d["body"].split())[:80]
            return (d["trig"] + "  ·  " if d["trig"] else "") + body
        parts = []
        if d.get("sens"):
            parts.append(f"✱ {d['sens']}" + (f" · {d['left']} sn sonra silinecek" if "left" in d else ""))
        if d["kind"] == "image":
            parts.append(d["info"])
        elif d["kind"] == "files":
            parts.append(os.path.dirname(d["files"][0]))
        if d["app"]:
            parts.append(d["app"])
        parts.append(d["when"])
        if d.get("pinned"):
            parts.append("📌")
        return "  ·  ".join(p for p in parts if p)

    def thumb_img(self, iid, small):
        key = (iid, small)
        if key in self.imgs:
            return self.imgs[key]
        data = self.app.store.thumb(iid)
        if not data:
            return None
        if len(self.imgs) > 300:
            self.imgs.clear()
        try:
            img = tk.PhotoImage(data=base64.b64encode(data).decode())
            if small:
                f = max(1, -(-img.width() // self.px(44)), -(-img.height() // self.px(34)))
                img = img.subsample(f, f)
            else:
                f = max(1, -(-img.width() // self.px(360)))
                if f > 1:
                    img = img.subsample(f, f)
        except tk.TclError:
            return None
        self.imgs[key] = img
        return img

    def render(self):
        for i, row in enumerate(self.rows):
            idx = self.off + i
            on = idx == self.sel
            bg = SEL if on else CARD
            for w in row["ws"]:
                w.configure(bg=bg)
            if idx < len(self.res):
                d = self.res[idx]
                img = self.thumb_img(d["id"], True) if d["kind"] == "image" and d.get("thumb") else None
                if img:
                    row["ic"].configure(image=img, text="")
                else:
                    ic = "✱" if d.get("sens") else self.ICONS.get(d["kind"], "≡")
                    row["ic"].configure(image="", text=ic)
                row["num"].configure(text=str(i + 1))
                row["t1"].configure(text=self.title_of(d))
                row["t2"].configure(text=self.meta_of(d))
            else:
                row["ic"].configure(image="", text="")
                row["num"].configure(text="")
                row["t1"].configure(text="")
                row["t2"].configure(text="")
        if not self.res:
            key = self.MODES[self.mode][0]
            msg = {"snip": "Hazır metin yok.\nPanom penceresinden ekleyebilirsiniz.",
                   "pinned": "Sabitlenmiş öğe yok.\nCtrl+P ile sabitleyin; sabitlenenler hiç silinmez.",
                   "image": "Kopyalanmış resim yok."}.get(key, "Henüz bir şey kopyalanmadı." if not self.qv.get()
                                                         else "Sonuç yok.")
            self.empty.configure(text=msg)
            self.empty.place(relx=0.5, rely=0.4, anchor="center")
        else:
            self.empty.place_forget()
        self.preview()

    def preview(self):
        t = self.ptext
        t.configure(state="normal")
        t.delete("1.0", "end")
        self.pimg.pack_forget()
        t.pack(fill="both", expand=True)
        info = ""
        if self.res:
            d = self.res[self.sel]
            k = d["kind"]
            if k == "snip":
                t.insert("1.0", expand_vars(d["body"], "{pano}"))
                info = f"Hazır metin  ·  kısayol: {d['trig']}" if d["trig"] else "Hazır metin"
            elif k == "image":
                img = self.thumb_img(d["id"], False)
                if img:
                    t.pack_forget()
                    self.pimg.configure(image=img)
                    self.pimg.pack(fill="both", expand=True)
                ocr = " ".join(((self.app.store.detail(d["id"]) or {}).get("ocr") or "").split())
                info = d["info"] + (f"\nYazı (Ctrl+T ile yapıştır): {ocr[:160]}" if ocr else "")
                acts = self.smart_of(d)
                if acts:
                    info += "\n" + "\n".join(f"Alt+{i}  {x['title']}: {a['label']}" for i, (x, a) in enumerate(acts, 1))
            elif k == "files":
                t.insert("1.0", "\n".join(d["files"]))
                info = d["info"]
            else:
                if d.get("sens"):
                    t.insert("1.0", d["text"] + "\n\nHassas içerik gizlendi. Enter ile yine de yapıştırabilirsiniz.")
                else:
                    det = self.app.store.detail(d["id"]) if len(d["text"]) >= 600 else None
                    t.insert("1.0", (det["text"] if det else d["text"])[:6000])
                    acts = self.smart_of(d)
                    if acts:
                        lines, last = ["⚡ Akıllı eylemler (Alt+rakam ile yapıştır)"], None
                        for i, (x, a) in enumerate(acts, 1):
                            if x is not last:
                                lines.append(f"{x['title']}  ·  {x['info']}")
                                last = x
                            val = a.get("copy") or "açar"
                            val = " ".join(val.split())
                            lines.append(f"   Alt+{i}  {a['label']}:  {val[:70]}{'…' if len(val) > 70 else ''}")
                        t.insert("1.0", "\n".join(lines) + "\n" + "─" * 34 + "\n", "smart")
                        t.tag_configure("smart", foreground=ACCENT, font=(FONT, 9))
                info = d["info"]
            if k != "snip":
                extra = [x for x in (d.get("app"), d.get("when"), f"{d['cnt']} kez kopyalandı" if d.get("cnt", 1) > 1
                                     else "") if x]
                info = "  ·  ".join([info] + extra if info else extra)
        t.configure(state="disabled")
        self.pinfo.configure(text=info)

    def move(self, dlt):
        if not self.res:
            return "break"
        self.sel = max(0, min(len(self.res) - 1, self.sel + dlt))
        if self.sel < self.off:
            self.off = self.sel
        elif self.sel >= self.off + self.ROWS:
            self.off = self.sel - self.ROWS + 1
        self.render()
        return "break"

    def wheel(self, ev):
        step = -1 if ev.delta > 0 else 1
        mx = max(0, len(self.res) - self.ROWS)
        self.off = max(0, min(mx, self.off + step * 3))
        self.sel = max(self.off, min(self.sel, self.off + self.ROWS - 1, len(self.res) - 1))
        self.render()

    def click(self, i, double=False):
        idx = self.off + i
        if idx >= len(self.res):
            return
        self.sel = idx
        self.render()
        self.entry.focus_set()
        if double:
            self.choose(False)

    def quick(self, i):
        idx = self.off + i - 1
        if idx < len(self.res):
            self.sel = idx
            self.choose(False)

    def toggle_pin(self):
        if self.res and self.res[self.sel]["kind"] != "snip" and self.res[self.sel]["id"] > 0:
            d = self.res[self.sel]
            self.app.store.pin(d["id"], not d.get("pinned"))
            sel, off = self.sel, self.off
            self.refresh()
            self.sel, self.off = min(sel, max(0, len(self.res) - 1)), off
            self.render()

    def delete_sel(self):
        if self.res and self.res[self.sel]["kind"] != "snip":
            self.app.store.delete(self.res[self.sel]["id"])
            sel, off = self.sel, self.off
            self.refresh()
            self.sel = min(sel, max(0, len(self.res) - 1))
            self.off = min(off, self.sel)
            self.render()

    def choose(self, plain):
        if not self.res:
            return "break"
        d = self.res[self.sel]
        prev = self.prev
        self.hide()
        threading.Thread(target=self.app.paste_item, args=(d, prev, plain), daemon=True).start()
        return "break"


# ---------------------------------------------------------------- uygulama
class App:
    def __init__(self, background=False):
        self.st = load_settings()
        self.store = Store()
        self.store.seed_snippets()
        self.capture_q = queue.Queue()
        self.hb = {"capture": time.time(), "capture_busy": 0, "cleanup": time.time()}
        self.ocr = OcrWorker(self.store)
        self.ui_q = queue.Queue()
        self.url = None
        apply_theme()
        self.host = WinHost(self)
        self.expander = Expander(self)
        self.picker = Picker(self)
        self.background = background

    def ui(self, fn):
        self.ui_q.put(fn)

    def _pump(self):
        while True:
            try:
                fn = self.ui_q.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                import traceback
                traceback.print_exc()
        self.picker.root.after(30, self._pump)

    def capture_loop(self):
        while True:
            self.hb["capture"] = time.time()
            clip, src = self.capture_q.get()
            self.hb["capture_busy"] = time.time()
            try:
                iid = self.store.add(clip, src, self.st)
                kind = "dosya" if clip.get("files") else "metin" if (clip.get("text") or "").strip() else \
                    "resim" if clip.get("dib") else "bos"
                olay(f"#{clip.get('seq')} {src}: {kind} " + ("kaydedildi" if iid and iid > 0 else
                     "hassas (yalnizca bellekte, 1 dk)" if iid else "kaydedilmedi (bos ya da hassas/hic kaydetme)"))
                if iid and clip.get("dib") and not clip.get("text") and not clip.get("files"):
                    self.ocr.add(iid)
            except Exception as ex:
                olay(f"#{clip.get('seq')} {src}: HATA {ex!r}")
                import traceback
                traceback.print_exc()
            finally:
                self.hb["capture_busy"] = 0

    def backup(self, force=False):
        """Hazir metinleri gunde bir kez yedekler (yedekler\\Panom yedek YYYY-MM-DD.json, son 14 gun).
        Dosya, Hazir metinler > Ice aktar ile geri yuklenebilir. Pano gecmisi gizlilik icin yedeklenmez."""
        name = "Panom yedek %s.json" % datetime.now().strftime("%Y-%m-%d")
        path = os.path.join(BACKUP_DIR, name)
        if os.path.exists(path) and not force:
            return name
        items = [{k: x[k] for k in ("trig", "name", "body", "cat")} for x in self.store.snippets()]
        if not items and not force:
            return None
        os.makedirs(BACKUP_DIR, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"panom_hazir_metinler": 1, "tarih": datetime.now().isoformat(timespec="seconds"),
                       "items": items}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        olds = sorted(x for x in os.listdir(BACKUP_DIR) if re.fullmatch(r"Panom yedek \d{4}-\d{2}-\d{2}\.json", x))
        for old in olds[:-KEEP_BACKUPS]:
            try:
                os.remove(os.path.join(BACKUP_DIR, old))
            except OSError:
                pass
        return name

    def backups(self):
        try:
            names = sorted((x for x in os.listdir(BACKUP_DIR) if x.endswith(".json")), reverse=True)
        except OSError:
            names = []
        return names

    def cleanup_loop(self):
        while True:
            self.hb["cleanup"] = time.time()
            try:
                if self.url:
                    write_port_file(self.url)  # baska bir kopya uzerine yazdiysa duzelt (yoksa kisayol/guncelleme ulasamaz)
                self.store.cleanup(self.st)
                if time.time() - getattr(self, "_maint", 0) > 3600:
                    self._maint = time.time()
                    self.store.maintain()
                self.backup()
            except Exception:
                import traceback
                traceback.print_exc()
            time.sleep(10)

    def watchdog(self):
        """Kaydetme ya da temizlik isi takilirsa: is parcaciklarinin dokumunu hata.log'a yazar ve Panom'u
        kendiliginden yeniden baslatir. (Pano bildirimi kacarsa WinHost'taki yoklama zaten yakalar.)"""
        time.sleep(60)
        last, strikes = time.time(), 0
        while True:
            time.sleep(10)
            now = time.time()
            gap, last = now - last, now
            if gap > 30 or gap < 0:  # bilgisayar uyudu (ya da saat degisti): gecen sure takilma degildir
                olay(f"uykudan uyanildi ({int(gap // 60)} dk)")
                self.hb.update(capture=now, cleanup=now)
                if self.hb.get("capture_busy"):
                    self.hb["capture_busy"] = now
                strikes = 0
                if self.st.get("expand"):  # Windows uykudan sonra klavye kancasini sessizce birakabiliyor
                    self.expander.restart()
                continue
            why = None
            busy = self.hb.get("capture_busy") or 0
            if busy and now - busy > 60:
                why = "kaydetme isi 60 sn'dir bitmedi"
            elif self.capture_q.qsize() and now - self.hb["capture"] > 60:
                why = "kaydetme kuyrugu 60 sn'dir islenmiyor"
            elif now - self.hb["cleanup"] > 120:
                why = "temizlik isi 120 sn'dir calismadi"
            strikes = strikes + 1 if why else 0
            if strikes >= 3:  # arka arkaya 3 olcum (30 sn): gercek takilma
                self.restart(why)

    def restart(self, why):
        import faulthandler
        olay(f"TAKILMA: {why}; Panom yeniden baslatiliyor")
        try:
            with open(os.path.join(APP_DIR, "hata.log"), "a", encoding="utf-8") as f:
                f.write(f"\n[{datetime.now():%d.%m.%Y %H:%M:%S}] TAKILMA: {why}. Is parcaciklari:\n")
                f.flush()
                faulthandler.dump_traceback(file=f, all_threads=True)
        except Exception:
            pass
        args = [sys.executable] + ([] if getattr(sys, "frozen", False) else [os.path.abspath(__file__)])
        try:
            spawn_self(args + ["--arka", "--yeniden"])
        except OSError:
            pass
        self.quit()

    def refresh_triggers(self):
        self.expander.set_triggers(self.store.triggers())

    def update_settings(self, ch):
        old = dict(self.st)
        for k, v in ch.items():
            if k in DEFAULTS:
                self.st[k] = v
        if isinstance(self.st.get("exclude"), str):
            self.st["exclude"] = [x.strip() for x in re.split(r"[\n,;]", self.st["exclude"]) if x.strip()]
        for k in ("max_items", "max_days"):
            try:
                self.st[k] = max(0, int(self.st[k]))
            except (TypeError, ValueError):
                self.st[k] = DEFAULTS[k]
        save_settings(self.st)
        if self.st["hotkey"] != old.get("hotkey"):
            self.host.call(self.host.register_hotkey)
        if self.st["expand"] != old.get("expand"):
            self.expander.start() if self.st["expand"] else self.expander.stop()
        self.host.call(self.host.update_tray)
        return self.st

    def type_text(self, body):
        """Imlecin oldugu yere metin yazar. Kisa tek satir: tus olarak; uzun: pano uzerinden (sonra pano geri yuklenir)."""
        if len(body) <= 60 and "\n" not in body:
            send_unicode(body)
            return
        snap = self.host.snapshot()
        self.host.set_clip({"text": body})
        time.sleep(0.03)
        send_ctrl_v()
        time.sleep(0.45)
        if snap and (snap.get("text") is not None or snap.get("files") or snap.get("dib") or snap.get("fmts")):
            self.host.set_clip(snap)

    def paste_item(self, d, prev, plain):
        try:
            if d["kind"] == "ocrtext":
                clip = {"text": d["text"]}
            elif d["kind"] == "snip":
                sn = self.store.snippet_get(sid=d["id"])
                if not sn:
                    return
                answers = {}
                labels = ask_labels(sn["body"])
                if labels:
                    answers = self.ask_fields(sn["name"] or sn["trig"], labels)
                    if answers is None:
                        return
                clip = {"text": expand_vars(sn["body"], self.store.latest_text(), answers)}
            else:
                clip = self.store.get_clip(d["id"])
                if not clip:
                    return
                self.store.touch(d["id"])
            self.host.set_clip(clip, plain)
            if not prev:
                return  # tepsiden acildi: yalnizca panoya kopyala
            time.sleep(0.05)
            force_foreground(prev)
            time.sleep(0.08)
            release_modifiers()
            send_ctrl_v()
        except Exception:
            import traceback
            traceback.print_exc()

    def ask_fields(self, title, labels):
        """Hazir metindeki {sor:...} alanlari icin kucuk bir pencere acar; cevaplari (iptalde None) dondurur."""
        box, ev = {}, threading.Event()
        self.ui(lambda: self.picker.ask(title, labels, box, ev))
        ev.wait(600)
        return box.get("r")

    def open_panel(self):
        if self.url and not os.environ.get("PANOM_NOWINDOW"):  # PANOM_NOWINDOW: otomatik testlerde pencere acma
            threading.Thread(target=open_window, args=(self.url,), daemon=True).start()

    def quit(self):
        try:
            self.store.close()  # bekleyen degisiklikleri ana dosyaya isle
        except Exception:
            pass
        try:
            self.host.remove_tray()
            self.expander.stop()
            os.remove(PORT_FILE)
        except OSError:
            pass
        os._exit(0)

    def run(self):
        self.host.start()
        self.host.ready.wait(5)
        threading.Thread(target=self.capture_loop, daemon=True, name="kaydet").start()
        threading.Thread(target=self.cleanup_loop, daemon=True, name="temizle").start()
        threading.Thread(target=self.watchdog, daemon=True, name="bekci").start()
        self.ocr.start()
        self.refresh_triggers()
        if self.st.get("expand"):
            self.expander.start()
        self.url = start_server(self)
        hk = HOTKEYS.get(self.st["hotkey"], self.st["hotkey"])
        rec = self.store.recovered
        if rec:
            self.host.call(lambda: self.host.balloon(
                "Panom veritabanını onardı", f"Bozulan veritabanından {rec['items']} kayıt ve {rec['snippets']} hazır "
                f"metin kurtarıldı" + (f"; {rec['lost']} kayıt okunamadı." if rec["lost"] else ".")))
        if not self.host.hotkey_ok:
            self.host.call(lambda: self.host.balloon("Panom", f"{hk} kısayolu başka bir program tarafından "
                                                              "kullanılıyor. Ayarlardan başka bir kısayol seçin."))
        elif "--kuruldu" in sys.argv:
            self.host.call(lambda: self.host.balloon("Panom kuruldu", f"Masaüstünde ve Başlat menüsünde Panom kısayolu "
                                                                      f"var. {hk} ile pano geçmişini açın."))
        elif not self.background:
            self.host.call(lambda: self.host.balloon("Panom çalışıyor", f"{hk} ile pano geçmişini açın. "
                                                                        "Simgeye tıklayınca Panom penceresi açılır."))
        if not self.background:
            self.open_panel()
        self.picker.root.after(30, self._pump)
        self.picker.root.mainloop()


# ---------------------------------------------------------------- panel (yerel web arayuzu)
APP = None


class Handler(BaseHTTPRequestHandler):
    server_version = "Panom"

    def log_message(self, *a):
        pass

    def _host_ok(self):
        return (self.headers.get("Host") or "").split(":")[0] in ("127.0.0.1", "localhost")

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden"})
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        if u.path == "/favicon.ico":
            with open(ICO_PATH, "rb") as f:
                return self._send(200, f.read(), "image/x-icon")
        if (qs.get("t") or [""])[0] != TOKEN:
            return self._send(403, "Bu sayfa yalnızca Panom uygulamasından açılabilir.", "text/plain; charset=utf-8")
        s = APP.store
        if u.path == "/":
            with open(HTML_PATH, encoding="utf-8") as f:
                return self._send(200, f.read().replace("__TOKEN__", TOKEN), "text/html; charset=utf-8")
        try:
            iid = int((qs.get("id") or ["0"])[0])
        except ValueError:
            iid = 0
        if u.path == "/thumb":
            data = s.thumb(iid)
            return self._send(200, data, "image/png") if data else self._send(404, b"")
        if u.path == "/img":
            data = s.image_bmp(iid)
            return self._send(200, data, "image/bmp") if data else self._send(404, b"")
        self._send(404, {"error": "yok"})

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden"})
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        if (qs.get("t") or [""])[0] != TOKEN:
            return self._send(403, {"error": "forbidden"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            p = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except ValueError:
            p = {}
        a, s = APP, APP.store
        r = u.path
        try:
            if r == "/api/state":
                out = {"ver": s.ver, "snip_ver": s.snip_ver, "paused": a.st.get("paused"),
                       "hotkey": HOTKEYS.get(a.st["hotkey"], a.st["hotkey"]), "hotkey_ok": a.host.hotkey_ok,
                       "expand": a.st.get("expand"), **s.stats()}
            elif r == "/api/items":
                out = s.search(p.get("q", ""), p.get("mode", "all"), int(p.get("limit", 60)), int(p.get("offset", 0)),
                               p.get("since"), p.get("until"), p.get("app"))
            elif r == "/api/apps":
                out = {"rows": s.apps()}
            elif r == "/api/open":
                url = str(p.get("url") or "")
                if re.match(r"(https?://|mailto:)", url, re.I):
                    os.startfile(url)
                out = {}
            elif r == "/api/merge":
                table = p.get("table") or ""
                if p.get("item"):
                    clip = s.get_clip(int(p["item"])) or {}
                    table = clip.get("text") or ""
                out = merge_rows(table, bool(p.get("header", True)), p.get("template") or "", p.get("answers") or {})
                out["table_text"] = table if p.get("item") else None
            elif r == "/api/copy_text":
                a.host.set_clip({"text": str(p.get("text") or "")})
                out = {}
            elif r == "/api/item":
                out = s.detail(int(p["id"])) or {}
            elif r == "/api/copy":
                clip = s.get_clip(int(p["id"]))
                if clip:
                    a.host.set_clip(clip, bool(p.get("plain")))
                    s.touch(int(p["id"]))
                out = {}
            elif r == "/api/pin":
                s.pin(int(p["id"]), bool(p.get("on")))
                out = {}
            elif r == "/api/delete":
                s.delete(int(p["id"]))
                out = {}
            elif r == "/api/clear":
                out = {"deleted": s.clear()}
            elif r == "/api/snippets":
                out = {"rows": s.snippets(p.get("q", ""))}
            elif r == "/api/snippet_save":
                try:
                    out = {"id": s.snippet_save(p)}
                except ValueError as ex:
                    out = {"error": str(ex)}
                a.refresh_triggers()
            elif r == "/api/snippet_delete":
                s.snippet_delete(int(p["id"]))
                a.refresh_triggers()
                out = {}
            elif r == "/api/snippet_copy":
                sn = s.snippet_get(sid=int(p["id"]))
                if sn:
                    a.host.set_clip({"text": expand_vars(sn["body"], s.latest_text(), p.get("answers") or {})})
                out = {}
            elif r == "/api/snippet_import":
                added = updated = 0
                have = {x["trig"].lower(): x["id"] for x in s.snippets() if x["trig"]}
                for it in p.get("items") or []:
                    if not isinstance(it, dict) or not (it.get("body") or "").strip():
                        continue
                    d = {k: it.get(k, "") for k in ("trig", "name", "body", "cat")}
                    sid = have.get((d["trig"] or "").lower())
                    if sid:
                        d["id"] = sid
                    try:
                        s.snippet_save(d)
                        updated += bool(sid)
                        added += not sid
                    except ValueError:
                        pass
                a.refresh_triggers()
                out = {"added": added, "updated": updated}
            elif r == "/api/settings":
                if p.get("set"):
                    if "startup" in p["set"]:
                        set_startup(bool(p["set"].pop("startup")))
                    a.update_settings(p["set"])
                out = dict(a.st, startup=startup_enabled(), hotkeys=HOTKEYS, hotkey_ok=a.host.hotkey_ok,
                           data_dir=APP_DIR, version=VERSION, installed=installed(), prog_dir=PROG_DIR)
            elif r == "/api/opendir":
                if p.get("which") == "yedek":
                    os.makedirs(BACKUP_DIR, exist_ok=True)
                    os.startfile(BACKUP_DIR)
                else:
                    os.startfile(APP_DIR)
                out = {}
            elif r == "/api/backup":
                name = a.backup(force=True)
                out = {"name": name, "backups": a.backups()}
            elif r == "/api/backups":
                out = {"backups": a.backups(), "dir": BACKUP_DIR}
            elif r == "/api/restart":  # bakim/test: Panom'u temiz bir kopyayla yeniden baslat
                threading.Timer(0.2, lambda: a.restart("istek uzerine")).start()
                out = {}
            elif r == "/api/quit":
                threading.Timer(0.2, a.quit).start()
                out = {}
            elif r == "/api/uninstall":
                if installed():
                    spawn_self([PROG_EXE, "--kaldir"], cwd=os.environ.get("TEMP") or None)
                    out = {}
                else:
                    out = {"error": "Panom kurulu olarak çalışmıyor (geliştirme sürümü)."}
            elif r == "/api/show":
                a.open_panel()
                out = {}
            else:
                return self._send(404, {"error": "yok"})
        except Exception as ex:
            import traceback
            traceback.print_exc()
            return self._send(500, {"error": str(ex)})
        self._send(200, out)


def write_port_file(url):
    """Calisan Panom'un adresi. Kisayol ve guncelleme bu dosyadan calisan kopyaya ulasir."""
    info = {"url": url, "pid": os.getpid()}
    try:
        with open(PORT_FILE, encoding="utf-8") as f:
            if json.load(f) == info:
                return
    except (OSError, ValueError):
        pass
    tmp = PORT_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(info, f)
    os.replace(tmp, PORT_FILE)


def start_server(app):
    global APP
    APP = app

    class _Srv(ThreadingHTTPServer):
        allow_reuse_address = False
        daemon_threads = True

        def server_bind(self):
            import socket
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    srv = None
    for port in (47431, 47432, 47433, 47434, 0):  # sabit port: pencere boyutu/ayarlari adrese bagli kalir
        try:
            srv = _Srv(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    url = f"http://127.0.0.1:{srv.server_address[1]}/?t={TOKEN}"
    write_port_file(url)
    threading.Thread(target=srv.serve_forever, daemon=True, name="sunucu").start()
    return url


def find_browser():
    for base in (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("LOCALAPPDATA", "")):
        for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            pth = os.path.join(base, rel)
            if os.path.isfile(pth):
                return pth
    return None


def find_panel_window():
    """Acik olan Panom penceresini (Edge/Chrome uygulama penceresi) bulur."""
    found = []
    enum_proc = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, LPARAM)

    def cb(hwnd, _):
        if u32.IsWindowVisible(hwnd):
            n = u32.GetWindowTextLengthW(hwnd)
            if 0 < n < 64:
                buf = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value == APP_NAME and process_name(hwnd) in ("msedge.exe", "chrome.exe"):
                    found.append(hwnd)
                    return False
        return True
    u32.EnumWindows(enum_proc(cb), 0)
    return found[0] if found else None


def open_window(url):
    """Panom penceresini acar (adres cubugu olmayan Edge/Chrome penceresi); zaten aciksa one getirir."""
    try:
        hwnd = find_panel_window()
        if hwnd:
            force_foreground(hwnd)
            return
    except Exception:
        pass
    try:
        u32.AllowSetForegroundWindow(0xFFFFFFFF)  # acilan tarayici penceresi one gelebilsin
    except Exception:
        pass
    br = find_browser()
    if not br:
        import webbrowser
        webbrowser.open(url)
        return
    profile = os.path.join(APP_DIR, "pencere")
    subprocess.Popen([br, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run",
                      "--no-default-browser-check", "--disable-sync", "--disable-features=Translate,msEdgeSidebarV2",
                      "--window-size=1180,800", "--lang=tr"], creationflags=NO_WINDOW)
    # Yeni pencere bazen diger pencerelerin arkasinda acilir ("tiklayinca acilmiyor"): gorunene kadar bekle, one getir.
    end = time.time() + 8
    while time.time() < end:
        time.sleep(0.25)
        try:
            hwnd = find_panel_window()
        except Exception:
            hwnd = None
        if hwnd:
            time.sleep(0.3)
            force_foreground(hwnd)
            return


def setup_error_log():
    import traceback
    os.makedirs(APP_DIR, exist_ok=True)
    path = os.path.join(APP_DIR, "hata.log")
    try:
        if os.path.getsize(path) > 500_000:  # eski hatalar birikmesin: son bolumu tut
            with open(path, encoding="utf-8", errors="replace") as f:
                tail = f.read()[-100_000:]
            with open(path, "w", encoding="utf-8") as f:
                f.write(tail)
    except OSError:
        pass
    log = open(path, "a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = log
    if sys.stdout is None:
        sys.stdout = log

    def write(kind, et, ev, tb):
        log.write(f"\n[{datetime.now():%d.%m.%Y %H:%M:%S}] {kind}\n" + "".join(traceback.format_exception(et, ev, tb)))

    sys.excepthook = lambda et, ev, tb: write("hata", et, ev, tb)
    threading.excepthook = lambda a: write(f"is parcacigi {a.thread.name if a.thread else ''}",
                                           a.exc_type, a.exc_value, a.exc_traceback)


def already_running(background):
    """Panom zaten aciksa (arka planda calisiyorsa) onun penceresini acar ve True dondurur."""
    name = "Panom_" + hashlib.md5(APP_DIR.lower().encode()).hexdigest()[:12]
    already_running._m = k32.CreateMutexW(None, False, name)
    if "--yeniden" in sys.argv:  # kendini yeniden baslatma: eski kopyanin kapanmasini bekle
        end = time.time() + 20
        while ctypes.get_last_error() == 183 and time.time() < end:
            k32.CloseHandle(already_running._m)
            time.sleep(0.5)
            already_running._m = k32.CreateMutexW(None, False, name)
    if ctypes.get_last_error() != 183:
        return False
    if not background:
        # Pencereyi bu surec acar: kullanicinin tiklamasi one gelme iznini bu surece verir. Arka plandaki
        # kopyaya devredilirse Windows pencereyi diger pencerelerin arkasinda acar ("tiklayinca acilmiyor").
        try:
            with open(PORT_FILE, encoding="utf-8") as f:
                open_window(json.load(f)["url"])
        except Exception:
            import traceback
            traceback.print_exc()
    return True


# ---------------------------------------------------------------- kurulum / kaldirma (masaustu uygulamasi)
PROG_DIR = os.environ.get("PANOM_PROGRAM_DIR") or os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Programs", APP_NAME)
PROG_EXE = os.path.join(PROG_DIR, APP_NAME + ".exe")
UNINST_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Panom"


def special_folder(csidl):
    buf = ctypes.create_unicode_buffer(520)
    ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
    return buf.value


def shortcut_paths():
    """Masaustu ve Baslat menusu kisayollari (OneDrive'a tasinmis masaustu da dogru bulunur)."""
    base = os.environ.get("PANOM_SHORTCUT_DIR")
    if base:
        return [os.path.join(base, "Masaustu", APP_NAME + ".lnk"), os.path.join(base, "Baslat", APP_NAME + ".lnk")]
    return [os.path.join(special_folder(0x10), APP_NAME + ".lnk"), os.path.join(special_folder(0x02), APP_NAME + ".lnk")]


def make_shortcut(lnk, target):
    os.makedirs(os.path.dirname(lnk), exist_ok=True)
    q = lambda x: "'" + x.replace("'", "''") + "'"
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(lnk)}); $s.TargetPath={q(target)}; "
          f"$s.WorkingDirectory={q(os.path.dirname(target))}; $s.IconLocation={q(target + ',0')}; "
          f"$s.Description='Pano geçmişi ve hazır metinler'; $s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], creationflags=NO_WINDOW,
                   capture_output=True, timeout=60)
    return os.path.isfile(lnk)


def register_uninstall():
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINST_KEY) as k:
        for n, v in {"DisplayName": APP_NAME, "DisplayVersion": VERSION, "Publisher": APP_NAME,
                     "DisplayIcon": PROG_EXE, "InstallLocation": PROG_DIR,
                     "UninstallString": f'"{PROG_EXE}" --kaldir',
                     "Comments": "Pano geçmişi ve hazır metinler"}.items():
            winreg.SetValueEx(k, n, 0, winreg.REG_SZ, v)
        for n in ("NoModify", "NoRepair"):
            winreg.SetValueEx(k, n, 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, os.path.getsize(PROG_EXE) // 1024)


def kill_other_copies():
    """Kurulu Panom.exe'nin bu surec ve baslaticisi disindaki kopyalarini kapatir."""
    me, parent = os.getpid(), os.getppid()
    ps = (f"Get-CimInstance Win32_Process -Filter \"Name='{APP_NAME}.exe'\" | ? {{ $_.ProcessId -ne {me} -and "
          f"$_.ProcessId -ne {parent} -and $_.ExecutablePath -eq '{PROG_EXE}' }} | % {{ Stop-Process -Id $_.ProcessId -Force }}")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], creationflags=NO_WINDOW,
                   capture_output=True, timeout=30)
    time.sleep(1)
    try:
        os.remove(PORT_FILE)
    except OSError:
        pass


def stop_running(wait=10):
    """Calisan Panom'u kapatir (guncelleme ya da kaldirma icin). Yanit vermezse dogrudan kapatir."""
    try:
        with open(PORT_FILE, encoding="utf-8") as f:
            info = json.load(f)
        api = info["url"].replace("/?t=", "/api/quit?t=")
        urllib.request.urlopen(urllib.request.Request(api, data=b"{}", method="POST"), timeout=3).read()
    except Exception:
        kill_other_copies()
        return
    end = time.time() + wait
    while time.time() < end and os.path.exists(PORT_FILE):
        time.sleep(0.2)
    time.sleep(0.5)


def installed():
    return getattr(sys, "frozen", False) and os.path.normcase(os.path.abspath(sys.executable)) == os.path.normcase(PROG_EXE)


def install_self():
    """Exe baska bir yerden (Indirilenler, masaustu...) acildiysa kendini Programlar klasorune kurar,
    masaustune ve Baslat menusune kisayol koyar, 'Uygulamalar' listesine ekler ve kurulu halini baslatir.
    Eski surum calisiyorsa once onu kapatir (guncelleme). Basarili olursa True."""
    import shutil
    try:
        os.makedirs(PROG_DIR, exist_ok=True)
        stop_running()
        for _ in range(25):
            try:
                shutil.copy2(sys.executable, PROG_EXE)
                break
            except PermissionError:
                time.sleep(0.2)
        else:
            return False
        for lnk in shortcut_paths():
            make_shortcut(lnk, PROG_EXE)
        register_uninstall()
        if startup_enabled():
            set_startup(True)  # baslangic kaydi kurulu exe'yi gostersin
        spawn_self([PROG_EXE, "--kuruldu"], cwd=PROG_DIR)
        return True
    except Exception:
        import traceback
        traceback.print_exc()
        return False


def uninstall(silent=False):
    import shutil
    import winreg
    keep = True
    if not silent:
        r = ctypes.windll.user32.MessageBoxW(
            None, "Panom bu bilgisayardan kaldırılsın mı?\n\nPano geçmişiniz ve hazır metinleriniz de silinsin mi?\n\n"
                  "Evet: her şeyi sil\nHayır: uygulamayı kaldır, verileri sakla (yeniden kurunca geri gelir)\n"
                  "İptal: vazgeç", "Panom'u kaldır", 0x3 | 0x20 | 0x100)
        if r == 2:
            return
        keep = r != 6
    stop_running()
    try:
        set_startup(False)
    except OSError:
        pass
    for lnk in shortcut_paths():
        try:
            os.remove(lnk)
        except OSError:
            pass
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINST_KEY)
    except OSError:
        pass
    if not keep:
        shutil.rmtree(APP_DIR, ignore_errors=True)
    if not silent:
        ctypes.windll.user32.MessageBoxW(None, "Panom kaldırıldı." + (" Verileriniz saklandı." if keep else ""),
                                         "Panom", 0x40)
    # Calisan exe kendini silemez: bu surec kapandiktan birkac saniye sonra klasoru sil.
    if os.path.isdir(PROG_DIR):
        subprocess.Popen(f'cmd /c ping 127.0.0.1 -n 4 >nul & rmdir /s /q "{PROG_DIR}"', creationflags=NO_WINDOW,
                         cwd=os.environ.get("TEMP") or "C:\\")


def main():
    sys.setswitchinterval(0.001)  # klavye kancasi baska is yuzunden beklemesin (yazarken gecikme olmasin)
    background = "--arka" in sys.argv
    setup_error_log()
    if "--kaldir" in sys.argv:
        uninstall(silent="--sessiz" in sys.argv)
        return
    if "--kuruldu" in sys.argv:
        time.sleep(0.5)  # kuran surecin kapanmasini bekle
    elif getattr(sys, "frozen", False) and not installed() and "--kurma" not in sys.argv:
        if install_self():
            return
    if already_running(background):
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    App(background).run()


if __name__ == "__main__":
    main()
