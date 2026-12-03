"""Logika inti aplikasi latihan SKD CPNS (tanpa Streamlit, sehingga mudah diuji)."""
from __future__ import annotations

import json
import os
import random
import re
import tempfile
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
LETTERS = "ABCDE"
CATS = ["TWK", "TIU", "TKP"]
CAT_NAMES = {"TWK": "Tes Wawasan Kebangsaan", "TIU": "Tes Intelegensia Umum", "TKP": "Tes Karakteristik Pribadi"}
CAT_COUNT = {"TWK": 30, "TIU": 35, "TKP": 45}
CAT_MAX = {"TWK": 150, "TIU": 175, "TKP": 225}
PASSING = {"TWK": 65, "TIU": 80, "TKP": 166}      # ambang formasi umum 2023-2024 (cek pengumuman terbaru)
BUDGET = {"TWK": 40, "TIU": 77, "TKP": 47}        # detik per soal (dari saran waktu di catatan trik)
EXAM_SECONDS = 100 * 60
MIN_N = 3                                         # minimal soal agar sebuah area dianggap punya data cukup

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("Asia/Jakarta")
except Exception:                                  # tzdata tidak ada
    TZ = timezone(timedelta(hours=7))


def now() -> datetime:
    return datetime.now(TZ)


def today() -> date:
    return now().date()


# ---------------------------------------------------------------- data
def find_file(rel: str) -> Path:
    """Cari file data/gambar di lokasi semestinya (mis. data/questions.json); bila repo di-upload tanpa
    folder, cari juga di akar repo."""
    p = BASE / rel
    if p.exists():
        return p
    alt = BASE / Path(rel).name
    if alt.exists():
        return alt
    raise FileNotFoundError(f"File '{rel}' tidak ditemukan di repo. Pastikan file tersebut ikut di-upload ke GitHub.")


def load_bank() -> list[dict]:
    return json.loads(find_file("data/questions.json").read_text(encoding="utf-8"))


def load_tricks() -> dict:
    return json.loads(find_file("data/tricks.json").read_text(encoding="utf-8"))


def trick_index(tricks: dict) -> dict:
    out = {}
    for sec in tricks["sections"]:
        for it in sec["items"]:
            out[it["id"]] = dict(it, section=sec["title"])
    return out


def bank_index(bank: list[dict]) -> dict:
    return {q["id"]: q for q in bank}


# ---------------------------------------------------------------- skor
def points_for(q: dict, chosen: str | None) -> int:
    if not chosen or chosen not in q["scores"]:
        return 0
    return int(q["scores"][chosen])


def max_points(q: dict) -> int:
    return 5


def session_limit(qids: list[int], bidx: dict) -> int:
    return int(sum(bidx[i]["budget"] for i in qids))


# ---------------------------------------------------------------- soal harian
def _quota(n: int) -> dict:
    """Pembagian jumlah soal per kategori sesuai proporsi SKD (30:35:45), metode sisa terbesar."""
    tot = sum(CAT_COUNT.values())
    raw = {c: n * CAT_COUNT[c] / tot for c in CATS}
    base = {c: int(raw[c]) for c in CATS}
    left = n - sum(base.values())
    for c in sorted(CATS, key=lambda c: raw[c] - base[c], reverse=True)[:left]:
        base[c] += 1
    return base


def daily_ids(day: date, n: int, bank: list[dict]) -> list[int]:
    """Set soal harian: deterministik per tanggal, berganti tiap hari, berputar tanpa pengulangan
    sampai seluruh bank di tiap kategori terpakai."""
    quota = _quota(n)
    d = (day - date(2026, 1, 1)).days
    out = []
    for c in CATS:
        ids = sorted(q["id"] for q in bank if q["cat"] == c)
        random.Random(f"cpns2026-{c}").shuffle(ids)
        k = min(quota[c], len(ids))
        start = (d * k) % len(ids) if ids else 0
        out += [ids[(start + j) % len(ids)] for j in range(k)]
    return out


