# Prompts for Claude Code

Paste one of these at the start of a Claude Code session in the repo folder.

## First session

```
Read CLAUDE.md, docs/PRD.md, docs/LLD.md and TRACKER.md in full before doing anything.

Then give me, in under 15 lines:
1. Your understanding of what we're building, in three sentences.
2. Anything in the PRD, LLD or tracker that looks wrong, unclear or contradictory.
3. The first task you'll pick and what you need from me for it.

Don't write any code until I reply. After that, follow the workflow in CLAUDE.md
exactly: one task at a time, tests and checks before marking done, tracker updated,
commits in my name with no attribution lines, and stop at every Owner action and gate.
```

## Every later session

```
Read CLAUDE.md and TRACKER.md. Check `git log --oneline -15` and `git status`.

Tell me in a few lines: what was finished last, whether anything is half done
(a task marked doing, uncommitted changes, failing checks), and which task is next.
If something is half done, finish or clean it up first. Then carry on with the
tracker, following CLAUDE.md.
```

## At a gate

```
We're at the gate for this phase. Write the phase report the tracker asks for,
then give me a short summary: what got built, the numbers against the PRD targets,
what didn't work, and what you'd change in the design. Don't start the next phase.
```

## When something looks off

```
Stop the current task. Explain what you were doing, what went wrong, and the
options you see, with the one you'd pick. Don't change any more files until I reply.
```
