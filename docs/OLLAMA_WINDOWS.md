# Optional: local AI with Ollama on Windows (free)

The AI assistant works **without any AI model**: by default (`LLM_PROVIDER=none`) the four agents
(Retail Supervisor, Inventory Intelligence, Sales Intelligence and Stock Replenishment) answer with
built-in analysis of your live store data, at zero cost. Ollama is an optional extra that lets a model
running **on your own computer** write the wording of the answers. Paid cloud AI services are not
supported by this project.

The figures in every answer always come from the store database (read-only), never from the model.
Replenishment quantities, dates and suppliers are calculated by the backend; the model only explains
them, and an explanation containing a number that is not in the calculated results is rejected. No
agent can change stock, prices, sales, payments or purchase orders, with or without Ollama.

All commands below are for the Windows **Command Prompt (CMD)**: press Win + R, type `cmd`, press Enter.

## 1. Install Ollama

Requirements: Windows 10/11 (64-bit), about 4 GB free disk space and 8 GB RAM for a 3B model.

Either download **OllamaSetup.exe** from <https://ollama.com/download/windows> and run it, or install it
from Command Prompt:

```bat
winget install --id Ollama.Ollama -e
```

Ollama starts in the background (tray icon) and listens only on `http://localhost:11434`.
Close and reopen Command Prompt, then check it:

```bat
ollama --version
curl http://localhost:11434/api/tags
```

The second command prints a short JSON list of the models you have (empty at first). `curl` is
included with Windows 10 and 11.

## 2. Download a model manually (one time)

The application **never downloads models**; downloading is always your own manual step:

```bat
ollama pull qwen2.5:3b
```

* `qwen2.5:3b` (about 1.9 GB) is recommended: small, fast on a CPU, good at the JSON replies the agents need.
* Alternatives: `llama3.2:3b` (about 2 GB); `qwen2.5:7b` (about 4.7 GB) for better wording on a stronger PC.

Confirm it is available, then that it responds:

```bat
ollama list
ollama run qwen2.5:3b "Reply with the word ready"
```

Run `ollama run` only after `ollama list` shows the model: Ollama itself downloads a missing model
when you start it with `ollama run`.

## 3. Configure the application

In the `inventory-management-system\backend` folder, create `.env` from the example if you have not
already done so (this skips the copy when `.env` exists), then open it in Notepad:

```bat
cd backend
if not exist .env copy .env.example .env
notepad .env
```

Change or add these lines and save the file:

```ini
LLM_PROVIDER=ollama
LLM_MODEL=qwen2.5:3b
LLM_BASE_URL=http://localhost:11434
AI_TIMEOUT_SECONDS=120
```

* `LLM_MODEL` must match a name shown by `ollama list`.
* `LLM_BASE_URL` must be on this computer (`localhost`, `127.0.0.1` or `::1`); any other address is
  refused and the assistant uses built-in analysis.
* `AI_TIMEOUT_SECONDS=120` gives a local model more time than the default 30 seconds.

Restart the backend so the settings are read: press Ctrl + C in the backend window, then start it again
from the `backend` folder:

```bat
uv run uvicorn app.main:app --reload --port 8000
```

## 4. Check it works

Sign in as a manager or admin and open **AI assistant** (cashiers do not have it). The status card
shows **AI model (ollama)**. Ask a question: the badge on the answer says **AI model**. If it says
**AI model + built-in fallback**, read the note under the answer — usually Ollama is not running, the
model name is wrong, or the question took longer than `AI_TIMEOUT_SECONDS`. A replenishment question,
for example "What should I reorder before the next festival?", is answered with the Stock Replenishment
Agent.

## Turning it off / troubleshooting

* Set `LLM_PROVIDER=none` in `backend\.env` and restart the backend: back to built-in analysis.
* The app works normally if Ollama is closed, not installed or the model is missing: each answer
  falls back to built-in analysis and says so.
* `Model '…' is not in Ollama`: run `ollama pull <model>` yourself and check the spelling of
  `LLM_MODEL` in `.env`.
* `'ollama' is not recognized as an internal or external command`: close and reopen Command Prompt
  after installing, or start Ollama from the Start menu.
* Slow answers: use a smaller model, raise `AI_TIMEOUT_SECONDS`, or keep the Ollama app open so the
  model stays loaded. Long replenishment explanations on a large store may exceed the per-question
  token limit (`AI_MAX_RUN_TOKENS`, default 6000); the built-in explanation is then shown. Usage limits
  (`AI_DAILY_REQUEST_LIMIT`, `AI_DAILY_TOKEN_LIMIT`, …) still apply.
* `used figures that are not in the calculation (…)` / `not in the results (…)`: the model wrote a number
  or date that the store data does not contain, so its text was replaced by the built-in explanation
  (this is the safety check working). The rejected model text is saved in the run's trace as `rejected`;
  to see it, run this in the `backend` folder:

  ```bat
  uv run python -c "import json,sqlite3; r=sqlite3.connect('retail.db').execute('select trace from ai_runs order by id desc limit 1').fetchone(); [print(t['step'], '->', t['rejected']) for t in json.loads(r[0]) if t.get('rejected')]"
  ```
