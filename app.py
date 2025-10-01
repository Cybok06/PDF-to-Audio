import os
import re
import uuid
from pathlib import Path
from flask import Flask, render_template, request, jsonify, send_from_directory
from werkzeug.utils import secure_filename

# ---- PDF text extraction (pdfminer.six) ----
from pdfminer.high_level import extract_text

# ---- TTS (offline) ----
# pyttsx3 supports Windows (sapi5), macOS (nsss), Linux (espeak)
import pyttsx3


# -------------------- Config --------------------
BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
AUDIO_DIR = BASE_DIR / "static" / "tts"

ALLOWED_EXTENSIONS = {"pdf"}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024  # 20 MB
app.config["UPLOAD_FOLDER"] = str(UPLOAD_DIR)

UPLOAD_DIR.mkdir(exist_ok=True, parents=True)
AUDIO_DIR.mkdir(exist_ok=True, parents=True)


# -------------------- Helpers --------------------
def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def sanitize_text(txt: str) -> str:
    """
    Basic cleanup to make TTS smoother:
    - collapse repeated whitespace
    - remove excessive newlines
    - trim super long runs of punctuation
    """
    txt = re.sub(r"[ \t]+", " ", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    txt = re.sub(r"([.,;:!?()\-\u2013\u2014]){5,}", r"\1\1\1", txt)
    return txt.strip()


def extract_pdf_text(pdf_path: Path) -> str:
    # pdfminer.six handles most PDFs well; if your PDFs are scanned images,
    # you’ll need OCR (e.g., pytesseract) instead.
    text = extract_text(str(pdf_path)) or ""
    return sanitize_text(text)


def synthesize_wav(text: str, wav_path: Path, rate: int = 180, volume: float = 1.0):
    """
    Create a WAV file using pyttsx3. Rate ~ 150–200 is typical.
    Volume is 0.0–1.0.
    """
    engine = pyttsx3.init()  # auto-selects driver per OS
    try:
        # rate
        try:
            engine.setProperty("rate", int(rate))
        except Exception:
            pass

        # volume
        try:
            engine.setProperty("volume", float(volume))
        except Exception:
            pass

        # Optional: pick first available voice (leave default for simplicity)
        # voices = engine.getProperty("voices")
        # if voices:
        #     engine.setProperty("voice", voices[0].id)

        engine.save_to_file(text, str(wav_path))
        engine.runAndWait()
    finally:
        try:
            engine.stop()
        except Exception:
            pass


# -------------------- Routes --------------------
@app.route("/", methods=["GET"])
def index():
    return render_template("index.html")


@app.route("/upload", methods=["POST"])
def upload():
    if "pdf" not in request.files:
        return jsonify({"ok": False, "error": "No file part named 'pdf'."}), 400

    file = request.files["pdf"]
    if file.filename == "":
        return jsonify({"ok": False, "error": "No file selected."}), 400

    if not allowed_file(file.filename):
        return jsonify({"ok": False, "error": "Only PDF files are allowed."}), 400

    # read options
    try:
        voice_rate = int(request.form.get("rate", "180"))
        voice_rate = max(80, min(300, voice_rate))  # clamp
    except ValueError:
        voice_rate = 180

    try:
        volume = float(request.form.get("volume", "1.0"))
        volume = max(0.0, min(1.0, volume))
    except ValueError:
        volume = 1.0

    # save upload
    safe_name = secure_filename(file.filename)
    pdf_id = f"{uuid.uuid4().hex}_{safe_name}"
    pdf_path = UPLOAD_DIR / pdf_id
    file.save(str(pdf_path))

    # extract text
    try:
        text = extract_pdf_text(pdf_path)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Failed to read PDF: {e}"}), 500

    if not text:
        return jsonify({
            "ok": False,
            "error": "No extractable text found. If this is a scanned PDF, you’ll need OCR."
        }), 422

    # limit extreme lengths to avoid timeouts; you can remove/raise this if you want
    MAX_CHARS = 250_000
    truncated = False
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS]
        truncated = True

    # synthesize audio
    audio_name = f"{uuid.uuid4().hex}.wav"
    audio_path = AUDIO_DIR / audio_name
    try:
        synthesize_wav(text, audio_path, rate=voice_rate, volume=volume)
    except Exception as e:
        return jsonify({"ok": False, "error": f"TTS failed: {e}"}), 500

    audio_url = f"/static/tts/{audio_name}"
    preview = text[:2000]  # send a small preview to the UI

    return jsonify({
        "ok": True,
        "audio_url": audio_url,
        "preview": preview,
        "truncated": truncated,
        "rate_used": voice_rate,
        "volume_used": volume,
    })


# (Optional) direct download helper if you ever want a /download/<name> route
@app.route("/download/<path:filename>", methods=["GET"])
def download_file(filename):
    return send_from_directory(str(AUDIO_DIR), filename, as_attachment=True)


if __name__ == "__main__":
    # For local dev
    app.run(host="0.0.0.0", port=5000, debug=True)
