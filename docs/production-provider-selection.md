# Production Provider Selection

Selected for this phase:

- Supabase: production Postgres + Auth primitives.
- Vercel: Next.js frontend deployment target; the web app only.
- The API and worker: one always-on container host with a persistent volume, from the root `Dockerfile`. They do not run on Vercel, because a run can outlast a function time limit and files need a lasting disk. The host itself is an owner decision (`docs/production-launch-plan.md`).

External publication, paid media, and third-party analytics providers remain disabled until concrete provider credentials/scopes are connected and verified. The repository will ship provider interfaces, policy gates, audit records, and deterministic dry-run implementations first.
