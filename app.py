"""Latihan SKD CPNS 2026 - Streamlit.
Tab 1: Latihan (soal harian / fokus / simulasi) | Tab 2: Trik Saya | Tab 3: Progres & Statistik."""
from __future__ import annotations

import hmac
import json
import os
import time
from pathlib import Path

import pandas as pd
import streamlit as st

import core
import groq_client as gc

BASE = Path(__file__).resolve().parent
LET = core.LETTERS
HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
BULAN = ["", "Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"]

st.set_page_config(page_title="Latihan SKD CPNS 2026", page_icon="📝", layout="centered")


@st.cache_data(show_spinner=False)
def get_bank():
    return core.load_bank()


@st.cache_data(show_spinner=False)
def get_tricks():
    return core.load_tricks()


try:
    BANK = get_bank()
    TRICKS = get_tricks()
except FileNotFoundError as _e:
    st.error(f"⚠️ {_e}")
    st.stop()
BIDX = core.bank_index(BANK)
TIDX = core.trick_index(TRICKS)
S = st.session_state


# ============================================================ state & util
def init_state():
    S.setdefault("profile", "saya")
    S.setdefault("sess", None)
    S.setdefault("ai_cache", {})
    S.setdefault("analysis", None)
    S.setdefault("models", [])
    S.setdefault("models_tried", False)
    S.setdefault("conn_msg", None)
    S.setdefault("save_failed", False)
    if "records" not in S or S.get("loaded_profile") != S["profile"]:
        S["records"] = core.load_records(S["profile"])
        S["loaded_profile"] = S["profile"]


def secret_key() -> str:
    try:
        v = st.secrets.get("GROQ_API_KEY", "")
    except Exception:
        v = ""
    return str(v or os.environ.get("GROQ_API_KEY", "") or "").strip()


def api_key() -> str:
    return (S.get("key_input", "") or "").strip() or secret_key()


def ensure_models():
    """Ambil daftar model aktif sekali per sesi (bila kunci ada). Gagal = pakai daftar bawaan."""
    key = api_key()
    if key and not S["models"] and not S["models_tried"]:
        S["models_tried"] = True
        ids, _ = gc.list_models(key)
        S["models"] = ids


def model_candidates() -> list[str]:
    ensure_models()
    return gc.candidates(S["models"], S.get("model_override", ""))


def persist():
    ok = core.save_records(S["profile"], S["records"])
    S["save_failed"] = not ok


def on_profile_change():
    S["profile"] = core.safe_profile(S.get("profile_input", "saya"))
    S["sess"] = None
    S["analysis"] = None


def fmt_date(d) -> str:
    return f"{HARI[d.weekday()]}, {d.day} {BULAN[d.month]} {d.year}"


def esc(t: str) -> str:
    return core.md_escape(t)


def md_table(t: dict) -> str:
    def cell(x):
        return esc(str(x)).replace("|", "\\|").replace("  \n", " ")
    head = "| " + " | ".join(cell(h) for h in t["headers"]) + " |"
    sep = "| " + " | ".join("---" for _ in t["headers"]) + " |"
    rows = ["| " + " | ".join(cell(c) for c in r) + " |" for r in t["rows"]]
    return "\n".join([head, sep] + rows)


def explain_text(q: dict) -> str:
    parts = []
    if q.get("andalan"):
        parts.append(f"Andalan: {q['andalan']}")
    parts += q.get("steps", [])
    if q["cat"] == "TKP":
        parts += [f"Kata kunci: {q['kata_kunci']}", f"Coret dulu: {q['coret']}", f"Bandingkan: {q['bandingkan']}"]
    return "\n".join(parts)


# ============================================================ sesi
def build_session(mode, sid, qids, title, feedback, limit):
    t = time.time()
    return {"sid": sid, "mode": mode, "title": title, "qids": list(qids), "answers": {}, "done": set(), "times": {},
            "idx": 0, "start": t, "tick": t, "limit": int(limit), "finished": False, "feedback": feedback,
            "marks": set(), "confirm": False}


def commit_time(sess):
    n = time.time()
    if sess["idx"] < len(sess["qids"]):
        qid = sess["qids"][sess["idx"]]
        if qid not in sess["done"]:
            sess["times"][qid] = sess["times"].get(qid, 0.0) + max(0.0, n - sess["tick"])
    sess["tick"] = n


