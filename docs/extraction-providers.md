# Bedrock and Ollama extraction

Fixture mode is the default. Intake requires a synthetic marker. Model suggestions pass through identifier
screening, pseudonymisation, strict schema validation, quote anchoring and conservative merge with rules.
A failure or policy block produces visible rules fallback. Human verification and the independent deadline
alert loop apply in all modes.

## Select a provider and model

In **Governance → Configuration → extraction**, copy the current content and set the fields below.
Keep the other fields from the active revision. Propose the revision, run its regression checks, have
a second supervisor sign approval, and activate it. Change the deployment mode separately and recreate
the services. Existing installations use the active revision. The `SOH_LLM_PROVIDER` and
`SOH_LLM_MODEL` environment variables seed these fields on a fresh installation.

| Field | Bedrock development | Local Ollama |
|---|---|---|
| `external_provider` | `bedrock` | `ollama` |
| `external_model` | `amazon.nova-micro-v1:0` (selected) or `amazon.nova-lite-v1:0` | `qwen2.5:1.5b` (benchmarked) or `qwen2.5:3b-instruct-q4_K_M` |
| `external_base_url` | `""` | `""` |
| `SOH_EXTRACTION_MODE` | `external_dev` | `local_ollama` |

Bedrock remains restricted to synthetic development. Selecting Bedrock in fixture, local Ollama, or
approved mode cannot send a report to AWS. In local Ollama mode any other provider selection falls back
to rules. Ollama checks for a local model before sending the narrative and refuses cloud tags or a
non-local endpoint. On this Windows workstation Docker Desktop reaches the host's loopback-bound Ollama
at the port configured in `SOH_OLLAMA_BASE_URL`. This workstation uses port 11435 for a dedicated
server with cloud disabled. The Compose default is port 11434.

### Bedrock

Set `SOH_BEDROCK_REGION=us-east-1` in the deployment environment. The worker accepts
`AWS_BEARER_TOKEN_BEDROCK` or `BEDROCK_API_KEY`. The repository-local `.env` and any
workspace-level secrets files must stay private. On this workstation the key was found one directory up.
To include that file for an intentional Bedrock development session, run
`docker compose --env-file .env --env-file ../.env up -d --build` after choosing the mode and controlled
revision. Keep region, mode and model ID reviewable. Prefer the in-region model ID for this evaluation.
A cross-region inference profile can use other destination regions. See the
[AWS API key guide](https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys-use.html) and
[Converse API](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html).

### Ollama

The Qwen2.5 1.5B and 3B models were already installed. If needed, use `ollama pull qwen2.5:1.5b`
or `ollama pull qwen2.5:3b-instruct-q4_K_M`.
Start Ollama locally with cloud features disabled. If an Ollama server is already running, restart it
after changing this setting. On PowerShell:

```powershell
$env:OLLAMA_NO_CLOUD = '1'
$env:OLLAMA_HOST = '127.0.0.1:11435'
ollama serve
```

Set `SOH_OLLAMA_BASE_URL=http://host.docker.internal:11435` in the repo's local deployment configuration.
The benchmark used `SOH_LLM_TIMEOUT_SECONDS=100` on this CPU-only workstation. The request uses
[Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs). The server's local
only setting is documented in the [Ollama FAQ](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features).

## Reproduce the small comparison

From the repo root, build the runtime image with `docker compose build migrate`. The bounded harness
checks the frozen data manifest, requires synthetic markers and picks the same records in each arm.
Each Bedrock arm makes up to 11 calls with at most 1,200 output tokens each and no automatic retry.
Run the commands separately. The Bedrock command assumes the parent `.env` holds the key on this
workstation. If the key is already passed through the repo's `.env`, use the normal Compose command.
These one-off worker commands do not change the demo database or active configuration.

```powershell
$env:SOH_BEDROCK_REGION = 'us-east-1'
$env:SOH_LLM_TIMEOUT_SECONDS = '100'
docker compose --env-file .env --env-file ../.env run -T --rm --no-deps -v ./scripts:/scripts:ro -v ./data:/fixtures:ro -e PYTHONPATH=/app worker python /scripts/heldout/compare_providers.py bedrock --model amazon.nova-micro-v1:0
docker compose run -T --rm --no-deps -v ./scripts:/scripts:ro -v ./data:/fixtures:ro -e PYTHONPATH=/app worker python /scripts/heldout/compare_providers.py ollama --model qwen2.5:1.5b
docker compose run -T --rm --no-deps -v ./scripts:/scripts:ro -v ./data:/fixtures:ro -e PYTHONPATH=/app worker python /scripts/heldout/compare_providers.py rules
```

The JSON results record synthetic source IDs, outcomes, token counts and latency. They contain no
credentials, provider response text or request narratives. See [evaluation](evaluation.md) for results.
