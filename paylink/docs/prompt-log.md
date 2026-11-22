# Prompt log

Rules: log every significant AI use. Phase 1 needs **at least 5 entries, including 2 where the first AI answer was wrong and you improved the prompt**. Be honest: fixed or rejected answers earn marks when you explain why. Never paste passwords, real personal data or other teams' code.

| # | Date | Who | Task | Tool | Prompt (summary or full text) | First AI answer: what was wrong / missing | Improved prompt or manual fix | Final result | Lesson |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 2026-11-22 | Elsawy | Draft user stories from FR-1..FR-28 | Claude | "Turn the functional requirements into at least 25 user stories with given/when/then, keep every Must, map each to an FR and hard case." | _Elsawy: fill in after reviewing (check numbering, missing Musts, wrong numbers in fee examples)._ | _fill in_ | `docs/requirements.md` section 5 | _fill in_ |
| 2 | 2026-11-22 | Elsawy | Find ambiguities in the brief | Claude | "List what is unclear in this brief and propose a decision for each." | _Elsawy: record which proposals you rejected or changed (for example A13, whose wallet an agent payment charges)._ | _fill in_ | `docs/requirements.md` section 8 | _fill in_ |
| 3 | | Mothtar | Class diagram | | | | | | |
| 4 | | Mothtar | Sequence diagrams | | | | | | |
| 5 | | Yasser | State diagram | | | | | | |
| 6 | | Yasser | ER diagram | | | | | | |
| 7 | | Mazen | Dockerfile / CI workflow | | | | | | |

Known trap to watch for: AI class diagrams often forget the wallet's **held balance**, and AI state diagrams often add transitions that are not in brief section 2.5.