def add_record(sess, qid, chosen):
    S["records"].append(core.make_record(sess["sid"], sess["mode"], BIDX[qid], chosen, sess["times"].get(qid, 0.0)))


def finish_session(sess, record_blank=False):
    if sess["finished"]:
        return
    commit_time(sess)
    if sess["feedback"]:
        if record_blank:
            for qid in sess["qids"]:
                if qid not in sess["done"]:
                    sess["answers"][qid] = ""
                    sess["done"].add(qid)
                    add_record(sess, qid, "")
    else:
        for qid in sess["qids"]:
            add_record(sess, qid, sess["answers"].get(qid) or "")
    sess["finished"] = True
    sess["confirm"] = False
    persist()


def start_daily():
    n = int(S.get("daily_n", 10))
    day = core.today()
    qids = core.daily_ids(day, n, BANK)
    sid = f"daily-{day.isoformat()}-{n}"
    sess = build_session("daily", sid, qids, f"Soal Harian · {fmt_date(day)}", True, 0)
    for r in S["records"]:
        if r["sid"] == sid and r["qid"] in qids and r["qid"] not in sess["done"]:
            sess["answers"][r["qid"]] = r["ch"]
            sess["done"].add(r["qid"])
            sess["times"][r["qid"]] = r["t"]
    remaining = [q for q in qids if q not in sess["done"]]
    if remaining:
        sess["idx"] = qids.index(remaining[0])
        sess["limit"] = core.session_limit(remaining, BIDX)
    else:
        sess["finished"] = True
    S["sess"] = sess


def start_custom(qids, title, mode="focus"):
    sid = f"{mode}-{int(time.time())}"
    S["sess"] = build_session(mode, sid, qids, title, True, core.session_limit(qids, BIDX))


def start_exam():
    qids = core.exam_ids(BANK)
    S["sess"] = build_session("exam", f"exam-{int(time.time())}", qids, "Simulasi Penuh SKD (110 soal)", False, core.EXAM_SECONDS)


def go_next(sess):
    sess["idx"] += 1
    sess["tick"] = time.time()
    if sess["idx"] >= len(sess["qids"]):
        sess["idx"] = len(sess["qids"]) - 1
        finish_session(sess)


def goto(sess, i):
    if 0 <= i < len(sess["qids"]):
        commit_time(sess)
        sess["idx"] = i
        sess["confirm"] = False


def ask_finish(sess):
    sess["confirm"] = True


def cancel_finish(sess):
    sess["confirm"] = False


def exit_to_home():
    S["sess"] = None


# ============================================================ tampilan soal
def render_question(q, pos, total):
    st.markdown(f"**{q['cat']} · {q['sub']}**  —  soal {pos} dari {total}")
    st.markdown(esc(q["stem"]))
    if q.get("image"):
        try:
            st.image(str(core.find_file(q["image"])), width=640)
        except FileNotFoundError:
            st.warning("Gambar soal tidak ditemukan. Pastikan q56.png–q65.png ikut di-upload ke GitHub.")


def option_fmt(q):
    def f(k):
        t = q["options"].get(k, "")
        return f"{k}. {esc(t)}" if t else k
    return f


