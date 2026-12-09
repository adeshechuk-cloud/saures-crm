# SAURES CRM — source import

This private repository is initialized for a **synthetic release-candidate qualification**, not production.

Expected source archive: `SAURES-CRM-Qualification-Package.zip`
- 478 files
- SHA-256: `5c33f64f2d97bd5f4a2a47a832be519673956b7da80248eb155d22a1c3c8aa3d`

Commit the original ZIP unchanged to the repository root on main. The import action verifies integrity, checks the five existing workflow definitions, creates a new `release-candidate` branch, extracts the source, and requests the qualification workflow. It refuses to overwrite an existing candidate branch. The archive is retained on main but not in the candidate checkout.

No production data, provider secrets, public deployment or paid infrastructure is authorized by this import. A green synthetic run is not production acceptance.
