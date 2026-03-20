# Fast Email Sender with AI-Generated Content

Sends emails via **your own SMTP servers** (you can configure multiple SMTP credentials and the app will rotate them) with **unique AI-generated content** per email to reduce spam detection. Uses open-source AI.

## Features

- **Fast**: Async SMTP + parallel AI generation
- **Unique content**: Each email gets a different subject and body from AI
- **No external setup**: `local` provider runs in-process—deploy and run on AWS
- **No spam**: Natural, varied text per recipient

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

**Smaller deploy (CPU-only PyTorch, ~500MB less):**
```bash
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
```

### 2. Configure SMTP (in DB)

This project stores SMTP credentials in the database instead of `.env` and can use **multiple SMTP configs sequentially** to reduce spam flags.

- **Required (SMTP in DB)**:
  - Run the web app once (see **Usage** below) to create `email_sender.db`.
  - Open the SQLite DB (e.g. with `DB Browser for SQLite`) and insert one or more rows into the `smtp_configs` table with your SMTP host, port, username, password, sender email, and optional reply-to.
  - Set `is_active = 1` for each config you want to use. The app will automatically pick the latest active config, and the background sender will **rotate through active configs** over time.

### 3. Optional `.env` (non‑SMTP settings)

  Create a `.env` file in the project root for values that are **not** stored in the repo:
  - `EMAIL_SUBJECT` – default subject line for generated emails  
  - `LOCAL_MODEL` – Hugging Face model ID to use (default: `TinyLlama/TinyLlama-1.1B-Chat-v1.0`)  
  - `HF_TOKEN` – optional Hugging Face access token (only needed for private models)  
  - `GITHUB_TOKEN` – optional token to raise GitHub rate limits for the fetcher  
  - `APP_BASE_URL` – base URL used in unsubscribe links (default: `http://localhost:5000`)  
  - `FETCH_DELAY_SECONDS` – throttle between GitHub fetch requests (default: `3`)  

  **Note:** You can still set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, and `SENDER_EMAIL` in `.env` as a fallback for quick testing, but the recommended setup is to keep SMTP credentials only in the DB.

### 4. AI model (TinyLlama)

By default, the app uses the Hugging Face model `TinyLlama/TinyLlama-1.1B-Chat-v1.0`. On first run, `transformers` will **download the model to your local cache** (or to the `models/tinyllama` folder if you configure it that way). The model files are large (>2GB) and **must not be committed to git**.

- To use the default TinyLlama from Hugging Face, just ensure your machine has enough disk and run the app; the model will auto‑download.
- To point at a local copy or a different small chat model, set `LOCAL_MODEL` in `.env` to the local path or another model ID.
- If you use a private Hugging Face model, set `HF_TOKEN` in `.env` and keep that file out of version control.

## Usage

**Web UI (recommended):**
```bash
python app.py
```
Open http://localhost:5000 – enter topic and recipients, then click Send.

**CLI:**
Edit `main.py` (topic, recipients), then:
```bash
python main.py
```

## Example output

```
Generating unique content...
  -> alice@example.com: Quick Q1 update on progress...
  -> bob@example.com: Project status – March update...
Sending emails...
Done in 8.2s. Success: 3, Failed: 0
```