def render_feedback(q, chosen, secs, ctx):
    pts = core.points_for(q, chosen)
    if not chosen:
        st.error("Tidak dijawab (nilai 0). Ingat: jangan dikosongkan, tebak dengan trik coret.")
    elif pts == 5:
        st.success("✅ Tepat! +5 poin")
    elif q["cat"] == "TKP":
        st.warning(f"Skor {pts} dari 5. Jawaban terkuat: {q['answer']} (skor 5).")
    else:
        st.error(f"❌ Kurang tepat. Jawabanmu {chosen}, yang benar {q['answer']}. +0 poin")
    over = secs > q["budget"]
    st.caption(f"⏱️ Waktu {secs:.0f} dtk · saran {q['budget']} dtk" + (" · ⚠️ melewati saran" if over else " · ✅ sesuai"))

    lines = []
    for k in LET:
        txt = esc(q["options"].get(k, "")) or "(lihat gambar)"
        sc = f" _(skor {q['scores'][k]})_" if q["cat"] == "TKP" else ""
        if k == q["answer"]:
            lines.append(f"✅ **{k}. {txt}**{sc}  ← jawaban terbaik")
        elif k == chosen:
            lines.append(f"❌ {k}. {txt}{sc}  ← jawabanmu")
        else:
            lines.append(f"▫️ {k}. {txt}{sc}")
    st.markdown("  \n".join(lines))

    with st.container(border=True):
        st.markdown("**💡 Pembahasan & trik**")
        if q.get("andalan"):
            st.markdown(f"Andalan soal ini: `{q['andalan']}`")
        for s in q.get("steps", []):
            st.markdown(f"- {esc(s)}")
        if q["cat"] == "TKP":
            st.markdown(f"- **Kata kunci:** {esc(q['kata_kunci'])}")
            st.markdown(f"- **Coret dulu:** {esc(q['coret'])}")
            st.markdown(f"- **Bandingkan:** {esc(q['bandingkan'])}")
        rel = [TIDX[t] for t in q["tricks"] if t in TIDX]
        if rel:
            st.markdown("**🧰 Trik terkait (lihat tab Trik Saya):**")
            for t in rel:
                st.markdown(f"- **{esc(t['title'])}** — {esc(t['rule'])}")

    cache_key = f"{q['id']}|{chosen or ''}"
    if cache_key in S["ai_cache"]:
        st.info(S["ai_cache"][cache_key])
    if st.button("🤖 Jelaskan lebih dalam (AI)", key=f"ai_{ctx}_{q['id']}", disabled=not api_key()):
        with st.spinner("Meminta penjelasan dari Groq..."):
            txt, err, _m = gc.chat(api_key(), gc.SYSTEM_COACH, gc.explain_prompt(q, chosen, explain_text(q)), model_candidates(), max_tokens=1500)
        S["ai_cache"][cache_key] = txt if txt else f"⚠️ {err}"
        st.rerun()
    if not api_key():
        st.caption("Isi kunci Groq di sidebar untuk penjelasan AI.")


# ============================================================ timer
def _timer_body():
    sess = S.get("sess")
    if not sess or sess["finished"] or sess["limit"] <= 0:
        return
    remaining = sess["limit"] - (time.time() - sess["start"])
    if remaining <= 0:
        finish_session(sess, record_blank=True)
        st.rerun()
        return
    frac = min(1.0, max(0.0, remaining / sess["limit"]))
    extra = ""
    if sess["idx"] < len(sess["qids"]):
        qid = sess["qids"][sess["idx"]]
        if qid not in sess["done"]:
            el = sess["times"].get(qid, 0.0) + (time.time() - sess["tick"])
            extra = f"  ·  soal ini {core.fmt_time(el)} / saran {core.fmt_time(BIDX[qid]['budget'])}"
    icon = "🔴" if frac < 0.15 else ("🟠" if frac < 0.35 else "🟢")
    st.markdown(f"{icon} **Sisa waktu {core.fmt_time(remaining)}**{extra}")
    st.progress(frac)


_frag = getattr(st, "fragment", None)
timer = _frag(run_every=1)(_timer_body) if _frag else _timer_body


# ============================================================ tampilan sesi
def view_feedback_session(sess):
    qid = sess["qids"][sess["idx"]]
    q = BIDX[qid]
    n = len(sess["qids"])
    st.progress(len(sess["done"]) / n, text=f"{len(sess['done'])} dari {n} soal dijawab")
    timer()
    render_question(q, sess["idx"] + 1, n)
    if qid in sess["done"]:
        render_feedback(q, sess["answers"].get(qid, ""), sess["times"].get(qid, 0.0), sess["sid"])
        last = len([x for x in sess["qids"] if x not in sess["done"]]) == 0
        if st.button("Lihat hasil 🏁" if last else "Lanjut ➡️", type="primary", key=f"next_{sess['sid']}_{qid}"):
            if last:
                finish_session(sess)
            else:
                go_next(sess)
            st.rerun()
    else:
        choice = st.radio("Pilih jawaban", list(LET), format_func=option_fmt(q), index=None, key=f"pick_{sess['sid']}_{qid}",
                          horizontal=bool(q.get("image")), label_visibility="collapsed")
        if st.button("Jawab", type="primary", key=f"ans_{sess['sid']}_{qid}"):
            if choice is None:
                st.warning("Pilih salah satu jawaban dulu. Ingat: jangan dikosongkan!")
            else:
                commit_time(sess)
                sess["answers"][qid] = choice
                sess["done"].add(qid)
                add_record(sess, qid, choice)
                persist()
                sess["tick"] = time.time()
                st.rerun()
    st.divider()
    if st.button("⏹ Akhiri sesi sekarang", key=f"end_{sess['sid']}"):
        finish_session(sess)
        st.rerun()


