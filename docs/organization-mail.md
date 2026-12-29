# Organization invitations

Open the survey distribution page and expand **Directory and HTML invitations**. Select a provider. Organization administrators can review directory addresses, narrow them with search and import matching addresses. Imports create personal links without sending email. A directory is bound to the exact application organization ID in `DIRECTORY_ORG`. CSV and manual contacts work independently.

Store secrets in the server environment and restart API and jobs after configuration. Apply migrations through `0013_invitation_batch`. Set `SURVEY_WEB_URL` to the public HTTPS address before sending.

## Active Directory and Exchange

Set `AD_HOST` to a certificate-matching DNS name, `AD_BASE_DN` to the intended organizational unit, and `AD_BIND_DN` and `AD_BIND_PASSWORD` to read-only service account credentials. LDAPS uses port 636. For a private CA, mount its PEM into the API container and set `AD_CA_FILE` to the container path. Enabled users with valid mail addresses are included. Limit the search base to 10,000 contacts.

Configure Django SMTP with `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` and `DEFAULT_FROM_EMAIL`. Use a relay that permits the selected sender. The SMTP relay is deployment-wide.

## Microsoft 365

Configure the Entra application with `ENTRA_TENANT_ID`, `ENTRA_CLIENT_ID`, `ENTRA_CLIENT_SECRET` and the sender mailbox in `GRAPH_SENDER`. The client credentials flow requires consent for application access to read users (User.Read.All) and send mail (Mail.Send). Scope mail access to the intended sender in Exchange. The connector uses the public Microsoft Graph cloud.

## Delivery

Survey editors enter the HTML body and preview the sanitized message. Each personal link is appended automatically. The survey title is the subject. Publishing and explicit confirmation are required. The bulk action covers all pending unsent recipients in that survey, including CSV imports, regardless of search filters. Check the recipient count before confirming. The existing per-recipient action uses SMTP.

Jobs process up to 100 queued recipients per cycle and check permissions, survey availability and completion again. The panel reports provider acceptance, not inbox delivery. A failed, interrupted or skipped message is never automatically replayed. Investigate uncertain sends with the provider before retrying. Scheduled reminders for these batches are excluded from the legacy SMTP reminder job.
