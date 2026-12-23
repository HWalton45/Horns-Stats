# HornsStats weekly update runbook

Runs every Sunday morning (US Central) as a scheduled task. Harrison approved
publishing straight to the public site; he fixes anything wrong by hand.

Artifact (site + database): https://claude.ai/artifact/FCnG1BHQMfcrTV9jVnqzKG
Database writes need `shared_live: "public"`.
Public site repo: https://github.com/Horns-Stats/horns-stats.github.io (branch `main`, file `index.html`).
Script: `automation/weekly_update.py` (this folder). Source: ESPN's public JSON API
(site.api.espn.com), allowed in the cloud environment's network settings.

## Steps

1. Season = the current football season: the year of the most recent August
   (a January bowl game belongs to the season before).
2. Dump these with `db_list` (`as_file: true`, `limit: 1000`) into a work folder
   under the working directory (not /tmp): `seasons/<season>/games`, `stats`, `depth`, `numbers`.
   Go one call at a time if you hit a rate limit.
3. Run:
   `python3 -I automation/weekly_update.py plan --season <season> --games games.txt --stats stats.txt --depth depth.txt --numbers numbers.txt --out plan.json --ops-dir <workdir>/ops`
4. If it prints `NOTHING NEW`, stop: no game finished since the last run (bye week,
   offseason, or already loaded). Do not push anything.
5. Otherwise send each batch in `<workdir>/ops/batches.json` as one `db_write_files`
   call, in order, wait 2 s between calls. Each batch holds one game and its
   season-total lines, so it lands all-or-nothing. If a batch is refused because a
   document changed (someone edited it), dump again and re-run the plan; never force it.
6. Refresh the public snapshot: dump `seasons` to `dump/seasons.txt` and every section
   (games, rankings, depth, stats, injuries, numbers, recruiting, transfers, departures,
   draft, awards) of every season to `dump/<season>__<section>.txt`. Then
   `python3 -I automation/weekly_update.py snapshot --dump dump --html <pages repo>/index.html`.
7. In the pages repo, commit `index.html` on `main` ("Weekly update: ...") and push.
   Copy the same file to `/mnt/project-files/hornsstats/hornsstats.html` if that folder exists.
8. Report: which games were added, any warnings from the plan, and the site link
   https://horns-stats.github.io/.

## Safety rules (built into the script)

- A box score is written only for a game that has none: hand-entered or corrected
  boxes are never replaced. Scores are filled only when blank; a mismatch is reported.
- Season totals are added once per game, then the game gets `statsApplied: true`.
  Totals are added to, not rebuilt, so hand corrections to totals stay.
- A total that is blank stays blank. Categories with no players (Returns) are skipped.
- Writes are merges of only the changed fields, guarded by the version read in step 2.
- Games through the SEC Championship (2026-12-05) were already counted by hand;
  `--stats-through` marks them without adding.
