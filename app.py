import io
import re
import json
import tempfile
from pathlib import Path

import streamlit as st
from google.cloud import texttospeech
from google.oauth2 import service_account
from pypdf import PdfReader
from pydub import AudioSegment


st.set_page_config(
    page_title="Document to Speech",
    page_icon="🔊",
    layout="centered",
)

MAX_TTS_BYTES = 4500  # Google limit is 5,000 bytes; leave headroom.


def get_credentials():
    """Load Google service-account credentials from Streamlit secrets."""
    # Option A: nested TOML table [gcp_service_account]
    if "gcp_service_account" in st.secrets:
        info = dict(st.secrets["gcp_service_account"])
        return service_account.Credentials.from_service_account_info(info)

    # Option B: entire service-account JSON stored as one secret string.
    if "GCP_SERVICE_ACCOUNT_JSON" in st.secrets:
        info = json.loads(st.secrets["GCP_SERVICE_ACCOUNT_JSON"])
        return service_account.Credentials.from_service_account_info(info)

    raise RuntimeError(
        "Google Cloud credentials are missing. Add them in "
        "Streamlit Community Cloud → App settings → Secrets."
    )


@st.cache_resource(show_spinner=False)
def get_tts_client():
    return texttospeech.TextToSpeechClient(credentials=get_credentials())


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Join hyphenated words broken across PDF lines.
    text = re.sub(r"(?<=\w)-\n(?=\w)", "", text)
    # Preserve paragraph breaks but turn single line breaks into spaces.
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def extract_pdf(file_bytes: bytes) -> str:
    reader = PdfReader(io.BytesIO(file_bytes))
    pages = []
    for page in reader.pages:
        page_text = page.extract_text() or ""
        if page_text.strip():
            pages.append(page_text)
    return clean_text("\n\n".join(pages))


