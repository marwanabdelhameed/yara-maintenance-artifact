# Labeling a commit intent from its message

The text from "The five labels" to the end of "Decision order" is the prompt as sent, unchanged. Its remarks
about "the paper" and "RQ3" were background for the labeler and are not results of this study.

## The five labels

| Label | The message reports... | Reason for the boundary |
|---|---|---|
| Malware Evolution | adding or extending what the rules detect: new rules or rule files, new signatures, strings, indicators, samples, variants, families, tools, or techniques. Any detection target counts (rule 7). | The paper's Malware Evolution records are string additions (83.3%); the category is coverage growth, whatever the target. |
| False Positive Suppression | removing or excluding matches the author calls false, unrelated, noisy, clean, legitimate, or too broad; whitelisting; narrowing stated as a response to wrong matches. | The paper's category is a reported response to wrong matches; a bare removal has no stated reason (rule 5). |
| Optimization | a performance motive: speed, scan time, slow, faster, performance, efficiency, atoms, memory, timeout, engine cost. | The paper's Optimization records are quantifier-to-arithmetic rewrites whose effect on matching is unmeasured; only the stated motive separates them from Refactoring. |
| Refactoring | a change whose named object cannot alter what matches: metadata fields (author, date, description, reference, hash, score, severity, rank, tags, version), comments, whitespace, formatting, file paths or layout, rule or variable names, ordering, adaptation to a new format; or a `refactor:` type prefix. | The paper reports Refactoring with minimal McCabe impact and Malware Evolution with "concurrent metadata updates", so metadata-only work sits in Refactoring, as in v2. |
| Unknown | none of the above: no verb, a verb without a reason class or object (update, fix, adjust, improve, rework, change, push, release), a version, a date, a file name, or a name alone. | The paper's Unknown is the discourse failing to support assignment; the diff is not discourse. |

## Decision order

1. Read the whole message, subject and body (the `# Message:` block in the diff file header; column E holds the same text). Reason: bodies carry the reason the subject omits (#10 "too many unrelated positives", #97 "Adding Rule ...").
2. Keep only the clauses about rule files. A clause about C++ code, documentation, build files, or a converter script is ignored. If no clause about rule files remains, label Unknown. Reason: the commit is in the sample for its rule-file change, and a reason given for other code is not a reason for that change (#7).
3. Reason class stated: a word from the Optimization or False Positive Suppression row, or a conventional-commit type prefix (`refactor:`, `perf:`), gives the label directly. Reason: a stated motive outranks the verb it modifies (#12 "refactor: improved NPM rule" is Refactoring, not Malware Evolution).
4. Verb of change plus an object that fixes the class:
   - add, create, new, added, adding + rules, rule file, signatures, strings, indicators, tools, samples, families, CVE or technique detection: Malware Evolution.
   - exclude, whitelist, ignore, suppress + files or matches: False Positive Suppression (these verbs presuppose wrongly matched files).
   - update, fix, adjust, lower, raise, correct, adapt, change + a Refactoring-row object (date, description, author, score, severity, format, path, whitespace): Refactoring.
   Reason: the object, not the verb, decides; "Fix date" and "Fix rule" share a verb and not a label.
5. Verb without class or object: update, fix, adjust, improve, rework, tweak, change, push, release; a bare remove or delete; a version number; a date; a file name; a family, tool, or technique name alone; "few changes". Label Unknown. Do not open the diff to find the missing verb, direction, or motive. Reason: the same phrase heads commits that broaden, narrow, and rename rules (#13 "Adjusted Nanocore Rule" removes one string and loosens the condition), so a label here is a guess about the diff, which is what RQ3 measures against.
6. The diff's one job: when rule 4 has a verb and an object but the object's kind is not clear from the words (an "advisory", a file name after "add"), open the diff or its header to see what that object is. The diff never supplies a verb, a direction, or a motive. If the object contradicts the verb (the "added" file is a renamed file with rewritten rules), label Unknown. Reason: identifying a referent the author named is reading the message; inferring a reason the author did not give is not.
7. Non-malware targets: packers, compilers, crypto constants, debuggers and RE tools, admin and remote-access tools, hacktools, webshells, exploit templates, signing certificates. A commit that reports adding or extending their detection is Malware Evolution; one that reports removing their false matches is False Positive Suppression. Reason: the taxonomy has one coverage category and one wrong-match category; the paper's tables carry five rows, and the repositories in the sample (x64dbg/yarasigs, mthcht, ditekshen, Manalyze) treat these targets as what their rules exist to detect.
8. Secondary label (column I): only when the rule-file clauses state two different classes. Primary is the class stated first in the subject line, or first in the body when the subject states none. Reason: a fixed reading order is the only tie-break two coders apply identically (#57 "new tools + correction rules path": Malware Evolution, then Refactoring).
9. Evidence (column K): the quoted words that fired the rule, with the rule number. A row with no quote is not labeled.

## End of the text sent to the model
