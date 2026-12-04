# Reference documents

Put documents here that already define your data: data dictionaries, code tables, glossaries,
business rules, metric policies. `scripts/draft_metric.py` reads every `.md` and `.txt` file in this
folder (except this README), splits it into passages at blank lines, and offers the passages most
related to each request to the AI as citable evidence (`ref:<file>#<passage number>`).

Tips:
- One idea per paragraph. Each paragraph becomes one citable passage.
- Say where the text comes from at the top of each file, with a link, so reviewers can check it.
- Give every file a line `Sensitivity: <level>` within its first ten lines (public, internal,
  confidential or restricted). The AI gateway (`governance/ai_policy.yml`, with the ceilings in
  `governance/organization.yml`) withholds a file with no
  such line, and withholds anything above the level allowed for the model or agent receiving it.
  Free hosted tiers that may train on prompts receive public files only.