def extract_txt(file_bytes: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return clean_text(file_bytes.decode(encoding))
        except UnicodeDecodeError:
            pass
    raise ValueError("Could not decode this text file.")


def byte_len(text: str) -> int:
    return len(text.encode("utf-8"))


def split_oversized_piece(piece: str, max_bytes: int) -> list[str]:
    words = piece.split()
    parts = []
    current = []

    for word in words:
        candidate = " ".join(current + [word])
        if byte_len(candidate) <= max_bytes:
            current.append(word)
            continue

        if current:
            parts.append(" ".join(current))
            current = []

        if byte_len(word) <= max_bytes:
            current = [word]
        else:
            # Very unusual fallback for a single enormous token.
            token = ""
            for ch in word:
                if byte_len(token + ch) > max_bytes:
                    if token:
                        parts.append(token)
                    token = ch
                else:
                    token += ch
            if token:
                current = [token]

    if current:
        parts.append(" ".join(current))

    return parts


def chunk_text(text: str, max_bytes: int = MAX_TTS_BYTES) -> list[str]:
    # Sentence-ish splitting, with paragraph boundaries also preferred.
    pieces = re.split(r"(?<=[.!?])\s+|\n{2,}", text.strip())
    chunks = []
    current = ""

    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue

        safe_pieces = (
            split_oversized_piece(piece, max_bytes)
            if byte_len(piece) > max_bytes
            else [piece]
        )

        for safe_piece in safe_pieces:
            candidate = safe_piece if not current else f"{current} {safe_piece}"
            if byte_len(candidate) <= max_bytes:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = safe_piece

    if current:
        chunks.append(current)

    return chunks


@st.cache_data(show_spinner=False, ttl=3600)
def get_voice_records(language_code: str):
    client = get_tts_client()
    response = client.list_voices(language_code=language_code.strip())
    records = []
    for voice in response.voices:
        records.append(
            {
                "name": voice.name,
                "languages": list(voice.language_codes),
                "gender": texttospeech.SsmlVoiceGender(voice.ssml_gender).name.title(),
                "sample_rate": voice.natural_sample_rate_hertz,
            }
        )
    return sorted(records, key=lambda v: v["name"])


def synthesize_document(
    chunks: list[str],
    language_code: str,
    voice_name: str,
    progress_callback=None,
) -> bytes:
    client = get_tts_client()
    voice = texttospeech.VoiceSelectionParams(
        language_code=language_code,
        name=voice_name,
    )
    audio_config = texttospeech.AudioConfig(
        audio_encoding=texttospeech.AudioEncoding.MP3,
    )

    audio_parts = []
    total = len(chunks)

    for index, chunk in enumerate(chunks, start=1):
        response = client.synthesize_speech(
            input=texttospeech.SynthesisInput(text=chunk),
            voice=voice,
            audio_config=audio_config,
        )
        audio_parts.append(response.audio_content)
        if progress_callback:
            progress_callback(index, total)

    combined = AudioSegment.empty()

    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir = Path(tmpdir)
        for idx, audio_bytes in enumerate(audio_parts):
            part_path = tmpdir / f"part_{idx:04d}.mp3"
            part_path.write_bytes(audio_bytes)
            combined += AudioSegment.from_mp3(part_path)

        out_path = tmpdir / "document_audio.mp3"
        combined.export(out_path, format="mp3")
        return out_path.read_bytes()


st.title("🔊 Document to Speech")
st.caption("Upload a PDF or TXT file and convert its text to speech with Google Cloud Text-to-Speech.")

uploaded = st.file_uploader(
    "Upload document",
    type=["pdf", "txt"],
    accept_multiple_files=False,
    help="Only PDF and TXT files are accepted.",
)

if uploaded is None:
    st.info("Choose a .pdf or .txt file to begin.")
    st.stop()

suffix = Path(uploaded.name).suffix.lower()
file_bytes = uploaded.getvalue()

try:
    if suffix == ".pdf":
        with st.spinner("Extracting text from PDF..."):
            document_text = extract_pdf(file_bytes)
    elif suffix == ".txt":
        document_text = extract_txt(file_bytes)
    else:
        st.error("Only PDF and TXT files are supported.")
        st.stop()
except Exception as exc:
    st.error(f"Could not read this file: {exc}")
    st.stop()

if not document_text:
    st.error(
        "No readable text was found. If this is a scanned/image-only PDF, "
        "this version does not perform OCR."
    )
    st.stop()

if suffix == ".pdf" and len(document_text) < 50:
    st.warning(
        "Very little selectable text was found. This may be a scanned PDF, "
        "which requires OCR."
    )

chunks = chunk_text(document_text)

col1, col2, col3 = st.columns(3)
col1.metric("Characters", f"{len(document_text):,}")
col2.metric("TTS chunks", f"{len(chunks):,}")
col3.metric("File type", suffix[1:].upper())

with st.expander("Text preview"):
    st.text_area(
        "Extracted text",
        value=document_text[:12000],
        height=260,
        disabled=True,
        label_visibility="collapsed",
    )
    if len(document_text) > 12000:
        st.caption("Preview is limited to the first 12,000 characters.")

st.subheader("Voice")

language_code = st.text_input(
    "Language code",
    value="en-US",
    help="Examples: en-US, en-GB, fr-FR, ar-XA.",
).strip()

if not language_code:
    st.warning("Enter a language code.")
    st.stop()

try:
    with st.spinner("Loading available Google voices..."):
        voice_records = get_voice_records(language_code)
except Exception as exc:
    st.error(
        "Could not connect to Google Cloud Text-to-Speech. "
        "Check your Streamlit Secrets, billing, API status, and service-account permissions."
    )
    st.code(str(exc))
    st.stop()

if not voice_records:
    st.error(f"No voices were returned for language code: {language_code}")
    st.stop()

labels = [
    f'{v["name"]} · {v["gender"]}'
    for v in voice_records
]

default_index = 0
for i, record in enumerate(voice_records):
    if "Chirp3-HD" in record["name"]:
        default_index = i
        break

selected_label = st.selectbox(
    "Google voice",
    labels,
    index=default_index,
)
selected_voice = voice_records[labels.index(selected_label)]["name"]

st.caption(
    f"Selected: {selected_voice} • "
    f"{voice_records[labels.index(selected_label)]['sample_rate']:,} Hz"
)

base_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(uploaded.name).stem).strip("_")
output_name = f"{base_name or 'document'}_speech.mp3"

if st.button("Convert to speech", type="primary", use_container_width=True):
    progress = st.progress(0, text="Starting conversion...")

    def update_progress(done, total):
        percent = int(done / total * 100)
        progress.progress(
            percent,
            text=f"Generating audio {done}/{total}…",
        )

    try:
        with st.spinner("Google Cloud is generating the audio..."):
            mp3_bytes = synthesize_document(
                chunks=chunks,
                language_code=language_code,
                voice_name=selected_voice,
                progress_callback=update_progress,
            )

        progress.progress(100, text="Finished")
        st.success("Audio created.")

        st.audio(mp3_bytes, format="audio/mp3")
        st.download_button(
            "Download MP3",
            data=mp3_bytes,
            file_name=output_name,
            mime="audio/mpeg",
            use_container_width=True,
        )
    except Exception as exc:
        st.error("The conversion failed.")
        st.code(str(exc))

st.divider()
st.caption(
    "PDF support is for PDFs containing selectable text. "
    "Uploaded text is sent to Google Cloud Text-to-Speech for synthesis."
)
