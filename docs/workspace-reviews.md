# Workspace reviews

From the workspace dashboard open **Evaluations** at `/evaluations`. An organization or workspace admin with survey editing permission can start a cycle. The operator, subject, manager, reviewer and every additional rater must be different users with access to that workspace. A 180 needs four accounts including the operator. A 360 needs at least ten, including three peers and three direct reports.

Use the default clarity example or choose **Use my own questions**. Enter up to 50 behaviors, each with a competency name, first-person and third-person wording, and optional reverse scoring. Identical trimmed competency names group items. Questions have equal weight within a competency and competencies have equal weight. The example is not psychometrically validated.

The operator sees counts, then calculates when every assignment has been submitted. The independent reviewer previews and approves the report. The operator releases it to the subject. Only the subject can edit their own goals. Revoking removes future access. Reopening requires a reason, preserves the historical score run, and creates a new set of assignments. Browser printouts already obtained cannot be recalled.

## Scoring and disclosure

The scale is 1–5. Reverse scoring uses 6 minus the rating. Not observed is missing. Coverage must reach 60% of the applicable item weight for a valid competency score. A manager rating is individually visible. In 360, weights are 40% manager, 30% peers, 30% direct reports. Each confidential group requires at least three valid raters per competency. Required suppressed scores suppress the composite. Overall gap is self minus others. Normalized scores subtract 1 then multiply by 25, while normalized differences multiply by 25 directly.

## API boundary

The account-bound route family `/api/v1/survey/evaluations/` checks current membership and cycle assignment. The separate token workflow under `/api/v1/survey/evaluation/` only operates on cycles without a workspace. It must not enumerate or accept workspace tasks, reports, plans or frameworks. The token workflow and account workflow are not interchangeable.

## Reproduce the checks

- Run `python manage.py test app.surveys.test_evaluation_api app.surveys.test_evaluation_scoring` in the API environment, using an isolated test database.
- For browser tests use only a disposable local API with a fresh database and local web build. Migrate, then set `EVALUATION_DEMO=1` and a temporary random `EVALUATION_DEMO_PASSWORD`. Run `python manage.py seed_evaluation_demo`. Existing passwords are never reset by this command.
- Set `EVALUATION_DEMO_API` to the loopback API origin using 127.0.0.1 and port, `E2E_BASE_URL` to the local web origin and `E2E_CHANNEL=chrome` if using installed Chrome. Keep the same password in the test process. Run `node frontend/tests/evaluations.cjs` with `EVALUATION_PATTERN=180` or `360`. Each scenario creates a new workspace review through the UI. Use separate isolated test instances or allow the login throttle window to reset between scenarios.
- Browser journeys use actual local API calls. The browser check used an isolated SQLite demo API and the integration suite used PostgreSQL. These do not measure throughput, accessibility conformance or production readiness.

Remaining work includes role-specific expected levels, behaviorally anchored scales, independent manager/coach releases, dedicated PDF generation and extended development check-ins.