def view_exam_session(sess):
    qid = sess["qids"][sess["idx"]]
    q = BIDX[qid]
    n = len(sess["qids"])
    ans = sum(1 for x in sess["qids"] if sess["answers"].get(x))
    st.progress(ans / n, text=f"{ans} dari {n} soal terjawab · {len(sess['marks'])} ditandai")
    timer()
    render_question(q, sess["idx"] + 1, n)
    cur = sess["answers"].get(qid)
    choice = st.radio("Pilih jawaban", list(LET), format_func=option_fmt(q), index=LET.index(cur) if (cur and cur in LET) else None,
                      key=f"ex_{sess['sid']}_{qid}", horizontal=bool(q.get("image")), label_visibility="collapsed")
    if choice is not None:
        sess["answers"][qid] = choice
    flag = st.checkbox("🚩 Tandai ragu (kembali lagi nanti)", value=qid in sess["marks"], key=f"mk_{sess['sid']}_{qid}")
    if flag:
        sess["marks"].add(qid)
    else:
        sess["marks"].discard(qid)

    c1, c2 = st.columns(2)
    c1.button("⬅️ Sebelumnya", on_click=goto, args=(sess, sess["idx"] - 1), disabled=sess["idx"] == 0, key=f"prev_{sess['sid']}")
    c2.button("Berikutnya ➡️", on_click=goto, args=(sess, sess["idx"] + 1), disabled=sess["idx"] >= n - 1, key=f"nxt_{sess['sid']}")

    with st.expander("🧭 Navigasi soal (✔ terjawab · 🚩 ditandai)"):
        per_row = 8
        for start in range(0, n, per_row):
            cols = st.columns(per_row)
            for j, col in enumerate(cols):
                i = start + j
                if i >= n:
                    break
                x = sess["qids"][i]
                mark = ("✔" if sess["answers"].get(x) else "") + ("🚩" if x in sess["marks"] else "")
                col.button(f"{i + 1}{mark}", key=f"nav_{sess['sid']}_{i}", on_click=goto, args=(sess, i),
                           type="primary" if i == sess["idx"] else "secondary")

    st.divider()
    if sess["confirm"]:
        blank = sum(1 for x in sess["qids"] if not sess["answers"].get(x))
        st.warning(f"Masih ada {blank} soal kosong. Jawaban kosong bernilai 0. Yakin selesai?" if blank else "Selesaikan ujian dan lihat hasil?")
        d1, d2 = st.columns(2)
        if d1.button("Ya, selesai", type="primary", key=f"yes_{sess['sid']}"):
            finish_session(sess)
            st.rerun()
        d2.button("Batal", on_click=cancel_finish, args=(sess,), key=f"no_{sess['sid']}")
    else:
        st.button("🏁 Selesai & lihat hasil", on_click=ask_finish, args=(sess,), key=f"fin_{sess['sid']}")


