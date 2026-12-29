# Survey translations

Open **Translations** in the draft editor. Select Persian, English or French, then type beside each original label or download the Excel workbook. Blank translations fall back to the original. If only a plain question translation exists, respondents see that text instead of the original HTML. An existing second line is shared by all languages.

The workbook uses one row per field, including option labels keyed by stable identifiers. Edit only column C. Preserve references such as `{{12}}` in translated question text and HTML. The upload previews changes. Select **Save translations** to apply them. If the source or saved translation changed, download a fresh workbook. The file limit is 5 MiB and the Excel text limit is 32,767 characters per cell.

Respondents can switch languages using the language menu. The response retains canonical option values for branching and records the language at submission. Published surveys are immutable. Duplicate a published survey before editing its translations.

Run migration `0012_content_translations` before serving this version. It adds JSON translation fields on surveys, sections and questions, and supplies missing stable identifiers for existing option lists.
