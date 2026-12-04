---
name: release-notes
description: Use when turning a change list into release notes users understand: highlights, what changed, what to do, known issues.
version: 2
---
# Release notes

## When to use
A version ships and users need to know what changed and what they must do.

## Inputs
- Change list (commits, tickets or bullet notes)
- Version number and date, if known
- Audience (end users, admins, developers)

## Output
One page: Version and date, Highlights (2 to 3 user-visible gains), New, Improved, Fixed, Known issues, What you need to do.

## Steps
1. Sort every change into New, Improved or Fixed. Drop internal refactors users cannot see.
2. Put breaking changes first, in plain words, with the exact action needed.
3. Write each line as the user benefit, then the change.
4. Write 'nothing' under What you need to do when no action is needed.

## Rules
- Use only the change list you were given. Never invent features, fixes or dates.
- Mark a missing version or date as NEEDS INFO.
- No marketing adjectives. State what is true.

## Example
Input: 'search now ignores accents; fixed crash on empty export'. Output line: 'Search finds names with or without accents (Improved)' and 'Exporting an empty list no longer crashes the app (Fixed)'.
