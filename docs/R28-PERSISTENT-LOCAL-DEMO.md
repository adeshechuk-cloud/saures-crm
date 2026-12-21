# R28: persistent local web-only DEMO (Windows)

This is a **synthetic test contour**, not production. Do not enter real customer data,
provider credentials, or connect external services. G-E0/G-E1 remain open.
The production control gate (candidate_evidence.py and gate_policy.py) is unchanged.

Use the retained, tested local runtime under `work` (see the R28 acceptance report for
its exact directory). The source-only candidate deliberately has no compiled assets.
Existing local Node 22, Python and PostgreSQL 16 plus the pinned runtime dependencies
must remain available. No software is automatically installed or downloaded.

From that prepared runtime directory:

```powershell
.\PILOT-WINDOWS.ps1 check
.\PILOT-WINDOWS.ps1 start
# From a separate PowerShell, or Ctrl+C in the original terminal:
.\PILOT-WINDOWS.ps1 stop
.\PILOT-WINDOWS.ps1 status
.\CREATE-DEMO-SHORTCUT.ps1
```

On first start, confirm `DEMO` and choose a new synthetic administrator password (at
least 12 characters). The launcher creates only its own new dedicated local
PostgreSQL 16 data directory with fresh synthetic schema and one account `admin`. The pinned bare release schema is wrapped in a synthetic initialization transaction and applied atomically with the existing schema, core and auth fence scripts; prepared databases are never changed by this initialization.
It never selects an existing PostgreSQL database or imports real data. On subsequent
starts, confirm `DEMO` and sign in with the same admin password; it does not recreate
or reset the account/database. The browser opens at http://127.0.0.1:8790/ only
after local owned listener and authentication-gate checks.

The paired database and API run on loopback ports 55432 and 8790. A conflicting
listener, prior unverified process, incorrect config, incomplete initialization,
missing protected marker, or schema revision mismatch blocks launching.
No service registration, auto-start, reboot, arbitrary PID termination, deletion
or automatic migration; the foreground owner stops its own API and PostgreSQL
in that order. Data persists while stopped.

Database credentials are generated randomly, sent in memory to bootstrap
processes, and stored only in a CurrentUser DPAPI protected marker under Windows
LocalAppData, separated from project files and any DB backup. Windows initdb receives only a transient sensitive SCRAM verifier file (not plaintext password), removed after bootstrap or failure. Its identity,
schema and PostgreSQL configuration are checked each start. The Windows user
and machine must remain available to decrypt it. An OS owner can tamper with
their own environment; this is not a production security boundary. Do not
copy this credential marker into Git or cloud; a missing/invalid marker is an
explicit recovery blocker, not a reason to reset. Integration keys are a
separate protected mechanism; they are not provisioned automatically here.

The shortcut command creates a single `.lnk` **beside the prepared runtime script**,
never writes Desktop automatically, and refuses overwrite. If desired, copy that
shortcut manually to the Desktop; it invokes only PowerShell/browser, not a native
CRM app, installer, or executable wrapper. Keep the prepared runtime and cached
toolchain at their existing paths. Desktop placement and actual owner data startup
are separate local actions requiring the owner's confirmation; acceptance fixtures
must not be reused as owner data.