def view_results(sess):
    st.subheader(f"🏁 Hasil · {sess['title']}")
    rows, tot, mx, tt = [], 0, 0, 0.0
    per = {}
    for qid in sess["qids"]:
        q = BIDX[qid]
        ch = sess["answers"].get(qid, "")
        p = core.points_for(q, ch)
        d = per.setdefault(q["cat"], {"pts": 0, "max": 0, "ok": 0, "n": 0, "t": 0.0})
        d["pts"] += p
        d["max"] += 5
        d["n"] += 1
        d["ok"] += 1 if p == 5 else 0
        d["t"] += sess["times"].get(qid, 0.0)
        tot, mx, tt = tot + p, mx + 5, tt + sess["times"].get(qid, 0.0)
    c1, c2, c3 = st.columns(3)
    c1.metric("Skor", f"{tot} / {mx}")
    c2.metric("Persentase", f"{100 * tot / mx:.0f}%" if mx else "-")
    c3.metric("Waktu terpakai", core.fmt_time(tt))
    exam = sess["mode"] == "exam"
    for c in core.CATS:
        if c not in per:
            continue
        d = per[c]
        row = {"Tes": c, "Soal": d["n"], "Skor": d["pts"], "Maks": d["max"], "Persen": f"{100 * d['pts'] / d['max']:.0f}%",
               "Waktu": core.fmt_time(d["t"])}
        if exam:
            row["Ambang"] = core.PASSING[c]
            row["Status"] = "✅ lewat" if d["pts"] >= core.PASSING[c] else "❌ belum"
        rows.append(row)
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    if exam:
        okall = all(per[c]["pts"] >= core.PASSING[c] for c in core.CATS if c in per)
        st.success("Semua tes di atas ambang batas (2023–2024). Cek ambang terbaru di pengumuman resmi.") if okall else \
            st.warning("Ada tes yang masih di bawah ambang (2023–2024). Lihat tab Progres untuk saran perbaikan.")
    st.caption("Hasil sudah tersimpan ke tab Progres & Statistik.")

    if st.checkbox("📋 Tinjau semua soal & pembahasan", key=f"review_{sess['sid']}"):
        for i, qid in enumerate(sess["qids"], 1):
            q = BIDX[qid]
            ch = sess["answers"].get(qid, "")
            p = core.points_for(q, ch)
            icon = "✅" if p == 5 else ("🟡" if (q["cat"] == "TKP" and ch) else "❌")
            with st.expander(f"{icon} {i}. {q['cat']} · {q['sub']} (no. {q['id']})"):
                render_question(q, i, len(sess["qids"]))
                render_feedback(q, ch, sess["times"].get(qid, 0.0), f"rev_{sess['sid']}")
    st.button("⬅️ Kembali ke menu latihan", type="primary", on_click=exit_to_home, key=f"home_{sess['sid']}")


# ============================================================ tab latihan
def tab_practice(stats):
    sess = S["sess"]
    if sess:
        st.markdown(f"##### {sess['title']}")
        if sess["finished"]:
            view_results(sess)
        elif sess["feedback"]:
            view_feedback_session(sess)
        else:
            view_exam_session(sess)
        return

    day = core.today()
    n = int(S.get("daily_n", 10))
    qids = core.daily_ids(day, n, BANK)
    sid = f"daily-{day.isoformat()}-{n}"
    done = len({r["qid"] for r in S["records"] if r["sid"] == sid and r["qid"] in qids})
    quota = {c: sum(1 for x in qids if BIDX[x]["cat"] == c) for c in core.CATS}
    st.markdown(f"### 📅 {fmt_date(day)}")
    if stats["streak"]:
        st.caption(f"🔥 Beruntun {stats['streak']} hari latihan")
    with st.container(border=True):
        st.markdown(f"**Soal hari ini: {n} soal** (TWK {quota['TWK']} · TIU {quota['TIU']} · TKP {quota['TKP']})")
        st.markdown(f"Waktu: **{core.fmt_time(core.session_limit(qids, BIDX))}** · Skor: TWK/TIU benar **5**, salah **0**; TKP **1–5**")
        st.progress(done / n, text=f"{done} dari {n} sudah dikerjakan")
        label = "🔁 Lihat hasil hari ini" if done >= n else ("▶️ Lanjutkan soal hari ini" if done else "▶️ Mulai soal hari ini")
        if st.button(label, type="primary", key="start_daily"):
            start_daily()
            st.rerun()
    with st.expander("🎯 Latihan fokus (pilih tes / bagian)"):
        cat = st.selectbox("Tes", core.CATS, format_func=lambda c: f"{c} · {core.CAT_NAMES[c]}", key="f_cat")
        subs_all = sorted({q["sub"] for q in BANK if q["cat"] == cat})
        subs = st.multiselect("Bagian (kosong = semua)", subs_all, key=f"f_subs_{cat}")
        pool = sum(1 for q in BANK if q["cat"] == cat and (not subs or q["sub"] in subs))
        num = st.number_input("Jumlah soal", min_value=1, max_value=max(1, pool), value=min(10, max(1, pool)), step=1, key=f"f_n_{cat}_{pool}")
        weak = st.checkbox("Utamakan soal yang pernah salah", value=True, key="f_weak")
        if st.button("Mulai latihan fokus", key="start_focus"):
            ids = core.focus_ids(BANK, S["records"], cat, subs, int(num), weak, seed=time.time())
            start_custom(ids, f"Latihan Fokus · {cat}")
            st.rerun()
    with st.expander("🧪 Simulasi penuh (110 soal · 100 menit)"):
        st.markdown("Seperti ujian asli: tanpa pembahasan sampai selesai, bisa lompat dan menandai soal. "
                    "Jawaban salah tidak mengurangi nilai TWK/TIU, jadi **jangan kosongkan**.")
        if st.button("Mulai simulasi", key="start_exam"):
            start_exam()
            st.rerun()
    with st.expander("ℹ️ Aturan nilai & ambang batas"):
        st.markdown("""
| Tes | Soal | Nilai | Ambang 2023–2024 | Saran waktu |
|---|---|---|---|---|
| TWK | 30 | benar 5, salah/kosong 0 | 65 | 20 menit |
| TIU | 35 | benar 5, salah/kosong 0 | 80 | 45 menit |
| TKP | 45 | 1–5 per soal | 166 | 35 menit |

Ambang bisa berubah; cek pengumuman terbaru. Skor TKP di sini adalah penilaian latihan, bukan kunci resmi.""")