def focus_ids(bank, records, cat, subs, n, prioritize_weak, seed=None):
    pool = [q for q in bank if q["cat"] == cat and (not subs or q["sub"] in subs)]
    att, miss = defaultdict(int), defaultdict(int)
    for r in records:
        att[r["qid"]] += 1
        if r["pts"] < 5:
            miss[r["qid"]] += 1
    rnd = random.Random(seed)
    rnd.shuffle(pool)
    if prioritize_weak:
        pool.sort(key=lambda q: (-miss[q["id"]], att[q["id"]]))
    else:
        pool.sort(key=lambda q: att[q["id"]])
    chosen = [q["id"] for q in pool[:n]]
    rnd.shuffle(chosen)
    return chosen


def exam_ids(bank):
    return [q["id"] for q in sorted(bank, key=lambda q: q["id"])]


# ---------------------------------------------------------------- penyimpanan
def safe_profile(name: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "", (name or "").strip().lower())
    return s[:30] or "saya"


def progress_path(profile: str) -> Path:
    d = BASE / "user_data"
    d.mkdir(exist_ok=True)
    return d / f"progress_{safe_profile(profile)}.json"


def load_records(profile: str) -> list[dict]:
    p = progress_path(profile)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        recs = data.get("records", [])
        return [r for r in recs if _valid_record(r)]
    except Exception:
        return []


def _valid_record(r) -> bool:
    return isinstance(r, dict) and all(k in r for k in ("ts", "date", "sid", "mode", "qid", "ch", "pts", "t"))


def save_records(profile: str, records: list[dict]) -> bool:
    p = progress_path(profile)
    try:
        fd, tmp = tempfile.mkstemp(dir=str(p.parent), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "records": records}, f, ensure_ascii=False)
        os.replace(tmp, p)
        return True
    except Exception:
        return False


def make_record(sid: str, mode: str, q: dict, chosen: str | None, seconds: float) -> dict:
    n = now()
    return {"ts": n.isoformat(timespec="seconds"), "date": n.date().isoformat(), "sid": sid, "mode": mode,
            "qid": q["id"], "ch": chosen or "", "pts": points_for(q, chosen), "t": round(float(seconds), 1)}


def merge_records(existing: list[dict], incoming: list[dict]) -> tuple[list[dict], int]:
    seen = {(r["ts"], r["sid"], r["qid"]) for r in existing}
    out, added = list(existing), 0
    for r in incoming:
        if _valid_record(r) and (r["ts"], r["sid"], r["qid"]) not in seen:
            out.append(r)
            seen.add((r["ts"], r["sid"], r["qid"]))
            added += 1
    out.sort(key=lambda r: r["ts"])
    return out, added


def export_json(records: list[dict]) -> str:
    return json.dumps({"version": 1, "records": records}, ensure_ascii=False)


def parse_import(raw: bytes | str) -> list[dict]:
    data = json.loads(raw)
    recs = data["records"] if isinstance(data, dict) else data
    return [r for r in recs if _valid_record(r)]


# ---------------------------------------------------------------- statistik
def _agg():
    return {"n": 0, "pts": 0, "max": 0, "time": 0.0, "budget": 0.0, "over": 0, "full": 0}


def _add(a, q, r):
    a["n"] += 1
    a["pts"] += r["pts"]
    a["max"] += 5
    a["time"] += r["t"]
    a["budget"] += q["budget"]
    a["over"] += 1 if r["t"] > q["budget"] else 0
    a["full"] += 1 if r["pts"] == 5 else 0


def _fin(a):
    n = a["n"]
    a["pct"] = round(100 * a["pts"] / a["max"], 1) if a["max"] else 0.0
    a["avg_t"] = round(a["time"] / n, 1) if n else 0.0
    a["avg_b"] = round(a["budget"] / n, 1) if n else 0.0
    a["ratio"] = round(a["time"] / a["budget"], 2) if a["budget"] else 0.0
    a["over_pct"] = round(100 * a["over"] / n, 1) if n else 0.0
    a["time_total"] = round(a["time"], 0)
    return a


