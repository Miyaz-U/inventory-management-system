// Starts the real FastAPI backend for Playwright on a fresh, migrated and seeded SQLite database.
// Cross-platform (Windows/macOS/Linux); always uses the built-in AI mode (no LLM, zero cost).
import { spawn, spawnSync } from 'node:child_process'
import { existsSync, rmSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const backend = resolve(dirname(fileURLToPath(import.meta.url)), '../../backend')
const venvPython = process.platform === 'win32' ? join(backend, '.venv', 'Scripts', 'python.exe') : join(backend, '.venv', 'bin', 'python')
const python = existsSync(venvPython) ? venvPython : 'python'
const port = process.env.API_PORT || '8001'
const env = { ...process.env, DATABASE_URL: 'sqlite:///./e2e.db', SEED_ADMIN_PASSWORD: 'admin12345', LLM_PROVIDER: 'none' }

for (const f of ['e2e.db', 'e2e.db-shm', 'e2e.db-wal']) rmSync(join(backend, f), { force: true })
const seed = spawnSync(python, ['-m', 'app.seed', '--demo'], { cwd: backend, env, stdio: 'inherit' })
if (seed.status !== 0) process.exit(seed.status ?? 1)

const server = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', port], { cwd: backend, env, stdio: 'inherit' })
const stop = () => server.kill()
process.on('SIGINT', stop)
process.on('SIGTERM', stop)
server.on('exit', (code) => process.exit(code ?? 0))
