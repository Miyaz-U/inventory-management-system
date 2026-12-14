# Optional: local AI with Ollama on Windows (free)

The AI assistant works **without any AI model**: by default (`LLM_PROVIDER=none`) the three agents
answer with built-in analysis of your live store data, at zero cost. Ollama is an optional extra that
lets a model running **on your own computer** write the wording of the answers. Paid cloud AI services
are not supported by this project.

The figures in every answer always come from the store database (read-only), never from the model.

## 1. Install Ollama

Requirements: Windows 10/11 (64-bit), about 4 GB free disk space and 8 GB RAM for a 3B model.

Either:

* download **OllamaSetup.exe** from <https://ollama.com/download/windows> and run it, or
* in PowerShell: `winget install --id Ollama.Ollama -e`

Ollama starts in the background (tray icon) and listens only on `http://localhost:11434`.
Check it in a new PowerShell window:

```powershell
ollama --version
Invoke-RestMethod http://localhost:11434/api/tags
```

## 2. Download a model manually (one time)

The application **never downloads models**. Pull one yourself:

```powershell
ollama pull qwen2.5:3b
```

* `qwen2.5:3b` (about 1.9 GB) is recommended: small, fast on a CPU, good at the JSON replies the agents need.
* Alternatives: `llama3.2:3b` (about 2 GB); `qwen2.5:7b` (about 4.7 GB) for better wording on a stronger PC.

Confirm it is available and responds:

```powershell
ollama list
ollama run qwen2.5:3b "Reply with the word ready"
```

## 3. Configure the application

In the `backend` folder copy `.env.example` to `.env`:

```powershell
cd backend
Copy-Item .env.example .env
notepad .env
```

Set:

```ini
LLM_PROVIDER=ollama
LLM_MODEL=qwen2.5:3b
LLM_BASE_URL=http://localhost:11434
AI_TIMEOUT_SECONDS=120
```

`LLM_MODEL` must match a name shown by `ollama list`. `LLM_BASE_URL` must be on this computer
(`localhost` / `127.0.0.1`); other addresses are refused. Restart the backend (stop `uvicorn` with
Ctrl+C and start it again) so the settings are read.

## 4. Check it works

Sign in as a manager or admin and open **AI assistant**. The status card shows
**AI model (ollama)**. Ask a question: the badge on the answer says **AI model**. If it says
**AI model + built-in fallback**, read the note under the answer — usually Ollama is not running,
the model name is wrong, or the question took longer than `AI_TIMEOUT_SECONDS`.

## Turning it off / troubleshooting

* Set `LLM_PROVIDER=none` (or delete `.env`) and restart the backend: back to built-in analysis.
* The app works normally if Ollama is closed, not installed or the model is missing: each answer
  falls back to built-in analysis and says so.
* `model "…" not found`: run `ollama pull <model>` and check the spelling in `.env`.
* Slow answers: use a smaller model, raise `AI_TIMEOUT_SECONDS`, or keep the Ollama app open so the
  model stays loaded. Usage limits (`AI_DAILY_REQUEST_LIMIT`, `AI_DAILY_TOKEN_LIMIT`, …) still apply.
