# Status

**Done** means built and covered by an automated test or the browser run-through. Tests use invented placeholder questions.

| Area | Status | Notes |
|---|---|---|
| Sign-in, roles, invitations, temporary passwords, rate limits | Done | No email delivery: links are copied by the administrator |
| Google Drive sync (nested folders, changes, removals, versions) | Partly | Logic tested with a stand-in; not yet run against live Drive |
| Scheduled sync | Not built | Use "Check for changes" |
| Reading PDF, including scans | Done | Scans use Tesseract; handwriting and poor scans won't read well |
| Reading DOCX, PPTX, XLSX, TXT | Partly | Written; only TXT has been run. Old DOC, PPT and XLS are reported as unsupported |
| Source file, page, version and question number for each record | Done | No position within the page |
| Images kept with their question | Partly | Embedded pictures only; drawn diagrams are flagged as missing |
| Review, corrections with reason and history, duplicates, exclusions | Done | |
| Source preview inside the app | Not built | Links to the Drive page instead |
| FMGE pattern and subject marks from the October 2026 bulletin | Done | The bulletin says the section split may vary |
| NEET PG and INI-CET | Not built | The engine is shared; patterns must be added from official bulletins. Questions with several correct answers aren't supported |
| Paper building from existing questions, shortage report, manifest | Done | Uses rules, not an AI model |
| AI tagging, AI explanations, examiner profiles, trend analysis | Not built | Needs an AI key. Subjects are suggested by a small statistical model trained on your labelled questions |
| Independent medical check of answers | Not built | Needs a person or an AI key; the printed answer is used and labelled |
| Timed sections, resume, auto-submit, offline answers | Done | |
| Scoring, including negative marks | Done | |
| Recalculating results after an answer correction | Not built | Published papers stay frozen |
| Results, review, release control, attempt history | Done | |
| Group and question analytics, CSV export | Done | No PDF or XLSX export, candidate groups or cross-test comparison |
| Weak-area revision quizzes | Not built | Build a practice test with chosen subjects |
| Activity log | Done | |
| Error monitoring | Partly | Server logs only |
