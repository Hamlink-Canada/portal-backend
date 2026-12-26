# Portal backend

The Portal backend is the Python service for generic Portal deployments.
Deployment-specific display names, hostnames, and service configuration belong
in deployment configuration rather than reusable code.

## Project boundaries

- Portal owns its Site and Repeater models and backend behavior.
- Public models and cross-product code belong in shared libraries; product-
  specific behavior belongs in its own repository.
- The web application does not expose privileged administrative CLI functions.
  `portal-admin` provides explicit local maintenance commands.
- The production image runs the app factory with Gunicorn and includes the
  explicit `portal-migrate` command; application startup never applies schema
  migrations.
- The OpenAPI document is generated from the route registrations and Marshmallow
  schemas with the Flask-Smorest CLI.

## Development

The backend uses Flask, SQLAlchemy, Alembic, and the shared `rpt-common`
package. Configure a database URL and install the project with a Python 3.13+
environment. The `uv` source override uses the sibling `../pyCommon` checkout
for local development. `.env.example` lists the supported environment
variables; export their values in your shell or deployment environment.
Dynaconf also reads `settings.toml` and `.secrets.toml` from the current
directory by default; set `PORTAL_CONFIG_DIR` to use another directory. The
`.env.example` file is a reference and is not loaded automatically. Keep
secrets out of source control. Set the OIDC issuer and API audience to match
your provider. The backend discovers the provider's JWKS URI from standard
OpenID Connect metadata; `PORTAL_OIDC_JWKS_URL` is available as an optional
override. Configure the provider to issue access tokens for the API audience.
The API accepts bearer access tokens only; it does not start a browser login
flow or accept ID tokens as API credentials.

Run the backend tests with:

```bash
uv run pytest
```

The test suite uses an isolated SQLite database per test and mocks access-token
validation and external country lookup for deterministic API coverage. OIDC
key parsing and signature verification also have focused tests using generated
test signing keys.

Set `PORTAL_REGISTRATION_LIFETIME_SECONDS` to the Registration Lifetime used by
the registration systems. Repeater administrative enablement and live
registration freshness are separate values: freshness is derived from the
latest registration observation and this configured lifetime. The Repeater
schema stores only the latest observation (time, address, and source); a
separate Repeater Metadata Updater is responsible for updating it. The schema
does not store registration history.

The API validates JSON request bodies with Marshmallow schemas at the Flask
route boundary. Flask-Smorest and APISpec derive the OpenAPI document from those
schemas and the registered routes. Generate the current document after route
or schema changes with:

```bash
mkdir -p api
uv run flask --app portal_backend.app:create_app openapi write --format=json api/openapi.json
```

The app does not serve the OpenAPI document by default; the command writes it
for review or publication with deployment documentation.

Site creation requires a Maidenhead locator with at least four characters
(two field letters and two square digits); two optional subsquare letters add
precision. Portal derives the locator center and country with
`coordinates2country`; a user may also
provide a latitude/longitude pair to refine the stored point and country lookup.
When supplied, the precise point must be within the grid square. Site Codes are
loaded from the bundled legacy `sitecodes.json` mapping by default; set
`PORTAL_SITE_CODES_FILE` to a deployment-managed replacement. The Site ID
allocator reserves IDs permanently after deletion. An operator must run
`portal-admin clear-site-id SITE_ID` to release one explicitly.

The Portal database role needs write access to Portal-owned tables and the
shared `node_credentials` table used by Central Auth. Central Auth should keep
its least-privilege read access to credentials. Apply the pyCommon schema first
so shared `entities` and `node_credentials` tables exist, then apply Portal's
Alembic migrations. Repeaters receive unique generated secrets; Portal returns
a secret only on creation or rotation and never includes it in repeater lists.

When `PORTAL_DATABASE_URL` is set, the Flask app attaches a SQLAlchemy engine
and session factory. Startup does not create or migrate tables.

```bash
export PORTAL_DATABASE_URL='sqlite:///portal.db'
uv sync
uv run python -m portal_backend
```

Dynaconf loads defaults first, then `settings.toml` and `.secrets.toml`, then
`PORTAL_*` environment variables, and finally any explicit app-factory
overrides. For example, `settings.toml` may contain `database_url =
"sqlite:///portal.db"` and `bind_port = 5000`; environment names use the
`PORTAL_` prefix (such as `PORTAL_DATABASE_URL` and `PORTAL_BIND_PORT`).

The app does not create or migrate database tables at startup. The Portal schema
references shared `entities` and writes shared `node_credentials`, so apply the
pyCommon schema to the same database first, using its separate migration
credential. Then apply Portal's migrations with a database account authorized
to modify the Portal schema:

Portal migrations include the initial schema and subsequent approval tables.

For pyCommon, the supported input is a mounted URL file or the
`RPT_MIGRATION_DATABASE_URL` environment variable (use a shell secret store for
local development rather than committing it). For example, with a mounted URL
file:

```bash
rpt-common-migrate upgrade --url-file /run/secrets/migration-url
portal-migrate upgrade --url-file /run/secrets/portal-migration-url
```

Portal migration credentials are optional. `portal-migrate` reads a mounted URL
file when `--url-file` is supplied, otherwise it uses
`PORTAL_MIGRATION_DATABASE_URL` when set, and falls back to
`PORTAL_DATABASE_URL`. This supports deployments that use one database account
for both migration and application access. Keep migrations explicit and run the
shared migration before Portal's migration.

