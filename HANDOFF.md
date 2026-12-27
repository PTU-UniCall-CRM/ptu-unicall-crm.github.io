# UniCall handoff

## Audit fixes based on 67ce0ac

Apply migration 008 before deploying the updated CRM and AI proxy. Deploy the worker and desktop scripts through their normal release process. Historical intake imports use year-qualified application IDs and retain the workbook ID in custom fields. Existing rows are recognized through their saved intake metadata. Regular transfers require a unique phone candidate and matching passport. The local publishing helper and conversion watcher have separate folder-only fixes.

## Verified at 5c2e412

The public GitHub Pages CRM matched index.html after normalizing line endings. The Pages workflow publishes index.html and admin.html. Keep the private RTX control panel outside this repository.

- index.html caches eligible answers per session and answers exact knowledge-base matches locally. cloud_worker.py caches eligible prompts per user and streams partial replies. Polling is 0.25 seconds during the active window and 2 seconds when idle.
- The latest commits remove the School Visits workspace and add searchable 2026 source analytics. Preserve historical visits and Campus visit as a source. Keep import channel separate from reported acquisition source.
- sharepoint_sync.py processes a local workbook copy. Review its matching rules, intake handling, import log and optional workbook writes before adapting it. The Pages workflow does not schedule imports.

## Still to verify privately

The previous operator reported a 2026 import and a repeat run without duplicates. Confirm totals, stage distribution, original records and reported sources against the private handoff using read-only access. Never publish review files, applicant details, credentials or network addresses. Ask the owner before changing applicant data.

## Next steps

1. Check the university account's Power Automate entitlement for outbound HTTP and tenant policies. The account holder must complete Microsoft authentication personally. If blocked, agree on an alternative with the owner first.
2. Design a cloud-only scheduled import with read-only workbook access. Main admission 2026-27 belongs to 2026. Test on synthetic data first. Require repeat runs without duplicates, ambiguous matches held for review, an audit log and failure alerts. Keep workbook writes disabled.
3. Treat Main admission 2027 as a separate cycle. Test identifiers repeated across years before enabling either live import.
4. Review unresolved matches and unknown sources privately with the owner.
5. Test signed-in Copilot with a non-personal question and measure first and repeated responses. The live worker version and latency are unverified. Restart on the RTX PC only when no calls are processing.