# ============================================================ tab trik
def tab_tricks(stats):
    r = TRICKS["ringkas"]
    with st.container(border=True):
        st.markdown(f"### 🔑 Rumus utama\n**{r['rumus']}**")
        for i, s in enumerate(r["empat_langkah"], 1):
            st.markdown(f"{i}. {esc(s)}")
        st.caption(r["label_twk"])
    q = st.text_input("🔎 Cari trik", key="trick_search", placeholder="mis. silogisme, KECUALI, sila, rumus").strip().lower()
    titles = [s["title"] for s in TRICKS["sections"]]
    sel = st.radio("Bagian", titles, horizontal=True, key="trick_sec")
    secs = TRICKS["sections"] if q else [s for s in TRICKS["sections"] if s["title"] == sel]
    shown = 0
    for sec in secs:
        for it in sec["items"]:
            blob = " ".join([it["title"], it["rule"], it["tip"], " ".join(it["points"]), it.get("example") or "",
                             " ".join(" ".join(map(str, row)) for row in (it["table"] or {"rows": []})["rows"])]).lower()
            if q and q not in blob:
                continue
            shown += 1
            with st.expander(f"{sec['emoji']} {it['title']}"):
                st.markdown(f"**Aturan singkat:** {esc(it['rule'])}")
                for p in it["points"]:
                    st.markdown(f"- {esc(p)}")
                if it["table"]:
                    st.markdown(md_table(it["table"]))
                if it.get("example"):
                    st.markdown(f"**Contoh:** {esc(it['example'])}")
                st.markdown(f"**Terapkan:** {esc(it['tip'])}")
                s = stats["trick"].get(it["id"])
                if s:
                    st.caption(f"Latihanmu dengan trik ini: {s['pct']:.0f}% dari {s['n']} soal")
    if shown == 0:
        st.info("Tidak ada trik yang cocok dengan pencarian.")


