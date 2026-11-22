# Prompt log

Rules: log every significant AI use. Phase 1 needs **at least 5 entries, including 2 where the first AI answer was wrong and you improved the prompt**. Be honest: fixed or rejected answers earn marks when you explain why. Never paste passwords, real personal data or other teams' code.

| # | Date | Who | Task | Tool | Prompt (summary or full text) | First AI answer: what was wrong / missing | Improved prompt or manual fix | Final result | Lesson |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 2026-11-22 | Elsawy | Draft user stories from FR-1..FR-28 | Claude | "Turn the functional requirements into at least 25 user stories with given/when/then, keep every Must, map each to an FR and hard case." | _Elsawy: fill in after reviewing (check numbering, missing Musts, wrong numbers in fee examples)._ | _fill in_ | `docs/requirements.md` section 5 | _fill in_ |
| 2 | 2026-11-22 | Elsawy | Find ambiguities in the brief | Claude | "List what is unclear in this brief and propose a decision for each." | _Elsawy: record which proposals you rejected or changed (for example A13, whose wallet an agent payment charges)._ | _fill in_ | `docs/requirements.md` section 8 | _fill in_ |
| 3 | 2026-11-22 | Elsawy | Check the user stories against the team's PlantUML use-case diagram | Claude | Pasted the diagram: "if this is the use case, check if you need to change the user stories" | The first story set disagreed with the diagram: US-02 had Support doing the upgrade (diagram: Customer), reconciliation was one story (diagram: generate + review), and NetCo had no story. My first use-case diagram was Mermaid although the team uses PlantUML | US-02 rewritten, US-31 split, US-36 and US-37 added, use-case-to-story table added. _Elsawy: note how you would prompt better next time, e.g. paste the diagram before asking for stories._ | `docs/requirements.md` section 5 | AI stories drift from the team's diagrams unless the diagrams are given up front |
| 4 | 2026-11-22 | Elsawy | Find gaps in the team's use-case diagram and fix the source | Claude | "fix the diagram source, just the puml not the render" | The diagram had no Send Notification use case (FR-22 is Must), no ledger/audit includes for callbacks and refund approval, no agent wallet view and no way to create agents | `use-case.puml` edited and compile-checked; US-38 and decision A30 added. _Elsawy: record that Mothtar agreed to the diagram changes._ | `docs/design/use-case.puml` | Ask the diagram owner before changing their diagram |
| 5 | | Mothtar | Class diagram | | | | | | |
| 6 | | Mothtar | Sequence diagrams | | | | | | |
| 7 | | Yasser | State diagram | | | | | | |
| 8 | | Yasser | ER diagram | | | | | | |
| 9 | | Mazen | Dockerfile / CI workflow | | | | | | |

Known trap to watch for: AI class diagrams often forget the wallet's **held balance**, and AI state diagrams often add transitions that are not in brief section 2.5.
