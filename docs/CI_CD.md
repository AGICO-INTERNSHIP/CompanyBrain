# CI and production deployment

GitHub Actions runs backend and frontend checks on every push and pull request. A successful push
to `main` then deploys that exact commit to Vercel and the Render API and worker services.
Pull requests run checks only; they do not deploy production.

## One-time provider setup

### GitHub

In **Repository Settings → Secrets and variables → Actions**, add these repository secrets:

| Secret                     | Value                                                |
| -------------------------- | ---------------------------------------------------- |
| `VERCEL_TOKEN`             | A Vercel access token allowed to deploy this project |
| `VERCEL_ORG_ID`            | The Vercel team or account ID for the project        |
| `VERCEL_PROJECT_ID`        | The Vercel project ID                                |
| `RENDER_API_TOKEN`         | A Render API key allowed to deploy both services     |
| `RENDER_API_SERVICE_ID`    | The Render service ID for the FastAPI backend        |
| `RENDER_WORKER_SERVICE_ID` | The Render service ID for the indexing worker        |

Set up the GitHub `production` environment if you want to add deployment approvals or environment-
scoped secrets later.

### Vercel

Disable automatic Git deployments for the Vercel project. Otherwise, Vercel may deploy a push
independently of these checks. GitHub Actions builds with the Vercel production environment and
deploys the prebuilt result only after both CI jobs pass. The deploy commands run from the repository
root so Vercel resolves the project's configured `frontend` Root Directory correctly.

### Render

Turn off **Auto-Deploy** for both the backend and worker services. The workflow calls Render's
deploy API with `github.sha`, so each service is asked to deploy the same commit that passed CI,
not whichever commit happens to be latest when a deploy hook runs.

## Branch protection

Protect `main` in **Repository Settings → Branches** or **Rules → Rulesets**. Require pull requests
and require both checks before merging:

- `Backend checks`
- `Frontend checks`

This prevents a failing or skipped CI run from being merged through the normal workflow. Restrict
administrator bypass if the checks must be mandatory for everyone.

## What is checked

- Backend: Ruff and the complete pytest suite with coverage output.
- Backend CI uses Ubuntu 24.04 to match the available Python 3.12.10 runtime.
- Frontend: locked dependency install (`npm ci`), TypeScript check, and Next.js production build.
- Production deployment: runs only for a push to `main` and only after both check jobs succeed.

CI frontend build uses placeholder public configuration and does not connect to Supabase. Vercel
production configuration is pulled from the selected Vercel project during the deploy job. Backend
tests run without production credentials.

If a deployment step fails, the Actions run fails and the affected provider's deployment should be
checked before retrying or reverting. A successful Render API request means the deployment was
accepted; monitor the Render service until its build and health checks complete.