# ============================================================ tab statistik
def tab_stats(stats):
    recs = S["records"]
    if not recs:
        st.info("Belum ada data. Kerjakan beberapa soal dulu, nanti progres dan saran muncul di sini.")
        return
    t = stats["total"]
    a, b, c, d = st.columns(4)
    a.metric("Soal dijawab", t["n"])
    b.metric("Skor rata-rata", f"{t['pct']:.0f}%")
    c.metric("Waktu/soal", f"{t['avg_t']:.0f} dtk")
    d.metric("Hari beruntun", stats["streak"])

    st.markdown("#### 🎯 Proyeksi nilai SKD (kasar)")
    pr = stats["projection"]
    if pr:
        cols = st.columns(len(pr))
        for col, (cat, v) in zip(cols, pr.items()):
            col.metric(f"{cat} (ambang {v['pass']})", v["proj"], delta=v["proj"] - v["pass"])
        st.caption("Dihitung dari persentase skor latihanmu dikali nilai maksimum tes. Makin banyak soal, makin akurat.")
    else:
        st.caption("Butuh minimal 3 soal per tes untuk proyeksi.")

    st.markdown("#### 📊 Skor per bagian")
    sub_rows = []
    total_time = max(t["time"], 1)
    for (cat, sub), v in sorted(stats["sub"].items(), key=lambda kv: (core.CATS.index(kv[0][0]), kv[1]["pct"])):
        sub_rows.append({"Tes": cat, "Bagian": sub, "Soal": v["n"], "Skor %": v["pct"], "Rata-rata dtk": v["avg_t"], "Saran dtk": v["avg_b"],
                         "Lewat waktu %": v["over_pct"], "Porsi waktu %": round(100 * v["time"] / total_time, 1),
                         "Catatan": "data sedikit" if v["n"] < core.MIN_N else ("⚠️ lemah" if v["pct"] < 70 else "")})
    if not sub_rows:
        st.info("Data belum bisa dianalisis. Kerjakan beberapa soal dulu.")
        return
    df = pd.DataFrame(sub_rows)
    chart = pd.DataFrame({"Skor %": df["Skor %"].values}, index=[f"{r.Tes}·{r.Bagian}" for r in df.itertuples()])
    st.bar_chart(chart)
    st.dataframe(df, hide_index=True)

    st.markdown("#### ⏱️ Waktu per tes (rata-rata vs saran)")
    cat_rows = [{"Tes": c, "Rata-rata (dtk)": v["avg_t"], "Saran (dtk)": v["avg_b"]} for c, v in stats["cat"].items()]
    st.bar_chart(pd.DataFrame(cat_rows).set_index("Tes"))
    if sub_rows:
        top = max(sub_rows, key=lambda r: r["Porsi waktu %"])
        st.caption(f"Waktu paling banyak terpakai di **{top['Tes']} · {top['Bagian']}** ({top['Porsi waktu %']:.0f}% dari seluruh waktu latihan).")

    if len(stats["day"]) >= 2:
        st.markdown("#### 📈 Progres harian")
        st.line_chart(pd.DataFrame({"Skor %": [v["pct"] for v in stats["day"].values()]}, index=list(stats["day"].keys())))

    if stats["andalan"]:
        st.markdown("#### 🧩 TWK: trik vs hafalan")
        st.dataframe(pd.DataFrame([{"Jenis soal": k, "Soal": v["n"], "Skor %": v["pct"]} for k, v in stats["andalan"].items()]), hide_index=True)

    tr = [{"Trik": TIDX[k]["title"], "Soal": v["n"], "Skor %": v["pct"]} for k, v in stats["trick"].items() if k in TIDX and v["n"] >= 2]
    if tr:
        st.markdown("#### 🧰 Trik yang perlu dilatih (skor terendah)")
        st.dataframe(pd.DataFrame(sorted(tr, key=lambda r: r["Skor %"])[:8]), hide_index=True)

    wq = core.weak_questions(stats, BANK)
    if wq:
        st.markdown("#### ❗ Soal yang paling sering salah")
        st.dataframe(pd.DataFrame(wq), hide_index=True)
        if st.button("🎯 Latihkan soal-soal lemah ini", key="train_weak"):
            start_custom([int(r["No"]) for r in wq], "Latihan Soal Lemah")
            st.rerun()

    st.markdown("#### 🛠️ Saran perbaikan & implementasi trik")
    adv = core.advice(stats, BANK, TIDX, recs)
    if adv:
        icons = {"lemah": "📌", "waktu": "⏱️", "trik": "🧰"}
        for x in adv:
            st.markdown(f"{icons.get(x['kind'], '•')} **{esc(x['title'])}**\n\n{x['text']}")
    else:
        st.success("Belum ada kelemahan menonjol. Pertahankan, dan tambah variasi soal.")

    st.markdown("#### 🤖 Analisis AI (Groq)")
    if st.button("Buat analisis & saran dengan AI", key="ai_analysis_btn", disabled=not api_key()):
        brief = "\n".join(f"- {v['title']}: {v['tip']}" for k, v in TIDX.items() if not k.endswith("_KISI"))
        with st.spinner("Menganalisis statistikmu..."):
            txt, err, model = gc.chat(api_key(), gc.SYSTEM_COACH,
                                      gc.analysis_prompt(json.dumps(core.ai_payload(stats, TIDX), ensure_ascii=False), brief),
                                      model_candidates(), max_tokens=3000)
        S["analysis"] = {"text": txt, "err": err, "model": model, "at": core.now().strftime("%d/%m %H:%M"), "n": t["n"]}
    if not api_key():
        st.caption("Isi kunci Groq di sidebar (atau Secrets) untuk mengaktifkan analisis AI.")
    an = S["analysis"]
    if an:
        if an["text"]:
            st.markdown(an["text"])
            st.caption(f"Dibuat {an['at']} dari {an['n']} soal · model {an['model']}")
        else:
            st.error(an["err"])


