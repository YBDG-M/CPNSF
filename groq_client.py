"""Klien Groq (API kompatibel OpenAI). Tidak pernah melempar error ke UI: selalu mengembalikan (teks, pesan_error)."""
from __future__ import annotations

import re

import requests

BASE_URL = "https://api.groq.com/openai/v1"
# Urutan preferensi. llama-3.3-70b-versatile & llama-3.1-8b-instant dihentikan Groq 16 Agu 2026,
# karena itu hanya dipakai bila ternyata masih terdaftar di akun Anda.
PREFERRED = ["openai/gpt-oss-120b", "qwen/qwen3.6-27b", "openai/gpt-oss-20b", "llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
SKIP_WORDS = ("whisper", "tts", "guard", "embed", "orpheus", "distil-whisper")


def _headers(key: str) -> dict:
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def _err_text(resp) -> str:
    try:
        j = resp.json()
        return str(j.get("error", {}).get("message") or j)[:300]
    except Exception:
        return (resp.text or "")[:300]


def list_models(key: str) -> tuple[list[str], str | None]:
    if not key:
        return [], "Kunci API Groq belum diisi."
    try:
        r = requests.get(f"{BASE_URL}/models", headers=_headers(key), timeout=15)
    except requests.RequestException as e:
        return [], f"Tidak bisa terhubung ke Groq ({type(e).__name__})."
    if r.status_code == 401:
        return [], "Kunci API tidak valid (401)."
    if r.status_code != 200:
        return [], f"Groq menjawab {r.status_code}: {_err_text(r)}"
    try:
        ids = [m["id"] for m in r.json().get("data", []) if not any(w in m["id"].lower() for w in SKIP_WORDS)]
    except Exception:
        return [], "Jawaban daftar model tidak dikenali."
    return sorted(ids), None


def candidates(available: list[str], override: str = "") -> list[str]:
    out = []
    if override.strip():
        out.append(override.strip())
    if available:
        out += [m for m in PREFERRED if m in available]
        out += [m for m in available if m not in out and m.startswith(("openai/gpt-oss", "qwen/", "llama"))]
    else:
        out += PREFERRED
    seen, res = set(), []
    for m in out:
        if m not in seen:
            seen.add(m)
            res.append(m)
    return res[:4]


def _clean(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    return text.strip()


def chat(key: str, system: str, user: str, models: list[str], max_tokens: int = 1800, temperature: float = 0.4) -> tuple[str | None, str | None, str | None]:
    """Mengembalikan (teks, error, model_terpakai)."""
    if not key:
        return None, "Kunci API Groq belum diisi (sidebar atau Secrets).", None
    last_err = "Tidak ada model yang bisa dipakai."
    for model in models:
        body = {"model": model, "temperature": temperature, "max_completion_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = "low"
        try:
            r = requests.post(f"{BASE_URL}/chat/completions", headers=_headers(key), json=body, timeout=60)
        except requests.Timeout:
            return None, "Permintaan ke Groq melewati batas waktu. Coba lagi.", None
        except requests.RequestException as e:
            return None, f"Tidak bisa terhubung ke Groq ({type(e).__name__}).", None
        if r.status_code == 200:
            try:
                txt = _clean(r.json()["choices"][0]["message"].get("content") or "")
            except Exception:
                txt = ""
            if txt:
                return txt, None, model
            last_err = f"Model {model} mengembalikan jawaban kosong."
            continue
        msg = _err_text(r)
        if r.status_code == 401:
            return None, "Kunci API tidak valid (401). Periksa kembali kunci Groq Anda.", None
        if r.status_code == 429:
            return None, "Batas pemakaian Groq tercapai (429). Tunggu sebentar lalu coba lagi.", None
        last_err = f"Groq {r.status_code} pada {model}: {msg}"
        if r.status_code in (400, 404):      # model tidak ada / sudah dihentikan -> coba model berikutnya
            continue
        return None, last_err, None
    return None, last_err, None


SYSTEM_COACH = (
    "Kamu pelatih belajar SKD CPNS yang ramah dan praktis. Jawab dalam bahasa Indonesia yang sederhana. "
    "Gunakan hanya data dan trik yang diberikan; jangan mengarang fakta, pasal, atau angka. Singkat dan konkret."
)


def explain_prompt(q: dict, chosen: str | None, steps_text: str) -> str:
    opts = "\n".join(f"{k}. {v}" for k, v in q["options"].items() if v) or "(pilihan ada pada gambar)"
    return (
        f"Soal ({q['cat']} - {q['sub']}):\n{q['stem']}\n{opts}\n\n"
        f"Jawaban benar: {q['answer']}. Jawaban peserta: {chosen or 'kosong'}.\n"
        f"Pembahasan dari catatan trik peserta:\n{steps_text}\n\n"
        "Jelaskan dengan bahasa mudah (maks 120 kata): mengapa jawaban benar itu tepat, mengapa jawaban peserta kurang tepat (jika berbeda), "
        "dan satu kebiasaan trik yang perlu dilatih. Jangan menambah fakta di luar yang diberikan."
    )


def analysis_prompt(payload_json: str, tricks_brief: str) -> str:
    return (
        "Berikut statistik latihan SKD CPNS seorang peserta (JSON):\n" + payload_json +
        "\n\nDaftar trik yang peserta miliki (gunakan nama trik ini saat memberi saran):\n" + tricks_brief +
        "\n\nBuat analisis dengan format Markdown, maksimal 350 kata, dengan bagian: "
        "**1. Kelemahan utama** (3 poin, sebut angka), "
        "**2. Saran perbaikan** (langkah belajar konkret), "
        "**3. Saran implementasi trik** (trik mana yang harus dipakai di bagian lemah dan bagaimana), "
        "**4. Manajemen waktu** (bagian mana yang terlalu lama atau terlalu cepat), "
        "**5. Target 7 hari ke depan**. Bila data masih sedikit (kurang dari 3 soal per bagian), katakan itu dengan jujur."
    )