def compute_stats(records: list[dict], bank: list[dict]) -> dict:
    bidx = bank_index(bank)
    by_cat, by_sub, by_andalan, by_trick = (defaultdict(_agg) for _ in range(4))
    by_day, by_q = defaultdict(_agg), defaultdict(lambda: {"att": 0, "miss": 0, "last": ""})
    total = _agg()
    sub_cat = {}
    for r in records:
        q = bidx.get(r["qid"])
        if not q:
            continue
        _add(total, q, r)
        _add(by_cat[q["cat"]], q, r)
        _add(by_sub[(q["cat"], q["sub"])], q, r)
        sub_cat[q["sub"]] = q["cat"]
        if q.get("andalan"):
            _add(by_andalan[q["andalan"]], q, r)
        for t in q["tricks"]:
            _add(by_trick[t], q, r)
        _add(by_day[r["date"]], q, r)
        b = by_q[q["id"]]
        b["att"] += 1
        b["miss"] += 1 if r["pts"] < 5 else 0
        b["last"] = r["ts"]
    out = {
        "total": _fin(total),
        "cat": {c: _fin(by_cat[c]) for c in CATS if c in by_cat},
        "sub": {k: _fin(v) for k, v in by_sub.items()},
        "andalan": {k: _fin(v) for k, v in by_andalan.items()},
        "trick": {k: _fin(v) for k, v in by_trick.items()},
        "day": {k: _fin(v) for k, v in sorted(by_day.items())},
        "questions": dict(by_q),
    }
    out["projection"] = projection(out["cat"])
    out["streak"] = streak_days(list(by_day.keys()))
    return out


def projection(cat_stats: dict) -> dict:
    """Proyeksi nilai SKD kasar dari persentase skor per kategori (hanya jika data cukup)."""
    res = {}
    for c in CATS:
        s = cat_stats.get(c)
        if s and s["n"] >= MIN_N:
            val = round(s["pct"] / 100 * CAT_MAX[c])
            res[c] = {"proj": val, "pass": PASSING[c], "ok": val >= PASSING[c], "n": s["n"]}
    return res


def streak_days(days: list[str]) -> int:
    ds = {date.fromisoformat(d) for d in days}
    if not ds:
        return 0
    cur = today()
    if cur not in ds:
        cur -= timedelta(days=1)
    n = 0
    while cur in ds:
        n += 1
        cur -= timedelta(days=1)
    return n


def advice(stats: dict, bank: list[dict], tindex: dict, records: list[dict]) -> list[dict]:
    """Saran berbasis aturan (selalu tersedia tanpa AI). Setiap saran: {kind, title, text}."""
    bidx = bank_index(bank)
    out = []
    if not stats["total"]["n"]:
        return out
    wrong_by_sub = defaultdict(lambda: defaultdict(int))
    for r in records:
        q = bidx.get(r["qid"])
        if q and r["pts"] < 5:
            for t in q["tricks"]:
                wrong_by_sub[(q["cat"], q["sub"])][t] += 1
    weak = sorted([(k, v) for k, v in stats["sub"].items() if v["n"] >= 2 and v["pct"] < 75], key=lambda kv: kv[1]["pct"])
    for (cat, sub), v in weak[:4]:
        tid_counts = wrong_by_sub[(cat, sub)]
        tids = [t for t, _ in sorted(tid_counts.items(), key=lambda x: -x[1])][:2]
        tips = " ".join(f"**{tindex[t]['title']}** — {tindex[t]['tip']}" for t in tids if t in tindex)
        out.append({"kind": "lemah", "title": f"{cat} · {sub}: {v['pct']:.0f}% ({v['n']} soal)",
                    "text": tips or "Ulangi soal bagian ini sambil menerapkan rumus 4 langkah."})
    for k, v in stats["andalan"].items():
        if v["n"] >= MIN_N and v["pct"] < 70:
            if k == "HAFALAN":
                out.append({"kind": "lemah", "title": f"Soal hafalan TWK: {v['pct']:.0f}%",
                            "text": "Trik saja tidak cukup di soal ini. Jadwalkan hafalan harian (tanggal, pasal, lembaga) dan ulangi 5 menit tiap hari."})
            elif k == "TRIK":
                out.append({"kind": "lemah", "title": f"Soal TWK berbasis trik: {v['pct']:.0f}%",
                            "text": "Biasakan menulis dulu nilai yang ditanyakan, lalu coret opsi yang menyimpang sebelum memilih."})
    slow = sorted([(k, v) for k, v in stats["sub"].items() if v["n"] >= 2 and v["ratio"] > 1.3], key=lambda kv: -kv[1]["ratio"])
    for (cat, sub), v in slow[:3]:
        out.append({"kind": "waktu", "title": f"Terlalu lama di {cat} · {sub}",
                    "text": f"Rata-rata {v['avg_t']:.0f} dtk per soal vs saran {v['avg_b']:.0f} dtk. Terapkan **tandai, lewati, kembali lagi**; mulai dari opsi yang bisa dicoret cepat."})
    rushed = [(k, v) for k, v in stats["sub"].items() if v["n"] >= 2 and v["ratio"] < 0.5 and v["pct"] < 70]
    for (cat, sub), v in rushed[:2]:
        out.append({"kind": "waktu", "title": f"Terlalu cepat di {cat} · {sub}",
                    "text": "Waktu singkat tapi skor rendah. Sisihkan 3 detik pertama untuk **cek perintah** (KECUALI/BUKAN/negasi) dan baca kata kunci."})
    tkp = stats["cat"].get("TKP")
    if tkp and tkp["n"] >= MIN_N and tkp["pct"] < 80:
        out.append({"kind": "trik", "title": "Implementasi trik TKP",
                    "text": "Untuk setiap opsi, tanya: aktif? sesuai wewenang? tuntas? sah? Coret skor 1–2 dulu, lalu bandingkan dua opsi terbaik."})
    return out


