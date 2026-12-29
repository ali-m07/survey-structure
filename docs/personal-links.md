# Personal survey links

1. Set SURVEY_WEB_URL to the HTTPS origin reachable by respondents and restart the API and worker before exporting. A localhost link only works on the machine hosting the app.
2. In the builder, enable invitation-only access if public responses should be blocked. Leave repeat submissions disabled for one response per invitation. Publish before distributing.
3. In Publish, upload a UTF-8 CSV with an email header. A one-column list without a header also works. The limit is 10,000 contacts and 5 MiB per upload. Importing creates links without sending email. Existing links and responses remain unchanged.
4. Review invalid row numbers and download the CSV. It contains all invitations for that survey. Treat the file as confidential. Send each person only their own link.
5. Refresh the tracking panel to see unopened, opened without completion, and completed invitations. Filter by email or status. A visit is recorded on first visible page load and a submission also fills a missing visit timestamp. The link identifies the invitation, not necessarily the person using it. Browser automation and forwarded links can affect counts.

Workspace editors and admins can view the directory. Inform participants of tracking before distribution. Bulk imports use identified invitations. Use a separate public questionnaire for anonymous collection.
