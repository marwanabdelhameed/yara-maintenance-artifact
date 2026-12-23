# Intent labeling instructions (the workbook's Instructions sheet, verbatim)

Intent labeling. One commit per row. Pick ONE primary intent in column H; a secondary intent in column I only if clearly present.
The data: column J names the commit's diff file in the folder commits/ beside this workbook. Column C links to the same commit on GitHub.
Labels:
  Malware Evolution: adds or updates detection for new samples, variants or families; broadens what the rule catches.
  False Positive Suppression: removes or narrows strings or conditions so the rule stops matching clean files.
  Optimization: changes made for scan speed or engine efficiency.
  Refactoring: rename, reorder, cleanup, metadata, references, comments, formatting; what the rule catches is unchanged.
  Unknown: neither the message nor the diff says.
Decision tree, in this order:
1. Read the commit message (column E). If it states the reason, label from the message:
     false positive / FP / noise / whitelist / too broad        -> False Positive Suppression
     new sample / variant / family / coverage / add rule for X   -> Malware Evolution
     performance / speed / slow / optimize                       -> Optimization
     rename / reorder / cleanup / typo / metadata / reference    -> Refactoring
   If the message says nothing useful ("update", a date, a version, "fix"), go to step 2.
2. Open the diff.
     only meta or comments changed                                 -> Refactoring
     strings or conditions removed, or made stricter (more and, fewer or, longer literals, added filesize or header checks that exclude files) -> False Positive Suppression
     strings or conditions added, or made broader (new strings, more or, whole new rules added)   -> Malware Evolution
     same logic rearranged, nothing caught differently -> Refactoring
     regex replaced by literals, atoms shortened, a cheap header check moved to the front of the condition -> Optimization
     you cannot tell after two minutes                              -> Unknown
3. Huge diff (dozens or hundreds of rules): read the first three changed rules. If they show one pattern, label by it. A commit that only adds new rules is Malware Evolution. A commit that only touches meta in every rule is Refactoring.
4. Secondary intent (column I): only if a second pattern appears in at least a third of the changed rules.