def weak_questions(stats: dict, bank: list[dict], limit: int = 10) -> list[dict]:
    bidx = bank_index(bank)
    rows = []
    for qid, v in stats["questions"].items():
        if v["miss"]:
            q = bidx[qid]
            rows.append({"No": qid, "Tes": q["cat"], "Bagian": q["sub"], "Salah/Percobaan": f"{v['miss']}/{v['att']}",
                         "_k": (-v["miss"] / v["att"], -v["att"])})
    rows.sort(key=lambda r: r["_k"])
    for r in rows:
        r.pop("_k")
    return rows[:limit]


def fmt_time(sec: float) -> str:
    sec = max(0, int(round(sec)))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def md_escape(text: str) -> str:
    t = text.replace("\\", "\\\\")
    for ch in "*_`$~<>#[]":
        t = t.replace(ch, "\\" + ch)
    return t.replace("\n", "  \n")


def ai_payload(stats: dict, tindex: dict) -> dict:
    """Ringkasan statistik yang dikirim ke AI (tanpa data pribadi)."""
    def pack(d):
        return {k: {"soal": v["n"], "skor_persen": v["pct"], "rata_detik": v["avg_t"], "saran_detik": v["avg_b"], "lewat_waktu_persen": v["over_pct"]}
                for k, v in d.items()}
    return {
        "total": {"soal": stats["total"]["n"], "skor_persen": stats["total"]["pct"], "rata_detik": stats["total"]["avg_t"]},
        "per_tes": pack(stats["cat"]),
        "per_bagian": pack({f"{c}/{s}": v for (c, s), v in stats["sub"].items()}),
        "twk_andalan": pack(stats["andalan"]),
        "trik": {tindex[k]["title"]: {"soal": v["n"], "skor_persen": v["pct"]} for k, v in stats["trick"].items() if k in tindex},
        "proyeksi_nilai": stats["projection"],
        "ambang": PASSING,
    }


# ---------------------------------------------------------------- pembatas login
LOGIN_MAX = 5          # percobaan salah
LOGIN_WINDOW = 600     # dalam detik (10 menit)


def _attempts_path() -> Path:
    d = BASE / "user_data"
    d.mkdir(exist_ok=True)
    return d / "login_attempts.json"


def _load_fails(now_ts: float) -> list[float]:
    try:
        arr = json.loads(_attempts_path().read_text(encoding="utf-8"))
        return sorted(float(x) for x in arr if now_ts - float(x) < LOGIN_WINDOW)
    except Exception:
        return []


def login_lock_remaining(now_ts: float | None = None) -> int:
    """Sisa detik terkunci (0 = tidak terkunci). Berlaku untuk semua pengunjung, bukan per sesi."""
    t = time.time() if now_ts is None else now_ts
    f = _load_fails(t)
    if len(f) < LOGIN_MAX:
        return 0
    return max(1, int(f[len(f) - LOGIN_MAX] + LOGIN_WINDOW - t))


def login_register_fail(now_ts: float | None = None) -> None:
    t = time.time() if now_ts is None else now_ts
    f = _load_fails(t) + [t]
    try:
        _attempts_path().write_text(json.dumps(f), encoding="utf-8")
    except Exception:
        pass


def login_clear() -> None:
    try:
        _attempts_path().write_text("[]", encoding="utf-8")
    except Exception:
        pass
