# Vexa local demo — bot joins Meet, transcribes, POSTs to my webhook

Verified environment: macOS 26.5.2, Apple Silicon (arm64), Python 3.14.4,
Docker 29.4.3 / Compose v5.1.4.

## Two blockers found in Vexa's source (read before starting)

**1. Vexa's own docs say user webhooks have never worked against a real receiver.**
From `docs/docs/webhooks.mdx` in the repo:

> User webhooks are present in the codebase but have **never fired against a real
> external receiver** — module tests use an in-memory transport. Treat the feature
> as untested until a live delivery is proven.

**2. The `PUT /user/webhook` SSRF guard blocks every address your laptop has.**
`webhooks/ssrf.py` rejects `127.0.0.0/8`, `10/8`, `172.16/12`, `192.168/16` and the
hostname `localhost`. On this machine `host.docker.internal` resolves to
`192.168.65.254`, which is inside `192.168/16` — so the per-user webhook cannot
reach a FastAPI app on this host at all. Not a config error; it is the guard's purpose.

**The way through:** use the *operator system webhook* instead. It is a separate,
deployment-owned sink (`webhooks/system.py`) that fires exactly `meeting.completed`
and `bot.failed`, and has an explicit opt-in for private HTTP. It is configured by
env var rather than by API call, so `dispatch.py` does not register it.

Its target must be a **literal private IP** — `_is_private_http_target()` accepts
private/loopback/link-local IPs, `localhost`, single-label names, and `*.svc`, but
**not** `host.docker.internal` (three labels, not `.svc`). Use `192.168.65.254`.

`poll_transcript.py` is the fallback that proves join → transcribe → retrieve
without depending on webhooks at all.

## Setup

### 1. Raise Docker's memory

Vexa's README asks for 8 vCPU / 16 GB. Docker Desktop here has 10 CPUs but **8 GB**.
Raise it to at least 12–16 GB in Docker Desktop → Settings → Resources, or use
`make lite` (single-container, for constrained hosts).

### 2. Vexa stack

```bash
git clone https://github.com/Vexa-ai/vexa.git ~/vexa
cd ~/vexa && make all
```

Prints a Terminal UI on `:13000`, an API gateway on `:18056`, and a `vxa_...` API key.

> arm64 note: the published images are `vexaai/v012-*`. I could not confirm they
> publish arm64 variants. If `make all` fails with "no matching manifest", set
> `DOCKER_DEFAULT_PLATFORM=linux/amd64` and expect slow emulation.

### 3. Local Whisper (required — without it bots record but produce no transcript)

`make all` does **not** include speech-to-text. Run the bundled CPU unit:

```bash
cd ~/vexa/deploy/transcription
cp .env.example .env          # set MODEL_SIZE, API_TOKEN
docker compose -f docker-compose.cpu.yml up -d
curl http://localhost:8083/health
```

Then in `~/vexa/deploy/compose/.env`:

```ini
TRANSCRIPTION_SERVICE_URL=http://host.docker.internal:8083
TRANSCRIPTION_SERVICE_TOKEN=<the API_TOKEN you just set>
```

(`/v1/audio/transcriptions` is appended automatically. This unit ignores
`TRANSCRIPTION_MODEL` — it uses its own `MODEL_SIZE`.)

### 4. Point the system webhook at this app

Also in `~/vexa/deploy/compose/.env`:

```ini
VEXA_SYSTEM_WEBHOOK_URL=http://192.168.65.254:8000/vexa/webhook
VEXA_SYSTEM_WEBHOOK_SECRET=whsec_local_demo_secret
VEXA_SYSTEM_WEBHOOK_ALLOW_PRIVATE_HTTP=true
VEXA_SYSTEM_WEBHOOK_TIMEOUT_S=10
```

Then `make down && make up`. If `192.168.65.254` stops working after a Docker
Desktop upgrade, re-check with `docker run --rm alpine getent hosts
host.docker.internal`, or use this Mac's LAN IP `192.168.10.26` (also private,
also accepted).

### 5. This app

```bash
cd ~/Desktop/vexa-demo
source .venv/bin/activate
export VEXA_API_KEY=vxa_...                       # from `make all`
export VEXA_WEBHOOK_SECRET=whsec_local_demo_secret # must match step 4
uvicorn webhook_app:app --host 0.0.0.0 --port 8000
```

`--host 0.0.0.0` is required — on `127.0.0.1` the containers cannot reach it.

## Run it

```bash
python dispatch.py https://meet.google.com/abc-defg-hij
```

Admit the bot in the Meet UI, talk for ~30s, end the call. The transcript should
print in the uvicorn console. If nothing arrives within a couple of minutes:

```bash
python poll_transcript.py abc-defg-hij
```

## Confirm these against a real run

- **`PUT /user/webhook` body fields.** `dispatch.py --register-user-webhook` sends
  `{"webhook_url", "webhook_secret"}`. Not pinned in Vexa's contract goldens —
  check `http://localhost:18056/docs`. (Expect an SSRF rejection for local URLs.)
- **The HMAC signature.** Implemented as `sha256=hmac_sha256(secret, "<ts>.<raw_body>")`
  per the webhook.v1 spec and self-consistent, but I could not reproduce the repo's
  golden signature hex, and no live delivery has ever been proven. If the first real
  delivery 401s, the console dumps expected vs received — or unset
  `VEXA_WEBHOOK_SECRET` to accept unverified and read the real headers.
- **Whether the system sink fires at all.** Module-tested only, like the user sink.

## Files

| File | Purpose |
|---|---|
| `dispatch.py` | Meet URL → meeting code → `POST /bots` |
| `webhook_app.py` | `POST /vexa/webhook`: verify HMAC, dedupe, fetch + print |
| `transcript_fmt.py` | `GET /transcripts/...` → `Speaker: text` |
| `poll_transcript.py` | Webhook-free fallback |
