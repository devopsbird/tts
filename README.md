# PDF / TXT → Google Cloud Text-to-Speech

A small Streamlit app that accepts only **PDF** and **TXT** uploads, extracts their text, converts it with Google Cloud Text-to-Speech, and returns one MP3.

## Files

- `app.py` — Streamlit application
- `requirements.txt` — Python packages
- `packages.txt` — installs `ffmpeg` for MP3 merging
- `.streamlit/secrets.example.toml` — Google Cloud credentials template
- `.gitignore` — prevents a local real `secrets.toml` from being committed

## Google Cloud setup

1. Create/select a Google Cloud project.
2. Make sure billing is attached.
3. Enable **Cloud Text-to-Speech API**.
4. Create a service account with permission to use the Text-to-Speech API.
5. Create/download a JSON key for that service account.

Keep the JSON private.

## Deploy to Streamlit Community Cloud

1. Create a GitHub repository.
2. Upload these project files to the repository.
3. In Streamlit Community Cloud, create an app from the repository and choose `app.py`.
4. Open the app's **Secrets** settings.
5. Copy the values from your service-account JSON into the TOML format shown in `.streamlit/secrets.example.toml`.
6. Deploy/reboot the app.

Do **not** upload a real `secrets.toml` or your Google service-account JSON to GitHub.

## Supported input

- `.pdf` — text/selectable PDFs
- `.txt`

Scanned/image-only PDFs are not OCR'd by this version.

## Long documents

Google Cloud Text-to-Speech synchronous synthesis has a 5,000-byte content limit per request. The app automatically splits the document into smaller chunks and combines the resulting MP3 files.
