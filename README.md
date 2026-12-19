# Cross-Platform IBM ACE CI/CD with GitHub Actions

A Platform-independent Python orchestration and GitHub Actions workflow for packaging, archiving, deploying, and verifying IBM App Connect Enterprise (ACE 12 / 13) applications using `ibmint` and the ACE Administration REST API.

## Repository Structure

- `.github/workflows/ace-cicd.yml` — GitHub Actions workflow triggered on `push` to `feature`, `feature/**`, and `main` (plus `workflow_dispatch`).
- `scripts/ace_pipeline.py` — Cross-platform Python 3.9+ script (`package`, `archive`, `deploy`, `verify`).
- `ace-sample/` — Sample ACE application project (`SampleFlow.msgflow`, `SampleFlow_Compute.esql`, `MessageMapping.map`).
- `.env` — Local environment configuration (ignored by Git via `.gitignore`; never commit secrets).

## Branch & Environment Routing

| Branch | GitHub Environment | Target |
| --- | --- | --- |
| `feature`, `feature/**` | `development` | Dev integration server |
| `main` | `production` | Prod integration server |

## Workflow Steps

The workflow runs on self-hosted runners labeled `[self-hosted, ace]`:

1. **Checkout** — Checks out the repository (`actions/checkout@v4`).
2. **Package BAR** — Runs `python scripts/ace_pipeline.py package` (`ibmint package`) to build the `.bar` file under `dist/`.
3. **Archive BAR file** — Runs `python scripts/ace_pipeline.py archive` to generate `<BAR_NAME>.sha256` and `manifest.json` in `dist/`.
4. **Upload BAR file** — Uploads `dist/*.bar`, `dist/*.json`, and `dist/*.sha256` as a workflow artifact (`ace-<ref_slug>-<sha>`, retained for 30 days).
5. **Deploy BAR** — Runs `python scripts/ace_pipeline.py deploy` (`ibmint deploy`) to deploy the BAR to the configured integration node/server (or `.broker` file).
6. **Verify application status** — Runs `python scripts/ace_pipeline.py verify` to poll `GET /apiv2/servers/<server>/applications?depth=2` until the deployed application reports running (`isRunning: true` or `state: started`).

## Configuration (`.env` and GitHub Secrets)

`scripts/ace_pipeline.py` reads configuration from the `ACE_ENV_CONTENT` environment variable (populated in CI from the `ACE_ENV_FILE` GitHub Environment secret) without writing secrets to disk. When `ACE_ENV_CONTENT` is unset (such as local runs), it falls back to reading `.env` in the repository root.

### Properties Reference

| Key | Required | Description |
| --- | --- | --- |
| `APP_NAME` | Yes | Deployed ACE application name verified via the Admin REST API |
| `ACE_PROJECT` | Yes | Project name (or comma-separated list) passed to `ibmint package --project` |
| `ACE_SOURCE_DIR` | Yes | Path relative to repo root containing the ACE project(s) (e.g., `.`) |
| `BAR_NAME` | Yes | Output BAR filename ending in `.bar` (written to `dist/<BAR_NAME>`) |
| `IBMINT` | No | `ibmint` executable name or path (defaults to `ibmint`) |
| `ACE_PROFILE` | No | Path to `mqsiprofile.cmd` / `mqsiprofile` (auto-detected alongside `ibmint` if omitted) |
| `ACE_NODE` | Conditional | Integration node name (`--output-node`); required unless `ACE_BROKER_FILE` is set |
| `ACE_SERVER` | Yes | Integration server name under the node (`--output-server`) |
| `ACE_BROKER_FILE` | No | Path to a `.broker` file for remote node deployment (`--integration-node-file`) |
| `ACE_ADMIN_BASE_URL` | Yes | Node admin REST base URL (e.g., `https://ace-host:4414`) |
| `ACE_ADMIN_TOKEN` | No | Bearer token for ACE Admin REST API authentication |
| `ACE_ADMIN_USERNAME` | No | Username for HTTP Basic authentication (used if `ACE_ADMIN_TOKEN` is unset) |
| `ACE_ADMIN_PASSWORD` | No | Password for HTTP Basic authentication |
| `ACE_CA_CERT` | No | Reserved for CA PEM certificate path (currently ignored while TLS verification is disabled) |
| `ACE_VERIFY_TLS` | No | Reserved (`true`/`false`; currently ignored while TLS verification is disabled) |
| `ACE_VERIFY_ATTEMPTS` | No | REST API verification poll attempts (`1`–`30`, default `5`) |
| `ACE_VERIFY_DELAY_SECONDS` | No | Delay in seconds between verification attempts (`0`–`60`, default `3`) |

### Example `.env`

```dotenv
APP_NAME=ace-sample
ACE_PROJECT=ace-sample
ACE_SOURCE_DIR=.
BAR_NAME=my-ace-app.bar
IBMINT=ibmint
ACE_PROFILE=
ACE_NODE=INODE
ACE_SERVER=eg1
ACE_BROKER_FILE=
ACE_ADMIN_BASE_URL=https://ace-dev.example.internal:4414
ACE_ADMIN_TOKEN=
ACE_ADMIN_USERNAME=
ACE_ADMIN_PASSWORD=
ACE_CA_CERT=
ACE_VERIFY_TLS=true
ACE_VERIFY_ATTEMPTS=5
ACE_VERIFY_DELAY_SECONDS=3
```

## GitHub Actions Setup

1. Install IBM ACE runtime and Python 3.9+ on your self-hosted runner(s), and register the runner with labels `self-hosted` and `ace`.
2. Ensure `ibmint` is on `PATH` (or set `IBMINT` / `ACE_PROFILE` in your environment config). When `MQSI_FILEPATH` is not already loaded in the shell, `scripts/ace_pipeline.py` automatically sources `mqsiprofile.cmd` (Windows) or `mqsiprofile` (Linux/macOS) before running `ibmint`.
3. Create two GitHub Environments in repository settings:
   - `development` — limit deployment branches to `feature` and `feature/*`.
   - `production` — limit deployment branches to `main` and add required reviewers.
4. In each GitHub Environment, create a secret named `ACE_ENV_FILE` containing the environment's `.env` properties.
5. Push to `feature` / `feature/*` to deploy to development, or push to `main` to deploy to production.

## For Local Usage

Create a `.env` file in the project root (ignored by Git) and run individual stages from any OS:

```bash
python scripts/ace_pipeline.py package
python scripts/ace_pipeline.py archive
python scripts/ace_pipeline.py deploy
python scripts/ace_pipeline.py verify
```

## Troubleshooting & Notes

- **Windows exit code `3221225794` (`0xC0000142`)**: Happens when `ibmint.exe` runs without `mqsiprofile.cmd` initialized. `scripts/ace_pipeline.py` automatically loads `mqsiprofile.cmd` / `mqsiprofile` when `MQSI_FILEPATH` is missing; if `ibmint` is not on `PATH`, set `ACE_PROFILE` or `IBMINT` in `.env`.
- **TLS verification disabled**: Certificate and hostname verification for the ACE Admin REST API is currently disabled for both `http://` and `https://` endpoints.
- **Verification scope**: `verify` confirms the named application is running on the target integration server via the ACE Admin REST API; add flow-level integration tests or a health endpoint if commit-level behavioral verification is needed.
- **Artifact retention**: Packaged `.bar`, `.sha256`, and `manifest.json` files are archived in GitHub workflow artifacts for traceability (automated rollback is not implemented).
![alt text](image.png)
