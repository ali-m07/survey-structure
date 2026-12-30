# Survey translations

Open **Translations** in the draft editor. Select Persian, English or French, then type beside each original label or download the Excel workbook. Blank translations fall back to the original. If only a plain question translation exists, respondents see that text instead of the original HTML. An existing second line is shared by all languages.

The workbook uses one row per field, including option labels keyed by stable identifiers. Edit only column C. Preserve references such as `{{12}}` in translated question text and HTML. The upload previews changes. Select **Save translations** to apply them. If the source or saved translation changed, download a fresh workbook. The file limit is 5 MiB and the Excel text limit is 32,767 characters per cell.

Respondents can switch languages using the language menu. The response retains canonical option values for branching and records the language at submission. Published surveys are immutable. Duplicate a published survey before editing its translations.

Run migration `0012_content_translations` before serving this version. It adds JSON translation fields on surveys, sections and questions, and supplies missing stable identifiers for existing option lists.

## Required languages and publish checks

The Translations workspace lists Persian, English and French with a `translated/total` completeness count and checkboxes for **Required languages before publishing**. Toggling a checkbox saves `settings.required_languages` through `PATCH /api/v1/survey/surveys/{id}/` with the existing settings object. The publish check note lists the missing fields for the currently selected target locale before publication.

`settings.required_languages` is optional. When absent, publication behaves as before and no translation check runs. When present it must be a list of unique language codes from `fa`, `en`, `fr` (at most three); any other value returns HTTP 400 with a `required_languages` error.

When `required_languages` is a non-empty list, `POST /api/v1/survey/surveys/{id}/publish/` verifies that every translatable field has a non-empty translation for each required language:

- survey `title` and `description` (only when the original is non-empty)
- section `title` and `description` (only when the original is non-empty)
- question `question_text` and `question_html` (only when the original is non-empty)
- every option label, keyed by its stable option id
- matrix row and column labels

Missing items return HTTP 400 with `{"translations": {"missing": [...]}}`. Each entry carries `locale`, `key` (the same key used by the translation workbook, for example `question.5.question_text`), `kind` and `original`. The list is capped at 50 entries; the first missing fields are returned. Nothing is published and the survey stays in draft.

## Localized exports

`GET /api/v1/survey/surveys/{id}/export/?format=csv|xlsx|pdf&locale=fa|en|fr` adds optional localized labels:

- Column headers use the question's translated `question_text` when present.
- Answer cells display the translated option label from `option_translations[option_id][locale]` and translated matrix row/column labels when present.
- Survey and question headings in the PDF export use the same translations.

Without `locale`, exports keep the original labels and headers exactly as before. The column shape does not change: there is no locale column, and `[codes]` columns continue to carry stable option ids. Blank translations fall back to the original text. Built-in sentinel labels (`None of the above`, `Other: ...`) are not localized. An unsupported `locale` value returns HTTP 400. The explorer export (`responses/export/`) is separate and is not changed by this parameter.

## Fallback rule

A blank translation always falls back to the original authored text. For questions, a plain `question_text` translation replaces the original HTML when no `question_html` translation exists. The second line (`secondary_text`) is shared by all languages and is not required per locale. Responses store canonical option values and the response language in submission metadata, so switching respondent language never changes answer identity.