### Production image

The production image runs the Flask app factory with Gunicorn's synchronous
workers and OpenTelemetry auto-instrumentation. It runs as UID/GID `10001`,
listens on `0.0.0.0:5000` by default, and supports `WEB_CONCURRENCY` to configure
the worker count. The image requires `PORTAL_DATABASE_URL`,
`PORTAL_OIDC_ISSUER`, and `PORTAL_API_AUDIENCE` at production startup. It
includes a Docker health check for `/api/v1/health`; this endpoint checks that
the process responds, not that the database is reachable.

Build locally from this repository with the sibling `pyCommon` checkout:

```bash
docker buildx build --load \
  --build-context pycommon=../pyCommon \
  --tag portal-backend:local .
```

GitHub Actions builds and smoke-checks AMD64 and ARM64 images for pull requests
and pushes to `main`. Published GitHub releases publish version and commit-SHA
tags to `ghcr.io/hamlink-canada/portal-backend`; stable releases also update
`latest`. Release builds use one resolved `pyCommon` commit for tests and the
image.

For local container runs, provide the required settings as environment
variables or mount `settings.toml` and `.secrets.toml` read-only under
`/config`. The image sets `PORTAL_CONFIG_DIR=/config`; environment variables
override values from those files. Telemetry exporters are disabled by default;
enable tracing or metrics by configuring the standard `OTEL_*` environment
variables for the selected exporter.

### Backend development preview

The mock OIDC preview is included in branch-build images and omitted from tagged
release images. It is opt-in at runtime and requires
`PORTAL_ENVIRONMENT=development` and `PORTAL_DEV_MODE=true`. Local debug and test
apps can enable it directly; a WSGI server also requires the explicit
`PORTAL_DEV_PREVIEW_WSGI=true` setting. Preview startup forces
`sqlite:///:memory:`, applies the current pyCommon and Portal Alembic migrations
to the shared in-memory connection, and seeds the preview records. The user
picker issues a short-lived RS256 access token signed by an ephemeral process
key. The API validates that token through the same bearer-token validation path
used for the configured OIDC provider. Preview routes are not registered when
the mode is off.

CRUD operations use the standard backend API and remain visible for the life of
the process. Restarting the backend discards edits and restores the original
seed. Branch-build frontend images include the preview sign-in flow; tagged
release images compile it out. The frontend build enables the flow with
`VITE_PORTAL_DEV_MODE=true` and `VITE_PORTAL_BACKEND_PREVIEW=true`.

Start the backend preview with:

```bash
PORTAL_ENVIRONMENT=development PORTAL_DEV_MODE=true uv run python -m portal_backend
```

## Backend structure

- `src/portal_backend/` — Flask app factory, database, authentication, and session.
- `src/portal_backend/api_sec/` — Marshmallow request schemas and API security.
- `src/portal_backend/routes/` — route modules split by base API resource.
- `src/portal_backend/utils/` — reusable backend helpers.
- `src/portal_backend/models/` — Portal-owned ORM models.
- `api/` — generated API reference output.
- `migrations/` — Portal-owned Alembic revisions.

The schema owns Portal's Site, Repeater, Entity profile, and Entity membership
metadata; it also allocates permanent Site ID reservations and stores
admin-controlled repeater enablement and latest registration observations.
Freshness is derived with the configured Registration Lifetime. Site and
Repeater changes are authorized through Site/Entity ownership, with
System Super Admin recognized through a configurable OIDC claim. The Portal
API exposes Entity, Site, and Repeater list/create/edit flows. The management
frontend performs OIDC Authorization Code with PKCE and sends the access token
as a bearer token; the backend validates its signature, exact issuer, audience,
and time claims.

## Approval and Site allowances

New users have a personal Site allowance of zero. In Profile they can request
one personal Site; a System Super Admin can approve or reject the request in the
review queue. Approval sets the allowance to one. Administrators can remove the
allowance; the existing Site and its Repeaters remain operational but owners
cannot change them until the allowance is restored. The allowance is distinct
from an Entity's Site limit. A decision is tied to the submitted request shown
in the queue; a rejected and resubmitted request must be reviewed again.
An administrator may lower an Entity's Site limit below its current Site count;
existing Sites remain, and no new Site may be added until capacity is available.

User-created Entities submitted through Portal start pending. System Super
Admins can approve, reject, suspend, and reapprove Entities. Owners can edit and
resubmit rejected Entities. Pending or suspended Entities cannot create Sites,
and suspended Entities' Sites and Repeaters cannot be changed by ordinary
users. Administrators retain access. Decisions and reasons are recorded in the
Portal approval history. Entity review applies to the latest saved details.
Each decision must reference the current approval version, and reapproval of a
suspended Entity is a separate action. A stale decision cannot reverse a later
suspension or apply to a resubmitted Entity.
This release provides in-app status and review only.

Apply the shared `0003_entity_approval` migration before the Portal
`0002_approvals` migration. HamClub must separately integrate the shared trusted
creation contract documented in pyCommon before it can create approved Entities.

The Portal approval migration cannot be downgraded without losing allowances,
requests, and decision history. Before upgrading, take a consistent backup of
the shared database and verify that it can be restored. For recovery requiring an
older schema, stop all database writers, restore the coordinated backup, and
deploy application versions compatible with that snapshot. Changes made after
the backup will require separate recovery; do not drop approval tables as a
routine application rollback.