# ============================================================ sidebar
def sidebar():
    with st.sidebar:
        st.markdown("## ⚙️ Pengaturan")
        st.button("🔓 Keluar", key="logout_btn", on_click=logout)
        st.text_input("Nama profil", value=S["profile"], key="profile_input", on_change=on_profile_change,
                      help="Progres disimpan per profil.")
        st.selectbox("Jumlah soal harian", [5, 10, 15, 20], index=1, key="daily_n")
        st.markdown("### 🤖 Groq API")
        if secret_key():
            st.caption("✅ Kunci terbaca dari Secrets/environment. Isi kolom di bawah hanya untuk menimpa.")
        st.text_input("Kunci API Groq", type="password", key="key_input", placeholder="gsk_...")
        st.text_input("Model (opsional)", key="model_override", placeholder="kosong = otomatis (openai/gpt-oss-120b)")
        if st.button("Tes koneksi", key="test_conn"):
            if not api_key():
                S["conn_msg"] = ("err", "Kunci belum diisi.")
            else:
                ids, err = gc.list_models(api_key())
                S["models"], S["models_tried"] = ids, True
                S["conn_msg"] = ("err", err) if err else ("ok", f"Terhubung. Model yang akan dipakai: {gc.candidates(ids, S.get('model_override', ''))[0]}")
        if S["conn_msg"]:
            (st.success if S["conn_msg"][0] == "ok" else st.error)(S["conn_msg"][1])
        st.markdown("### 💾 Cadangan data")
        if S["save_failed"]:
            st.warning("Gagal menyimpan ke disk server. Unduh cadangan secara berkala.")
        st.download_button("⬇️ Unduh progres (JSON)", data=core.export_json(S["records"]),
                           file_name=f"progres_cpns_{S['profile']}.json", mime="application/json", key="dl_backup")
        up = st.file_uploader("Pulihkan dari cadangan", type=["json"], key="up_backup")
        if up is not None and st.button("Gabungkan data cadangan", key="merge_backup"):
            try:
                inc = core.parse_import(up.getvalue())
                S["records"], added = core.merge_records(S["records"], inc)
                persist()
                st.success(f"{added} catatan baru digabungkan.")
            except Exception:
                st.error("File cadangan tidak valid.")
        st.caption("Di Streamlit Community Cloud, penyimpanan lokal bisa terhapus saat aplikasi di-restart atau di-deploy ulang. Unduh cadangan secara rutin.")



# ============================================================ sandi akses
def app_password() -> str:
    try:
        v = st.secrets.get("APP_PASSWORD", "")
    except Exception:
        v = ""
    return str(v or os.environ.get("APP_PASSWORD", "") or "")


def logout():
    S["authed"] = False
    S["sess"] = None
    S["analysis"] = None
    S["ai_cache"] = {}


def require_login():
    """Gerbang akses. Gagal-tertutup: tanpa APP_PASSWORD terpasang, aplikasi tidak akan terbuka."""
    pw = app_password()
    if not pw:
        st.title("🔒 Aplikasi terkunci")
        st.error("Sandi aplikasi belum diatur. Tambahkan `APP_PASSWORD` di Settings → Secrets "
                 "(Streamlit Cloud), atau di `.streamlit/secrets.toml` / environment variable, lalu muat ulang.")
        st.stop()
    if S.get("authed"):
        return
    st.title("🔒 Latihan SKD CPNS 2026")
    wait = core.login_lock_remaining()
    if wait:
        st.error(f"Terlalu banyak percobaan salah. Coba lagi dalam {wait // 60 + 1} menit.")
        st.stop()
    with st.form("login_form"):
        entered = st.text_input("Sandi", type="password", key="login_pw")
        ok = st.form_submit_button("Masuk")
    if ok:
        if hmac.compare_digest(str(entered).encode("utf-8"), pw.encode("utf-8")):
            core.login_clear()
            S["authed"] = True
            st.rerun()
        core.login_register_fail()
        time.sleep(1.5)
        st.error("Sandi salah.")
    st.stop()


# ============================================================ main
def main():
    require_login()
    init_state()
    st.markdown("<style>div[data-testid='stButton']>button{width:100%}</style>", unsafe_allow_html=True)
    sidebar()
    st.title("📝 Latihan SKD CPNS 2026")
    stats = core.compute_stats(S["records"], BANK)
    t1, t2, t3 = st.tabs(["📝 Latihan", "📚 Trik Saya", "📊 Progres & Statistik"])
    with t1:
        tab_practice(stats)
    with t2:
        tab_tricks(stats)
    with t3:
        tab_stats(stats)


main()
